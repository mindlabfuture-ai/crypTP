"""Fundamentals agent: scheduled macro events (CPI, FOMC / Fed, NFP, ...) and major crypto news, as read-only data for the trading agent.

Sources (free, no API key):
  calendar  Forex Factory's public weekly JSON (https://nfs.faireconomy.media/ff_calendar_thisweek.json and ..._nextweek.json).
            Same events and impact colours as the forex factory calendar. It is rate limited, so it is cached for an hour
            and a stale copy is kept if a refresh fails.
  news      public RSS feeds (CoinDesk, Cointelegraph, Decrypt). Headlines only.

What it gives the trading agent (`FundamentalsService.risk(now)` or GET /api/fundamentals/risk):
  BLOCK    a high-impact event is inside its no-trade window (major events CPI / FOMC / NFP / Fed speeches get a wider one).
  CAUTION  a high-impact event is coming within `caution_hours`, or a severe crypto headline (hack, exploit, depeg, bankruptcy,
           SEC action, ...) appeared in the last `news_hours`.
  CLEAR    nothing of the above.
  UNKNOWN  no usable calendar data (fetch failed and nothing cached, or the cache is older than `max_stale_hours`).
`no_trade` is True only for BLOCK. For UNKNOWN the caller decides whether to fail open or closed (`data_ok` is False).

This is a calendar and a keyword filter, not a forecast: it says WHEN the market is likely to jump, not which way.
Headline keyword matching is crude; a hit means "look at it", never "trade it".
"""
from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

CALENDAR_URLS = ["https://nfs.faireconomy.media/ff_calendar_thisweek.json",
                 "https://nfs.faireconomy.media/ff_calendar_nextweek.json"]
NEWS_FEEDS = {"CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss",
              "Cointelegraph": "https://cointelegraph.com/rss",
              "Decrypt": "https://decrypt.co/feed"}
UA = "Mozilla/5.0 (compatible; crypTP-fundamentals/1.0)"
IMPACTS = ("High", "Medium", "Low", "Holiday")

# Event title -> tag. First match wins. "major" tags get the wide no-trade window.
_TAGS = [
    ("FOMC", re.compile(r"\bFOMC\b|federal funds rate|fed (chair|chairman|chairwoman)\b|fed monetary policy|\bpowell\b|\bwarsh\b", re.I), True),
    ("CPI", re.compile(r"\bcpi\b|consumer price", re.I), True),
    ("NFP", re.compile(r"non-?farm|\bnfp\b", re.I), True),
    ("PCE", re.compile(r"\bpce\b", re.I), False),
    ("PPI", re.compile(r"\bppi\b|producer price", re.I), False),
    ("Jobs", re.compile(r"unemployment|jobless|employment change|adp|jolts", re.I), False),
    ("GDP", re.compile(r"\bgdp\b", re.I), False),
    ("Retail", re.compile(r"retail sales", re.I), False),
    ("PMI/ISM", re.compile(r"\bpmi\b|\bism\b", re.I), False),
    ("Central bank", re.compile(r"\b(boe|ecb|boj|rba|boc|snb|rbnz)\b|rate (decision|statement)|monetary policy|official bank rate|cash rate", re.I), False),
]

# Headlines that matter to a crypto trader right now. Crude on purpose: a hit raises a flag, nothing more.
SEVERE_NEWS = re.compile(
    r"\b(hack(ed|s)?|exploit(ed|s)?|drain(ed|s)?|stolen|breach|rug ?pull|de-?peg(ged|s)?|insolven\w*|bankrupt\w*|halts? (withdrawals|trading)|"
    r"suspends? (withdrawals|trading)|liquidations?|flash crash|sec (sues|charges|lawsuit)|lawsuit|indict\w*|ban(s|ned)?|seiz(e|ed|es|ure)|"
    r"emergency|collapse[sd]?|etf (approved|approval|rejected|rejects|delay\w*)|rate (cut|hike))\b", re.I)
COINS = ("BTC", "ETH", "SOL", "ADA", "SUI", "XRP", "BNB", "DOGE", "SEI", "NEAR", "RENDER", "FET", "USDT", "USDC")
_COIN_NAMES = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL", "cardano": "ADA", "ripple": "XRP", "dogecoin": "DOGE", "tether": "USDT"}


