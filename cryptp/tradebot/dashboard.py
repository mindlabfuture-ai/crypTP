"""Live paper-trading dashboard served by the tradebot worker itself (so it can read the /data volume): GET / (HTML) and GET /api/dashboard (JSON).

Everything is read-only: status.json (positions, closed trades, PnL), orchestrator.jsonl (Opus decisions), the news/calendar state (BLOCK/CAUTION/CLEAR),
the analyst's view of paper_ledger.jsonl (fees, exposure) and the configured risk limits. A section that cannot be read shows its error instead of
breaking the page."""
from __future__ import annotations

import html
import json
import os
import time
from collections import deque
from dataclasses import asdict
from pathlib import Path

from .config import Settings, ledger_file

ORCH_TAIL = 300
CROSSBOARD_URL = os.getenv("CROSSBOARD_URL", "")             # optional link back to the screeners site


def _read_json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def orchestrator_section(state_dir: Path, allowed: bool = True) -> dict:
    p = state_dir / "orchestrator.jsonl"
    enabled = allowed and os.getenv("ORCHESTRATOR_ENABLED", "").lower() == "yes"
    out = dict(enabled=enabled, counts={}, recent=[], total=0, error=None)
    if not p.exists():
        return out
    try:
        with p.open() as f:
            lines = list(deque(f, maxlen=ORCH_TAIL))
    except OSError as e:
        out["error"] = type(e).__name__
        return out
    rows = []
    for ln in lines:
        try:
            r = json.loads(ln)
            d, s = r.get("decision") or {}, r.get("setup") or {}
            rows.append(dict(ts=r.get("ts"), setup_id=d.get("setup_id") or s.get("id"), symbol=s.get("symbol"), strategy=s.get("strategy"), side=s.get("side"),
                             action=str(d.get("action", "?")).lower(), size_multiplier=d.get("size_multiplier"), confidence=d.get("confidence"),
                             source=d.get("source"), reasons=d.get("reasons") or [], risk_flags=d.get("risk_flags") or [],
                             blackout=(r.get("context") or {}).get("blackout")))
        except (ValueError, AttributeError, TypeError):
            continue
    for r in rows:
        out["counts"][r["action"]] = out["counts"].get(r["action"], 0) + 1
    out["total"], out["recent"] = len(rows), rows[-25:][::-1]
    return out


class NewsCache:
    """BLOCK/CAUTION/CLEAR from the news agent (cryptp.fundamentals), re-read at most every `ttl` seconds; never raises."""

    def __init__(self, service=None, ttl: int = 120):
        self._svc, self.ttl, self._at, self._val = service, ttl, 0.0, None

    def get(self) -> dict:
        if self._val is not None and time.time() - self._at < self.ttl:
            return self._val
        try:
            if self._svc is None:
                from ..fundamentals import FundamentalsService
                self._svc = FundamentalsService()
            r = self._svc.risk()
            ctx = self._svc.get_context()
            self._val = dict(status=r["status"], reason=r["reason"], resume_at=r.get("resume_at"), next_event=r.get("next_event"),
                             active_events=r.get("active_events", []), severe_news=r.get("severe_news", []), degraded=ctx.get("degraded"),
                             headlines=ctx.get("news", [])[:8], error=None)
        except Exception as e:
            self._val = dict(status="UNKNOWN", reason="news agent unavailable", error=f"{type(e).__name__}: {str(e)[:120]}", headlines=[])
        self._at = time.time()
        return self._val


def analyst_section(s: Settings) -> dict | None:
    path = ledger_file(s)
    if not Path(path).exists():
        return None
    try:
        from ..analyst import report_from_file
        r = report_from_file(path)
        return dict(pnl=r["pnl"], costs=r["costs"], exposure=r["exposure"], capital=r["capital"], warnings=r["warnings"][:5])
    except Exception as e:
        return dict(error=f"{type(e).__name__}: {str(e)[:120]}")


_COMPARE = None


