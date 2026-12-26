import asyncio
import json
from datetime import datetime, timedelta, timezone

from aiohttp.test_utils import TestClient, TestServer

from cryptp.fundamentals import FundamentalsService, parse_calendar, parse_rss, risk_from, tag_event
from cryptp.webhook import create_app

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)
CAL = [
    {"title": "CPI m/m", "country": "USD", "date": "2026-10-14T08:30:00-04:00", "impact": "High", "forecast": "0.6%", "previous": "0.4%"},   # 12:30 UTC
    {"title": "Core PPI m/m", "country": "USD", "date": "2026-10-15T08:30:00-04:00", "impact": "High", "forecast": "0.3%", "previous": "0.2%"},
    {"title": "GDP m/m", "country": "GBP", "date": "2026-10-14T12:10:00+00:00", "impact": "High", "forecast": "", "previous": ""},
    {"title": "Bank Holiday", "country": "USD", "date": "2026-10-14T12:00:00+00:00", "impact": "Holiday"},
    {"title": "Junk", "date": "not a date"},
]
RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Bitcoin exchange hacked, $80M drained</title><link>https://x/1</link><pubDate>Wed, 14 Oct 2026 10:00:00 +0000</pubDate></item>
<item><title>ETH staking inflows rise</title><link>https://x/2</link><pubDate>Wed, 14 Oct 2026 11:00:00 +0000</pubDate></item>
<item><title>Old hack story</title><link>https://x/3</link><pubDate>Mon, 12 Oct 2026 11:00:00 +0000</pubDate></item>
<item><title>No date</title><link>https://x/4</link></item></channel></rss>"""


def ev(): return parse_calendar(CAL)


def test_parse_converts_to_utc_skips_junk_and_tags_majors():
    e = ev()
    assert len(e) == 4 and e[0]["ts"].tzinfo is not None
    cpi = next(x for x in e if x["title"] == "CPI m/m")
    assert cpi["ts"] == datetime(2026, 10, 14, 12, 30, tzinfo=timezone.utc) and cpi["tag"] == "CPI" and cpi["major"]
    assert tag_event("Federal Funds Rate") == ("FOMC", True) and tag_event("Non-Farm Employment Change") == ("NFP", True)
    assert tag_event("Core PPI m/m") == ("PPI", False) and tag_event("Something else") == (None, False)


def test_block_inside_major_window_and_resume_time():
    r = risk_from(ev(), [], NOW)                                   # CPI 12:30, major window 11:30-14:30; 30 min before is inside
    assert r["status"] == "BLOCK" and r["no_trade"] and r["resume_at"] == "2026-10-14T14:30:00Z"
    assert r["active_events"][0]["title"] == "CPI m/m" and r["data_ok"]


def test_window_edges_and_only_counted_currency_and_impact():
    e = ev()
    assert risk_from(e, [], datetime(2026, 10, 14, 11, 29, tzinfo=timezone.utc))["status"] == "CAUTION"      # just before the window: event is due soon
    assert risk_from(e, [], datetime(2026, 10, 14, 14, 31, tzinfo=timezone.utc))["status"] == "CLEAR"        # after the window; Core PPI is 22h away
    # GBP GDP at 12:10 and the USD holiday never block with defaults
    only_gbp = risk_from([x for x in e if x["currency"] == "GBP"], [], datetime(2026, 10, 14, 12, 10, tzinfo=timezone.utc))
    assert only_gbp["status"] == "CLEAR"
    assert risk_from([x for x in e if x["currency"] == "GBP"], [], datetime(2026, 10, 14, 12, 10, tzinfo=timezone.utc), currencies=("GBP",))["no_trade"]


def test_ordinary_event_uses_narrow_window():
    t = datetime(2026, 10, 15, 12, 30, tzinfo=timezone.utc)          # Core PPI 12:30 UTC: narrow window 30 before / 60 after
    assert risk_from(ev(), [], t - timedelta(minutes=31))["no_trade"] is False
    assert risk_from(ev(), [], t - timedelta(minutes=29))["no_trade"] is True
    assert risk_from(ev(), [], t + timedelta(minutes=61))["no_trade"] is False


def test_overlapping_windows_chain_the_resume_time():
    cal = parse_calendar([{"title": "Core PPI m/m", "country": "USD", "date": "2026-10-14T13:00:00+00:00", "impact": "High"},
                          {"title": "Retail Sales m/m", "country": "USD", "date": "2026-10-14T13:50:00+00:00", "impact": "High"}])
    r = risk_from(cal, [], datetime(2026, 10, 14, 13, 10, tzinfo=timezone.utc))
    assert r["resume_at"] == "2026-10-14T14:50:00Z"