def _utc(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def tag_event(title: str) -> tuple[str | None, bool]:
    for tag, rx, major in _TAGS:
        if rx.search(title):
            return tag, major
    return None, False


def parse_calendar(raw: list[dict]) -> list[dict]:
    """Forex Factory weekly JSON -> events sorted by time (UTC). Rows that do not parse are skipped."""
    out = []
    for r in raw:
        try:
            ts = _utc(r["date"])
            title = str(r["title"]).strip()
        except (KeyError, ValueError, TypeError):
            continue
        tag, major = tag_event(title)
        out.append(dict(ts=ts, title=title, currency=str(r.get("country", "")), impact=str(r.get("impact", "")),
                        forecast=str(r.get("forecast", "") or ""), previous=str(r.get("previous", "") or ""),
                        tag=tag, major=major))
    out.sort(key=lambda e: (e["ts"], e["title"]))
    return out


def _txt(el, tag: str) -> str:
    x = el.find(tag)
    return html.unescape((x.text or "").strip()) if x is not None and x.text else ""


def parse_rss(xml_text: str, source: str) -> list[dict]:
    """RSS 2.0 -> news items. Items without a title or a parsable date are skipped."""
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        title, link = _txt(it, "title"), _txt(it, "link")
        try:
            ts = parsedate_to_datetime(_txt(it, "pubDate"))
            ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        if not title:
            continue
        low = title.lower()
        coins = sorted({c for c in COINS if re.search(rf"\b{c}\b", title)} | {v for k, v in _COIN_NAMES.items() if k in low})
        out.append(dict(ts=ts, title=title, link=link, source=source, coins=coins, severe=bool(SEVERE_NEWS.search(title))))
    return out


def risk_from(events: list[dict], news: list[dict], now: datetime, *, currencies=("USD",), impacts=("High",), pre_min: int = 30,
              post_min: int = 60, major_pre_min: int = 60, major_post_min: int = 120, caution_hours: float = 12,
              news_hours: float = 6, data_ok: bool = True) -> dict:
    """Pure function: the trading agent's view. No I/O, so it is easy to test and to call from a backtest with a historical calendar."""
    sel = [e for e in events if e["currency"] in currencies and e["impact"] in impacts]
    active, upcoming = [], []
    for e in sel:
        pre, post = (major_pre_min, major_post_min) if e["major"] else (pre_min, post_min)
        start, end = e["ts"] - timedelta(minutes=pre), e["ts"] + timedelta(minutes=post)
        if start <= now <= end:
            active.append(dict(e, window_start=start, window_end=end))
        elif e["ts"] > now:
            upcoming.append(e)
    flags = [n for n in news if n["severe"] and timedelta(0) <= now - n["ts"] <= timedelta(hours=news_hours)]
    nxt = upcoming[0] if upcoming else None
    soon = [e for e in upcoming if e["ts"] - now <= timedelta(hours=caution_hours)]
    if not data_ok:
        status, reason = "UNKNOWN", "no usable calendar data"
    elif active:
        status = "BLOCK"
        reason = "in the window around " + ", ".join(f"{e['currency']} {e['title']}" for e in active)
    elif soon or flags:
        status = "CAUTION"
        reason = "; ".join(([f"{soon[0]['currency']} {soon[0]['title']} in {_hm(soon[0]['ts'] - now)}"] if soon else [])
                           + ([f"{len(flags)} severe crypto headline(s) in the last {news_hours:g}h"] if flags else []))
    else:
        status, reason = "CLEAR", "no high-impact event in the window and no severe headline"
    # when the block ends: chain overlapping windows so "resume_at" is the first moment after ALL consecutive windows
    resume = None
    if active:
        resume = max(e["window_end"] for e in active)
        for e in sel:
            pre = major_pre_min if e["major"] else pre_min
            post = major_post_min if e["major"] else post_min
            if e["ts"] - timedelta(minutes=pre) <= resume < e["ts"] + timedelta(minutes=post):
                resume = max(resume, e["ts"] + timedelta(minutes=post))
    return dict(status=status, no_trade=status == "BLOCK", reason=reason, data_ok=data_ok,
                resume_at=_iso(resume), active_events=[_ev(e) for e in active],
                next_event=_ev(nxt) | dict(in_minutes=int((nxt["ts"] - now).total_seconds() // 60)) if nxt else None,
                severe_news=[_nw(n) for n in flags], as_of=_iso(now),
                params=dict(currencies=list(currencies), impacts=list(impacts), pre_min=pre_min, post_min=post_min,
                            major_pre_min=major_pre_min, major_post_min=major_post_min, caution_hours=caution_hours, news_hours=news_hours))


def _iso(d: datetime | None) -> str | None:
    return None if d is None else d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hm(td: timedelta) -> str:
    m = int(td.total_seconds() // 60)
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"


def _ev(e: dict) -> dict:
    return dict(time=_iso(e["ts"]), title=e["title"], currency=e["currency"], impact=e["impact"], forecast=e["forecast"],
                previous=e["previous"], tag=e["tag"], major=e["major"])


def _nw(n: dict) -> dict:
    return dict(time=_iso(n["ts"]), title=n["title"], link=n["link"], source=n["source"], coins=n["coins"], severe=n["severe"])


def _http(url: str, timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


class FundamentalsService:
    """Fetches the calendar (cached `calendar_ttl`) and news (cached `news_ttl`); a failed refresh keeps the previous data and records the error.

    `fetch_text(url) -> str` is injectable for tests. The calendar and each news feed fail independently."""

    def __init__(self, fetch_text=_http, calendar_urls=None, feeds=None, calendar_ttl: int = 3600, news_ttl: int = 600,
                 max_stale_hours: float = 12, clock=None, **risk_params):
        self.fetch_text = fetch_text
        self.calendar_urls = list(CALENDAR_URLS if calendar_urls is None else calendar_urls)
        self.feeds = dict(NEWS_FEEDS if feeds is None else feeds)
        self.calendar_ttl, self.news_ttl, self.max_stale = calendar_ttl, news_ttl, timedelta(hours=max_stale_hours)
        self.risk_params = risk_params
        self.clock = clock or (lambda: datetime.now(timezone.utc))    # staleness is judged on the wall clock, even when risk(now=...) replays a date
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._cal_at = self._news_at = 0.0           # wall clock of the last attempt
        self._cal_ok: datetime | None = None         # last successful calendar refresh
        self._news: list[dict] = []
        self._errors: dict[str, str] = {}

    def refresh(self, force: bool = False) -> None:
        with self._lock:
            now = time.time()
            wait = 60 if self._cal_ok is None else self.calendar_ttl          # retry soon until the first success
            if force or now - self._cal_at > wait:
                self._cal_at = now
                events, this_week_ok = [], False
                for i, url in enumerate(self.calendar_urls):
                    try:
                        events += parse_calendar(json.loads(self.fetch_text(url)))
                        this_week_ok = this_week_ok or i == 0
                        self._errors.pop(f"calendar{i}", None)
                    except Exception as e:           # next week's file may not exist yet; only the first url (this week) must work
                        self._errors[f"calendar{i}"] = f"{type(e).__name__}: {str(e)[:120]}"
                        if i == 0:
                            break
                if this_week_ok:
                    self._events, self._cal_ok = events, self.clock()
            if force or now - self._news_at > self.news_ttl:
                self._news_at = now
                items = []
                for name, url in self.feeds.items():
                    try:
                        items += parse_rss(self.fetch_text(url), name)
                        self._errors.pop(f"news:{name}", None)
                    except Exception as e:
                        self._errors[f"news:{name}"] = f"{type(e).__name__}: {str(e)[:120]}"
                if items:
                    self._news = sorted(items, key=lambda n: n["ts"], reverse=True)[:200]

    def _data_ok(self) -> bool:
        return self._cal_ok is not None and self.clock() - self._cal_ok <= self.max_stale

    def risk(self, now: datetime | None = None, force: bool = False) -> dict:
        """The one call the trading agent needs. `now` is injectable (UTC) so a backtest can replay a historical calendar."""
        self.refresh(force)
        now = now or datetime.now(timezone.utc)
        with self._lock:
            return risk_from(self._events, self._news, now, data_ok=self._data_ok(), **self.risk_params)

    def get_context(self, symbol: str | None = None, now: datetime | None = None, hours_ahead: float = 48, news_max: int = 20) -> dict:
        """The dict the orchestrator agent reads (docs/ORCHESTRATOR.md): {as_of, events, news, blackout, blackout_reason, degraded}.
        `symbol` ("SOL/USDT:USDT", "SOL") keeps headlines that mention that coin or no coin at all (market-wide). `blackout` is True only for BLOCK.
        `degraded` is True when the calendar is missing or stale (then `blackout` is False: the orchestrator must decide to fail closed).
        `sentiment` is a keyword stand-in: "negative" for a severe headline, else "neutral". It is not a sentiment model."""
        self.refresh()
        now = now or datetime.now(timezone.utc)
        coin = symbol.split("/")[0].upper() if symbol else None
        with self._lock:
            ok = self._data_ok()
            r = risk_from(self._events, self._news, now, data_ok=ok, **self.risk_params)
            events = [dict(name=e["title"], ts=_iso(e["ts"]), impact=e["impact"].lower(), currency=e["currency"], forecast=e["forecast"],
                           previous=e["previous"], tag=e["tag"], major=e["major"])
                      for e in self._events if e["impact"] in ("High", "Medium") and now - timedelta(hours=2) <= e["ts"] <= now + timedelta(hours=hours_ahead)]
            news = [dict(headline=n["title"], ts=_iso(n["ts"]), source=n["source"], sentiment="negative" if n["severe"] else "neutral",
                         symbols=n["coins"], severe=n["severe"], link=n["link"])
                    for n in self._news if timedelta(0) <= now - n["ts"] <= timedelta(hours=24) and (coin is None or not n["coins"] or coin in n["coins"])][:news_max]
            return dict(as_of=_iso(now), events=events, news=news, blackout=r["no_trade"], blackout_reason=r["reason"] if r["no_trade"] else "",
                        resume_at=r["resume_at"], status=r["status"], degraded=not ok or (bool(self._errors) and not self._news))

    def get(self, now: datetime | None = None, force: bool = False, days: int = 7) -> dict:
        self.refresh(force)
        now = now or datetime.now(timezone.utc)
        with self._lock:
            cutoff = now + timedelta(days=days)
            ev = [_ev(e) for e in self._events if now - timedelta(hours=12) <= e["ts"] <= cutoff and e["impact"] != "Low"]
            risk = risk_from(self._events, self._news, now, data_ok=self._data_ok(), **self.risk_params)
            return dict(generated_at=now.strftime("%Y-%m-%d %H:%M UTC"), risk=risk, events=ev, news=[_nw(n) for n in self._news[:40]],
                        calendar_updated=_iso(self._cal_ok), errors=dict(self._errors), limits=LIMITS)


LIMITS = [
    "Calendar: Forex Factory's public weekly feed (impact colours as on the site). Times are converted to UTC. Forecast and previous are as published; "
    "the actual value is not in this feed.",
    "A no-trade window says WHEN the market is likely to jump, not which way. Releases can be revised or moved; the feed is refreshed hourly.",
    "News is headlines only from public RSS feeds. The severe-headline flag is a crude keyword match (hack, exploit, depeg, SEC action, ...): "
    "it means look at it, not trade it.",
]


def _f(v, none="-"):
    return none if v in (None, "") else str(v)


def render_text(rep: dict) -> str:
    r = rep["risk"]
    lines = [f"Fundamentals  {rep['generated_at']}", f"Status: {r['status']}  ({r['reason']})"]
    if r.get("resume_at"):
        lines.append(f"No-trade until {r['resume_at']}")
    lines += ["", f"{'time (UTC)':<17}{'cur':<5}{'impact':<8}{'event':<38}{'forecast':>10}{'previous':>10}  tag"]
    for e in rep["events"]:
        lines.append(f"{e['time'][:16].replace('T', ' '):<17}{e['currency']:<5}{e['impact']:<8}{e['title'][:36]:<38}{_f(e['forecast']):>10}{_f(e['previous']):>10}  {e['tag'] or ''}{' *' if e['major'] else ''}")
    lines += ["", "Latest crypto headlines (! = severe keyword)"]
    for n in rep["news"][:15]:
        lines.append(f"{n['time'][5:16].replace('T', ' ')}  {'!' if n['severe'] else ' '} [{n['source']}] {n['title']}")
    if rep["errors"]:
        lines += ["", "Errors: " + "; ".join(f"{k}: {v}" for k, v in rep["errors"].items())]
    return "\n".join(lines + [""] + ["- " + t for t in LIMITS])


_CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1a;--mute:#6b6b66;--line:#e4e4df;--long:#0f7b4a;--longbg:#e3f4ea;--flat:#8a5a00;--flatbg:#fbf0d9;--warn:#b3261e;--warnbg:#fbe4e1}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1e1e1c;--ink:#ecece8;--mute:#9a9a93;--line:#2e2e2b;--long:#5fd49b;--longbg:#15301f;--flat:#e8b64c;--flatbg:#33290f;--warn:#ff8a80;--warnbg:#3a1a17}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mute);font-size:13px;margin-bottom:16px}
.regime{display:flex;gap:12px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:16px}
.regime b{font-size:18px}.chip{font-size:12px;font-weight:650;padding:2px 10px;border-radius:99px;white-space:nowrap}
.CLEAR{background:var(--longbg);color:var(--long)}.CAUTION{background:var(--flatbg);color:var(--flat)}.BLOCK{background:var(--warnbg);color:var(--warn)}.UNKNOWN{background:var(--line);color:var(--mute)}
h2{font-size:16px;margin:24px 0 8px}.box{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:4px 0;overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:7px 12px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}
tr:last-child td{border-bottom:0}th{color:var(--mute);font-weight:500}td.n{text-align:right}tr.High td:nth-child(3){color:var(--warn);font-weight:650}
td.t{white-space:normal;min-width:220px}a{color:inherit}.sev{color:var(--warn);font-weight:650}
.limits{margin-top:20px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;font-size:13px;color:var(--mute)}.limits li{margin:4px 0}
footer{margin-top:14px;font-size:12px;color:var(--mute)}
"""


def render_html(rep: dict) -> str:
    e = html.escape
    r = rep["risk"]
    ev_rows = "".join(
        f'<tr class="{e(x["impact"])}"><td>{e(x["time"][:16].replace("T", " "))}</td><td>{e(x["currency"])}</td><td>{e(x["impact"])}</td>'
        f'<td class="t">{e(x["title"])}{" <b>(major)</b>" if x["major"] else ""}</td><td class="n">{e(_f(x["forecast"]))}</td>'
        f'<td class="n">{e(_f(x["previous"]))}</td><td>{e(x["tag"] or "")}</td></tr>' for x in rep["events"]) \
        or '<tr><td colspan="7">No events in range.</td></tr>'
    news_rows = "".join(
        f'<tr><td>{e(n["time"][5:16].replace("T", " "))}</td><td>{e(n["source"])}</td>'
        f'<td class="t">{"<span class=sev>! </span>" if n["severe"] else ""}<a href="{e(n["link"])}" rel="noopener noreferrer" target="_blank">{e(n["title"])}</a></td>'
        f'<td>{e(" ".join(n["coins"]))}</td></tr>' for n in rep["news"]) or '<tr><td colspan="4">No headlines.</td></tr>'
    nxt = r.get("next_event")
    extra = (f'<div class="sub" style="margin:0">No-trade until {e(r["resume_at"])}</div>' if r.get("resume_at") else "") + \
            (f'<div class="sub" style="margin:0">Next: {e(nxt["currency"])} {e(nxt["title"])} at {e(nxt["time"][:16].replace("T", " "))} UTC (in {nxt["in_minutes"]} min)</div>' if nxt else "")
    errs = f'<div class="limits">Source errors: {e("; ".join(f"{k}: {v}" for k, v in rep["errors"].items()))}</div>' if rep["errors"] else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="300"><title>Fundamentals</title><style>{_CSS}</style></head><body><main>'
            f'<h1>Fundamentals</h1><div class="sub">Scheduled macro events and crypto headlines. Times in UTC. Page built {e(rep["generated_at"])}</div>'
            f'<div class="regime"><div><div class="sub" style="margin:0">Trading risk flag</div><b>{e(r["reason"])}</b>{extra}</div>'
            f'<span class="chip {e(r["status"])}">{e(r["status"])}</span></div>'
            f'<h2>Upcoming events <span class="sub">medium and high impact; * major = wider no-trade window</span></h2>'
            f'<div class="box"><table><tr><th>Time (UTC)</th><th>Cur</th><th>Impact</th><th>Event</th><th>Forecast</th><th>Previous</th><th>Tag</th></tr>{ev_rows}</table></div>'
            f'<h2>Crypto headlines</h2><div class="box"><table><tr><th>Time (UTC)</th><th>Source</th><th>Headline</th><th>Coins</th></tr>{news_rows}</table></div>'
            f'{errs}<div class="limits"><b>Read this first</b><ul>{"".join(f"<li>{e(t)}</li>" for t in rep["limits"])}</ul></div>'
            f'<footer>Not financial advice. JSON: /api/fundamentals, flag only: /api/fundamentals/risk</footer></main></body></html>')