def scorecard_section(s: Settings, sd: Path, status) -> dict | None:
    global _COMPARE
    if not s.scorecard:
        return None
    from .scorecard import Compare, compute
    _COMPARE = _COMPARE or Compare()
    try:
        raw = _read_json(sd / "state.json") or {}
        return dict(compute(s, sd, raw.get("created")), compare=_COMPARE.get())
    except Exception as e:
        return dict(error=f"{type(e).__name__}: {str(e)[:120]}")


def build_dashboard(s: Settings, news: NewsCache) -> dict:
    sd = Path(s.state_dir)
    status = _read_json(sd / "status.json")
    open_risk = sum(p["risk_pct"] for p in (status or {}).get("open", []))
    limits = asdict(s.risk) | dict(max_trades_per_day=s.risk.max_trades_per_day, swing_rr=s.swing.rr, swing_enabled=s.swing.enabled, ladder_enabled=s.ladder.enabled, ab_enabled=s.ab.enabled,
                                                 ab_funding_mult=s.ab.funding_mult if s.ab.funding_boost else 1.0,
                                                 ab_streak=(s.ab.streak_len, s.ab.risk_after_losses_pct, s.ab.risk_after_wins_pct))
    usage = None
    if status:
        usage = dict(open_positions=len(status["open"]), open_risk_pct=round(open_risk, 3),
                     day_loss_pct=round(max(0.0, -100 * status["day_pnl"] / (status["equity"] - status["day_pnl"])), 3) if status["equity"] - status["day_pnl"] else 0.0,
                     drawdown_r=round(status["peak_r"] - status["cum_r"], 2), trades_today=status.get("day_entries", 0))
    return dict(status=status, limits=limits, usage=usage, orchestrator=orchestrator_section(sd, s.orchestrator_allowed), title=s.title, scorecard=scorecard_section(s, sd, status), news=news.get(), analyst=analyst_section(s),
                kill_switch=Path(s.kill_file).exists(), watchlist_mode="auto" if s.symbols == "auto" else "fixed")


CSS = """:root{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1a;--mute:#6b6b66;--line:#e4e4df;--pos:#0f7b4a;--neg:#b3261e;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1e1e1c;--ink:#ecece8;--mute:#9a9a93;--line:#2e2e2b;--pos:#5fd49b;--neg:#ff8a80;--warn:#e3b341}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 8px}.sub,.mute{color:var(--mute);font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin:12px 0}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px}
.card b{display:block;font-size:19px;font-variant-numeric:tabular-nums}.wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;background:var(--card);border:1px solid var(--line)}
th,td{padding:6px 10px;text-align:left;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums;white-space:nowrap}th{color:var(--mute);font-weight:500}td.wrapt{white-space:normal;min-width:260px}
.pos{color:var(--pos)}.neg{color:var(--neg)}.warnc{color:var(--warn)}.warn{background:var(--card);border:1px solid var(--neg);border-radius:12px;padding:8px 14px;margin:10px 0;color:var(--neg)}
.pill{display:inline-block;padding:1px 10px;border-radius:99px;border:1px solid currentColor;font-weight:600;font-size:13px}
.bar{height:6px;background:var(--line);border-radius:3px;min-width:80px}.bar i{display:block;height:6px;border-radius:3px;background:var(--pos)}.bar i.hot{background:var(--neg)}
.chips span{display:inline-block;margin:2px 4px 2px 0;padding:0 8px;border:1px solid var(--line);border-radius:6px;font-size:12px;background:var(--card)}"""


def _n(v, f="{:,.2f}", none="-"):
    try:
        return none if v is None or v == "" else f.format(float(v))
    except (TypeError, ValueError):
        return none


def _px(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    return f"{v:,.5f}" if abs(v) < 1 else f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}"


def _cls(v):
    try:
        return "pos" if float(v) > 0 else "neg" if float(v) < 0 else ""
    except (TypeError, ValueError):
        return ""