def test_severe_recent_news_is_caution_not_block_and_old_news_ignored():
    news = parse_rss(RSS, "T")
    assert len(news) == 3 and news[0]["coins"] == ["BTC"] and news[0]["severe"] and not news[1]["severe"]
    r = risk_from([], news, NOW)
    assert r["status"] == "CAUTION" and not r["no_trade"] and len(r["severe_news"]) == 1
    assert risk_from([], news, NOW + timedelta(days=2))["status"] == "CLEAR"


def test_unknown_when_no_calendar_data():
    assert risk_from([], [], NOW, data_ok=False)["status"] == "UNKNOWN"


def fetcher(cal=True, rss=True, calls=None):
    def f(url):
        if calls is not None:
            calls.append(url)
        if "ff_calendar" in url:
            if not cal:
                raise OSError("429")
            if "nextweek" in url:
                raise OSError("404")
            return json.dumps(CAL)
        if not rss:
            raise OSError("down")
        return RSS
    return f


def test_service_caches_survives_failures_and_goes_stale():
    calls = []
    clock = [NOW]
    s = FundamentalsService(fetcher(calls=calls), feeds={"T": "http://t/rss"}, clock=lambda: clock[0])
    assert s.risk(NOW)["status"] == "BLOCK"
    n = len(calls)
    s.risk(NOW)
    assert len(calls) == n                                          # cached
    assert "calendar1" in s.get(NOW)["errors"]                      # missing next week is reported, not fatal
    s.fetch_text = fetcher(cal=False, rss=False)
    s.risk(NOW, force=True)                                         # refresh fails: previous data kept
    assert s.risk(NOW)["status"] == "BLOCK" and "calendar0" in s.get(NOW)["errors"]
    clock[0] = NOW + timedelta(hours=13)
    assert s.risk(NOW)["status"] == "UNKNOWN"   # older than max_stale_hours


def test_service_with_nothing_cached_is_unknown_not_clear():
    s = FundamentalsService(fetcher(cal=False), feeds={})
    r = s.risk(NOW)
    assert r["status"] == "UNKNOWN" and not r["data_ok"] and not r["no_trade"]


def test_http_routes_and_token():
    # the HTTP pages use the real clock, so the served event must be dated relative to today (fixed dates expire)
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    def fetch(url):
        if "ff_calendar" in url:
            return json.dumps([dict(CAL[0], date=soon)])
        return RSS
    svc = FundamentalsService(fetch, feeds={"T": "http://t/rss"})

    class Agent: pass

    async def run():
        app = create_app(Agent(), "s", dashboard_token="tok", fundamentals=svc)
        async with TestClient(TestServer(app)) as c:
            assert (await c.get("/api/fundamentals/risk")).status == 403
            r = await c.get("/api/fundamentals/risk?token=tok")
            assert r.status == 200 and (await r.json())["status"] in ("BLOCK", "CAUTION", "CLEAR")
            j = await (await c.get("/api/fundamentals?token=tok")).json()
            assert j["events"][0]["title"] == "CPI m/m" and j["news"]
            page = await c.get("/fundamentals?token=tok")
            assert page.status == 200 and "Fundamentals" in await page.text()
        async with TestClient(TestServer(create_app(Agent(), "s"))) as c:
            assert (await c.get("/api/fundamentals/risk")).status == 404
    asyncio.run(run())


def test_orchestrator_context_shape():
    s = FundamentalsService(fetcher(), feeds={"T": "http://t/rss"}, clock=lambda: NOW)
    c = s.get_context("SOL/USDT:USDT", now=NOW)
    assert set(c) == {"as_of", "events", "news", "blackout", "blackout_reason", "degraded"}
    assert c["blackout"] is True and "CPI m/m" in c["blackout_reason"] and c["degraded"] is False and "no-trade until 2026-10-14T14:30:00Z" in c["blackout_reason"]
    e = next(x for x in c["events"] if x["name"] == "CPI m/m")
    assert e["impact"] == "high" and e["ts"] == "2026-10-14T12:30:00Z"
    assert all(set(n) == {"headline", "ts", "source", "sentiment", "symbols"} for n in c["news"])
    assert c["news"] == []                                          # the BTC and ETH headlines do not mention SOL
    btc = s.get_context("BTC", now=NOW)["news"]
    assert [n["sentiment"] for n in btc] == ["negative"] and btc[0]["symbols"] == ["BTC"]
    assert len(s.get_context(now=NOW)["news"]) == 2                 # no symbol: all headlines from the last 24h
    s.clock = lambda: NOW + timedelta(hours=13)
    assert s.get_context(now=NOW)["degraded"] is True and s.get_context(now=NOW)["blackout"] is False