def render(d: dict, now: str = "") -> str:
    e = html.escape
    b = [f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><meta http-equiv=refresh content=30>"
         f"<title>{html.escape(d.get('title') or 'Paper trading monitor')}</title><style>{CSS}</style></head><body><main><h1>{html.escape(d.get('title') or 'Paper trading monitor')}</h1>" + (f"<div class=sub><a href='{e(CROSSBOARD_URL)}'>Screeners (crossboard) ↗</a></div>" if CROSSBOARD_URL else "")]
    st = d["status"]
    if not st:
        b.append("<p class=sub>No cycle has finished yet. The first one appears here within a few minutes of the worker starting.</p>")
    else:
        b.append(f"<div class=sub>Simulated fills only, nothing is sent to an exchange. Mode {e(str(st['mode']))}, watchlist {st['symbols']} coins ({d['watchlist_mode']}), "
                 f"last cycle {e(st['updated'])} UTC. Refreshes every 30 s.</div>")
    if d["kill_switch"]:
        b.append("<div class=warn>KILL file present: no new entries.</div>")
    if st and st.get("halt"):
        b.append(f"<div class=warn>HALTED: {e(st['halt'])}</div>")
    card = lambda t, v, c="": f"<div class=card><span class=mute>{t}</span><b class='{c}'>{v}</b></div>"
    if st:
        a = st["stats"]["all"]
        b.append("<div class=cards>" + card("Equity (USDT)", _n(st["equity"])) + card("Start equity", _n(st["start_equity"])) +
                 card("Today", _n(st["day_pnl"], "{:+,.2f}"), _cls(st["day_pnl"])) + card("Total R", _n(st["cum_r"], "{:+.2f}"), _cls(st["cum_r"])) +
                 card("Closed trades", str(a["trades"])) + card("Win rate", _n(a["win_pct"], "{:.0f}%")) + card("Avg R", _n(a["avg_r"], "{:+.2f}"), _cls(a["avg_r"])) +
                 card("Open / pending", str(len(st["open"]))) + "</div>")
    sc = d.get("scorecard")
    if sc and "error" not in sc:
        bl, n = sc["baseline"], sc["trades"]
        ci = f" ± {sc['ci95']:.2f}" if sc.get("ci95") is not None else ""
        b.append("<h2>Scorecard <span class=mute>(in R, net of fees and slippage)</span></h2><div class=cards>" +
                 card("Trades", str(n), "") + card("Avg R (95% range)", (_n(sc.get("avg_r"), "{:+.2f}") + ci) if n else "-", _cls(sc.get("avg_r"))) +
                 card("Win rate", _n(sc.get("win_pct"), "{:.1f}%") + f" <span class=mute>(breakeven {sc['breakeven_win_pct']}%)</span>") +
                 card("Profit factor", _n(sc.get("profit_factor"), "{:.2f}")) + card("Max drawdown", _n(sc.get("max_dd_r"), "{:.1f}R")) +
                 card("Total R", _n(sc.get("total_r"), "{:+.1f}"), _cls(sc.get("total_r"))) +
                 card("Entries / day", f"{_n(sc.get('trades_per_day'), '{:.1f}')} <span class=mute>(cap {sc['max_trades_per_day']})</span>") + "</div>")
        if sc.get("verdict"):
            b.append(f"<div class=sub>Reading: {e(sc['verdict'])}. Under about 100 trades the range is as wide as the edge; 300 or more gives a usable read.</div>")
        b.append(f"<div class=sub>Original rule (backtest, {bl['trades']} trades): avg {bl['avg_r']:+.2f}R, win {bl['win_pct']}%, profit factor {bl['profit_factor']}, "
                 f"max drawdown {bl['max_dd_r']}R. This instance uses looser, untested filters, so a gap from these numbers is expected.</div>")
        cp = sc.get("compare")
        if cp and cp.get("error"):
            b.append(f"<div class=sub>{e(cp['name'])} comparison unavailable: {e(cp['error'])}</div>")
        elif cp:
            b.append(f"<div class=sub>{e(cp['name'])} swing trades, same rule at default filters, since it started (not date-matched): {cp['trades']} trades, "
                     f"avg {_n(cp.get('avg_r'), '{:+.2f}')}R, win {_n(cp.get('win_pct'), '{:.0f}%')}, total {_n(cp.get('total_r'), '{:+.1f}')}R.</div>")
    an = d["analyst"]
    if an and "error" not in an:
        c, p, x = an["costs"], an["pnl"], an["exposure"]
        b.append("<h2>Financer <span class=mute>(PnL, fees and exposure from the paper ledger)</span></h2><div class=cards>" +
                 card("Realized", _n(p["realized"], "{:+,.2f}"), _cls(p["realized"])) + card("Unrealized", _n(p["unrealized"], "{:+,.2f}"), _cls(p["unrealized"])) +
                 card("Fees paid", _n(c["fees"])) + card("Open notional", _n(x["notional"])) + card("Leverage", _n(x["leverage"], "{:.2f}x")) +
                 card("Open risk", _n(x["open_risk_pct"], "{:.2f}%")) + "</div>")
        for w in an["warnings"]:
            b.append(f"<div class=sub>{e(w)}</div>")
    elif an:
        b.append(f"<div class=sub>Financer unavailable: {e(an['error'])}</div>")

    n = d["news"]
    ncls = {"BLOCK": "neg", "CAUTION": "warnc", "CLEAR": "pos"}.get(n["status"], "mute")
    b.append(f"<h2>Newscaster <span class=mute>(news and economic calendar)</span></h2><div><span class='pill {ncls}'>{e(n['status'])}</span> <span class=sub>{e(n.get('reason') or '')}</span></div>")
    if n.get("error"):
        b.append(f"<div class=sub>{e(n['error'])}</div>")
    if n.get("next_event"):
        ev = n["next_event"]
        b.append(f"<div class=sub>Next: {e(str(ev.get('currency', '')))} {e(str(ev.get('title') or ev.get('name') or ''))} in {e(str(ev.get('in_minutes', '?')))} min</div>")
    if n.get("resume_at") and n["status"] == "BLOCK":
        b.append(f"<div class=sub>No-trade until {e(n['resume_at'])}</div>")
    if n.get("headlines"):
        b.append("<div class='sub chips'>" + "".join(f"<span>{e(str(h.get('headline', ''))[:90])}</span>" for h in n["headlines"]) + "</div>")

    lim, u = d["limits"], d["usage"] or {}
    def row(name, used, cap, fmt="{:.2f}"):
        pct = 0 if used is None or not cap else min(100, 100 * used / cap)
        return (f"<tr><td>{name}</td><td>{_n(used, fmt)}</td><td>{_n(cap, fmt)}</td>"
                f"<td><div class=bar><i class='{'hot' if pct >= 80 else ''}' style='width:{pct:.0f}%'></i></div></td></tr>")
    b.append("<h2>Risk limits</h2><div class=wrap><table><tr><th>Limit</th><th>Now</th><th>Cap</th><th></th></tr>" +
             row("Open + pending positions", u.get("open_positions"), lim["max_open_positions"], "{:.0f}") +
             row("Open risk, % of equity", u.get("open_risk_pct"), lim["max_open_risk_pct"]) +
             (row("New entries today (UTC)", u.get("trades_today"), lim["max_trades_per_day"], "{:.0f}") if lim.get("max_trades_per_day") else "") +
             row("Daily realized loss, %", u.get("day_loss_pct"), lim["max_daily_loss_pct"]) +
             row("Drawdown from peak, R", u.get("drawdown_r"), lim["max_drawdown_r"], "{:.1f}") +
             f"</table></div><div class=sub>Per trade: " + (f"fixed {lim['fixed_notional_usd']:g} USDT notional" if lim.get("fixed_notional_usd") else (f"AB {lim['ab_risk_pct']}% of equity" + (f" ({lim['ab_streak'][1]:g}% after {lim['ab_streak'][0]} losses in a row, {lim['ab_streak'][2]:g}% after {lim['ab_streak'][0]} wins)" if lim.get("ab_streak") and (lim["ab_streak"][1] or lim["ab_streak"][2]) else "") + f", x{lim['ab_funding_mult']:g} when funding is negative" if lim.get("ab_enabled") and not lim["swing_enabled"] and not lim["ladder_enabled"]
                                                                       else f"swing {lim['swing_risk_pct']}%, ladder {lim['ladder_risk_pct']}% of equity")) + f". Max leverage {lim['max_leverage']}x per position, "
             f"{lim['max_gross_leverage']}x gross. Swing {'on' if lim['swing_enabled'] else 'off'}, ladder {'on' if lim['ladder_enabled'] else 'off'}, AB {'on' if lim.get('ab_enabled') else 'off'}.</div>")

    o = d["orchestrator"]
    b.append(f"<h2>Brainer decisions <span class=mute>({'ON' if o['enabled'] else 'off: set ORCHESTRATOR_ENABLED=yes'}"
             f"{', ' + ', '.join(f'{k} {v}' for k, v in sorted(o['counts'].items())) + ' in last ' + str(o['total']) if o['counts'] else ''})</span></h2>")
    b.append("<div class=wrap><table><tr><th>Time (UTC)</th><th>Coin</th><th>Strategy</th><th>Side</th><th>Action</th><th>Size x</th><th>Conf</th><th>Source</th><th>Reasons</th></tr>")
    for r in o["recent"]:
        ac = {"skip": "neg", "size_down": "warnc", "allow": "pos"}.get(r["action"], "")
        b.append(f"<tr><td>{e(str(r['ts'] or '')[:16].replace('T', ' '))}</td><td>{e(str(r['symbol'] or '').split('/')[0])}</td><td>{e(str(r['strategy'] or ''))}</td>"
                 f"<td>{e(str(r['side'] or ''))}</td><td class={ac}>{e(r['action'])}</td><td>{_n(r['size_multiplier'], '{:.2f}')}</td><td>{_n(r['confidence'], '{:.2f}')}</td>"
                 f"<td>{e(str(r['source'] or ''))}</td><td class=wrapt>{e('; '.join(map(str, r['reasons']))[:240])}</td></tr>")
    if not o["recent"]:
        b.append("<tr><td colspan=9 class=mute>No decisions logged yet.</td></tr>")
    b.append("</table></div>")

    if st:
        b.append("<h2>Trader: open and pending</h2><div class=wrap><table><tr><th>Strategy</th><th>Coin</th><th>Side</th><th>Status</th><th>Entry</th><th>Mark</th><th>Stop</th><th>Target</th><th>R now</th><th>Risk</th></tr>")
        for r in st["open"]:
            fl = f" ({float(r['filled']) * 100:.0f}% filled)" if r.get("filled") is not None and r["status"] == "open" else ""
            b.append(f"<tr><td>{e(r['name'])}</td><td>{e(r['coin'])}</td><td>{r['side']}</td><td>{e(r['status'] + fl)}</td><td>{_px(r['entry'] or r['planned_entry'])}</td>"
                     f"<td>{_px(r['mark'])}</td><td>{_px(r['stop'])}</td><td>{_px(r['target'])}</td><td class='{_cls(r['r_now'])}'>{_n(r['r_now'], '{:+.2f}')}</td><td>{_n(r['risk_pct'], '{:.2f}%')}</td></tr>")
        if not st["open"]:
            b.append("<tr><td colspan=10 class=mute>Nothing open.</td></tr>")
        b.append("</table></div><h2>Trader: by strategy</h2><div class=wrap><table><tr><th>Strategy</th><th>Trades</th><th>Win</th><th>Avg R</th><th>Total R</th></tr>")
        for k, name in (("swing", "Trend Pullback Swing"), ("ladder", "Sweep Reversal Ladder"), ("ab", "Strategy AB")):
            s = st["stats"].get(k) or dict(trades=0, win_pct=None, avg_r=None, total_r=0.0)
            if not s["trades"] and not lim.get(f"{k}_enabled"):
                continue                                   # a strategy this instance does not run and never traded
            b.append(f"<tr><td>{name}</td><td>{s['trades']}</td><td>{_n(s['win_pct'], '{:.0f}%')}</td><td class='{_cls(s['avg_r'])}'>{_n(s['avg_r'], '{:+.2f}')}</td>"
                     f"<td class='{_cls(s['total_r'])}'>{_n(s['total_r'], '{:+.1f}')}</td></tr>")
        b.append("</table></div>")
        ab = st.get("ab")
        if lim.get("ab_enabled") and ab:
            b.append("<h2>Strategy AB report</h2><div class=wrap><table><tr><th>Side / funding at entry (longs)</th><th>Trades</th><th>Win</th><th>Avg R</th><th>Total R</th><th>R after sizing</th></tr>")
            for label, k in (("long", "long"), (f"long, funding negative (x{lim.get('ab_funding_mult', 1):g})", "funding_negative"), ("long, funding zero or positive (x1)", "funding_other"),
                             ("long, funding unknown (x1)", "funding_unknown"), ("short", "short"), ("all", "all")):
                a = ab[k]
                if k in ("funding_unknown", "short") and not a["trades"]:
                    continue
                b.append(f"<tr><td>{label}</td><td>{a['trades']}</td><td>{_n(a['win_pct'], '{:.0f}%')}</td><td class='{_cls(a['avg_r'])}'>{_n(a['avg_r'], '{:+.2f}')}</td>"
                         f"<td class='{_cls(a['total_r'])}'>{_n(a['total_r'], '{:+.1f}')}</td><td class='{_cls(a['sized_r'])}'>{_n(a['sized_r'], '{:+.1f}')}</td></tr>")
            b.append("</table></div><div class=sub>Backtest: longs +0.34R per trade with negative funding, +0.03R otherwise; shorts about +0.41R either way (best in down markets). Judge this instance on these rows after 100 trades.</div>")
        b.append("<h2>Trader: closed trades (last 30)</h2><div class=wrap><table><tr><th>Closed</th><th>Strategy</th><th>Coin</th><th>Side</th><th>Entry</th><th>Exit</th><th>Why</th><th>PnL</th><th>R</th></tr>")
        for t in st["recent"]:
            b.append(f"<tr><td>{e(str(t.get('closed_at', ''))[:16].replace('T', ' '))}</td><td>{e(t.get('strategy', ''))}</td><td>{e(t.get('coin', ''))}</td><td>{e(t.get('side', ''))}</td>"
                     f"<td>{_px(t.get('entry'))}</td><td>{_px(t.get('exit_price'))}</td><td>{e(t.get('exit_reason', ''))}</td>"
                     f"<td class='{_cls(t.get('pnl_usd'))}'>{_n(t.get('pnl_usd'), '{:+,.2f}')}</td><td class='{_cls(t.get('r'))}'>{_n(t.get('r'), '{:+.2f}')}</td></tr>")
        if not st["recent"]:
            b.append("<tr><td colspan=9 class=mute>No closed trades yet.</td></tr>")
        b.append("</table></div>")
        wl = st.get("watchlist") or []
        if wl:
            b.append(f"<h2>Watchlist ({len(wl)} coins scanned every 15 min)</h2><div class='sub chips'>" + "".join(f"<span>{e(c)}</span>" for c in wl) + "</div>")
    only_ab = lim.get("ab_enabled") and not lim["swing_enabled"] and not lim["ladder_enabled"]
    basis = ("Backtest basis: Strategy AB, 25 coins, about one year, fees and slippage included, in sample: longs about +0.34R per trade at the midpoint limit (negative funding +0.34R vs +0.03R otherwise), "
             "shorts about +0.41R. A paper-trade candidate, not a proven edge. Not advice." if only_ab else
             "Backtest basis: swing +0.29R per trade over 4 years, ladder about +0.43R from one year (an upper estimate). Not advice.")
    b.append(f"<p class=sub>{basis}</p></main></body></html>")
    return "".join(b)
