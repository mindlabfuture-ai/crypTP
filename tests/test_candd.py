import asyncio

import numpy as np
import pandas as pd
from aiohttp.test_utils import TestClient, TestServer

from cryptp import candd
from cryptp.webhook import create_app


def frame(o, h, l, c, start="2026-08-03", freq="15min"):
    ts = pd.date_range(start, periods=len(c), freq=freq, tz="UTC")
    return pd.DataFrame({"ts": ts, "open": o, "high": h, "low": l, "close": c})


def walk(n, seed=1, step=0.004, start=100.0):
    r = np.random.default_rng(seed)
    c = start * np.exp(np.cumsum(r.normal(0, step, n)))
    o = np.r_[start, c[:-1]]
    return frame(o, np.maximum(o, c) * 1.002, np.minimum(o, c) * 0.998, c)


def h4_from(m15):
    d = m15.set_index("ts").resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return d.reset_index()


def prep_long(m15):
    return candd._prep_side(m15, False)


def test_short_history_is_reported_not_guessed():
    m = walk(500)
    assert candd.evaluate(m, h4_from(m), "X")["state"] == "INSUFFICIENT_HISTORY"


def test_ladder_trade_fills_levels_and_stops_out():
    # flat 100, ATR ~ 1; a bullish displacement candle leaves a gap 102..104 (candle 1 high 102, candle 3 low 104), then price dips
    n = 60
    o = np.full(n, 100.0); h = np.full(n, 100.5); l = np.full(n, 99.5); c = np.full(n, 100.0)
    k = 20                                               # CHoCH bar
    o[22], h[22], l[22], c[22] = 101.6, 102.0, 99.8, 101.8     # candle 1 of the gap (high 102)
    o[23], h[23], l[23], c[23] = 101.8, 107.0, 101.7, 106.5    # displacement candle (body 4.7 >> ATR)
    o[24], h[24], l[24], c[24] = 106.5, 107.5, 104.0, 105.0    # candle 3, low 104 -> gap 102..104, FVG forms on bar 24
    o[25:], h[25:], l[25:], c[25:] = 105.0, 105.5, 104.5, 105.0   # price stays above the gap...
    l[26] = 102.9                                              # ...then dips to the middle of the gap (103), not below the far edge
    c[26] = 103.5
    P = dict(ts=pd.date_range("2026-08-03", periods=n, freq="15min", tz="UTC"), o=o, h=h, l=l, c=c, n=n, a=np.full(n, 1.0))
    t = candd._ladder_trade(P, k, swl=99.0)
    # levels: top 104, half 103.5, middle 103 (weights 1:2:3), average (104 + 2*103.5 + 3*103) / 6 = 103.3333, stop 99 - 0.3 = 98.7
    assert t["state"] == "OPEN" and np.allclose(t["levels"], [104.0, 103.5, 103.0]) and abs(t["avg"] - 103.3333333) < 1e-6
    assert abs(t["filled"] - 1.0) < 1e-9 and abs(t["stop"] - 98.7) < 1e-9
    l[30] = 98.0                                               # a deep low inside the validity window fills every level, then the stop hits (stop first)
    t = candd._ladder_trade(P, k, swl=99.0)
    assert t["state"] == "CLOSED" and t["exit"] == "stop" and abs(t["r"] + 1.0) < 1e-9
    l[30] = 104.5
    l[45] = 98.0                                               # stop after the ladder expired
    l[26] = 103.8                                              # only the top level (weight 1/6) fills: loses 1/6 * (104 - 98.7) / risk
    t = candd._ladder_trade(P, k, swl=99.0)
    assert t["state"] == "CLOSED" and abs(t["filled"] - 1 / 6) < 1e-9 and abs(t["r"] + 1.0) < 1e-6   # R is measured on the filled size: a stop at the stop price is -1R


def test_ladder_unfilled_is_not_a_trade():
    n = 60
    o = np.full(n, 100.0); h = np.full(n, 100.5); l = np.full(n, 99.5); c = np.full(n, 100.0)
    o[22], h[22], l[22], c[22] = 101.6, 102.0, 99.8, 101.8
    o[23], h[23], l[23], c[23] = 101.8, 107.0, 101.7, 106.5
    o[24], h[24], l[24], c[24] = 106.5, 112.0, 106.0, 111.0    # gap 102..106, price never comes back
    l[25:] = 108.0; h[25:] = 112.0; c[25:] = 110.0; o[25:] = 110.0
    P = dict(ts=pd.date_range("2026-08-03", periods=n, freq="15min", tz="UTC"), o=o, h=h, l=l, c=c, n=n, a=np.full(n, 1.0))
    assert candd._ladder_trade(P, 20, swl=99.0)["state"] == "NONE"


def test_no_lookahead_in_setups():
    m = walk(4000, seed=3, step=0.006)
    h4 = h4_from(m)
    full = candd._setups(prep_long(m), np.ones(len(m), bool))
    cut = 3000
    part = candd._setups(prep_long(m.iloc[:cut].reset_index(drop=True)), np.ones(cut, bool))
    # every setup found on truncated data must also be found, identical, on the full data
    assert all(s in full for s in part if s[0] < cut - candd.PIV - 1)


def test_evaluate_runs_on_random_walk_and_renders():
    m = walk(6000, seed=5, step=0.006)
    row = candd.evaluate(m, h4_from(m), "ABC<>")
    assert row["state"] in candd.ORDER and row["bias"] in ("LONG", "SHORT")
    rep = candd.build_report([row, dict(coin="ERR", state="ERROR", error="boom <b>", bias=None, close=None)])
    page = candd.render_html(rep)
    assert "ABC&lt;&gt;" in page and "<b>" not in page.split("boom")[1][:6] and "Sweep Reversal Ladder screener" in page
    assert "Sweep Reversal Ladder screener" in candd.render_text(rep)


def test_service_isolates_a_failing_symbol_and_caches():
    m = walk(6000, seed=7, step=0.006)
    calls = {"n": 0}

    def f15(coin):
        calls["n"] += 1
        if coin == "BAD":
            raise RuntimeError("down")
        return m

    svc = candd.ScreenerDService(f15, lambda coin: h4_from(m), ["OK", "BAD"], cache_seconds=60)
    rep = svc.get()
    assert {r["coin"]: r["state"] for r in rep["rows"]}["BAD"] == "ERROR"
    svc.get()
    assert calls["n"] == 2                                      # second call served from the cache


def test_route_serves_page_and_json_and_honours_the_token():
    class Svc:
        def get(self):
            return candd.build_report([dict(coin="ETH", state="IDLE", bias="LONG", close=1.0)])

    async def go():
        app = create_app(object(), "secret", None, "tok", screener_d=Svc())
        async with TestClient(TestServer(app)) as cl:
            assert (await cl.get("/screener-d")).status == 403
            r = await cl.get("/screener-d?token=tok")
            assert r.status == 200 and "Sweep Reversal Ladder screener" in await r.text()
            j = await (await cl.get("/api/screener-d?token=tok")).json()
            assert j["rows"][0]["coin"] == "ETH"
        app2 = create_app(object(), "secret")
        async with TestClient(TestServer(app2)) as cl:
            assert (await cl.get("/screener-d")).status == 404
    asyncio.run(go())


def test_target_follows_the_actual_filled_average():
    n = 60
    o = np.full(n, 100.0); h = np.full(n, 100.5); l = np.full(n, 99.5); c = np.full(n, 100.0)
    o[22], h[22], l[22], c[22] = 101.6, 102.0, 99.8, 101.8
    o[23], h[23], l[23], c[23] = 101.8, 107.0, 101.7, 106.5
    o[24], h[24], l[24], c[24] = 106.5, 107.5, 104.0, 105.0
    o[25:], h[25:], l[25:], c[25:] = 105.0, 105.5, 104.5, 105.0
    l[26] = 103.8                                              # only the top level (104) fills
    P = dict(ts=pd.date_range("2026-08-03", periods=n, freq="15min", tz="UTC"), o=o, h=h, l=l, c=c, n=n, a=np.full(n, 1.0))
    t = candd._ladder_trade(P, 20, swl=99.0)
    # filled average 104, stop 98.7, risk 5.3: target 104 + 3 * 5.3 = 119.9 (the planned full-ladder target would be 103.3333 + 3 * 4.6333 = 117.23)
    assert t["state"] == "OPEN" and abs(t["avg_filled"] - 104.0) < 1e-9 and abs(t["target_filled"] - 119.9) < 1e-9 and abs(t["target"] - 117.2333333) < 1e-6
    h[40] = 120.0                                              # reaches the filled-average target: +3R on the filled size
    t = candd._ladder_trade(P, 20, swl=99.0)
    assert t["state"] == "CLOSED" and t["exit"] == "target" and abs(t["r"] - 3.0) < 1e-9


def test_slope_series_uses_closed_candles_only():
    m = walk(6000, seed=11, step=0.006)
    h4 = h4_from(m)
    sl = candd.slope_series(h4, pd.DatetimeIndex(m["ts"]))
    e = candd.ema(h4["close"].astype(float), 200)
    want = np.sign(e - e.shift(candd.SLOPE_BARS)).to_numpy()
    # the value at a 15m bar inside 4H candle k+1 equals the sign computed from candle k (known only once k closed)
    k = len(h4) - 5
    ts = h4["ts"].iloc[k + 1] + pd.Timedelta(minutes=30)
    i = int(np.searchsorted(pd.DatetimeIndex(m["ts"]), ts))
    assert i < len(m) and sl[i] == want[k]
    assert set(np.unique(sl)) <= {-1.0, 0.0, 1.0}


def test_old_screener_c_url_redirects():
    class Svc:
        def get(self):
            return candd.build_report([])

    async def go():
        app = create_app(object(), "secret", None, "tok", screener_d=Svc())
        async with TestClient(TestServer(app)) as cl:
            r = await cl.get("/screener-c?token=tok", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/screener-d?token=tok"
    asyncio.run(go())


def test_universe_is_top_by_volume_without_stock_or_commodity_perps(monkeypatch):
    import io
    import json as _json

    data = {"data": [
        {"symbol": "BTC_USDT", "amount24": 9e9}, {"symbol": "ETH_USDT", "amount24": 5e9}, {"symbol": "TSLASTOCK_USDT", "amount24": 8e9},
        {"symbol": "GOLD_USDT", "amount24": 7e9}, {"symbol": "TINY_USDT", "amount24": 1e3}, {"symbol": "SOL_USDC", "amount24": 6e9},
        {"symbol": "XRP_USDT", "amount24": 3e9}, {"symbol": "ADA_USDT", "amount24": 2.5e6}]}
    monkeypatch.setattr(candd.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(_json.dumps(data).encode()))
    assert candd.fetch_universe(top=3, min_vol=2e6) == ["BTC", "ETH", "XRP"]
    assert candd.fetch_universe(top=10, min_vol=2e6) == ["BTC", "ETH", "XRP", "ADA"]


def test_stale_cache_is_served_at_once_and_refreshed_in_the_background():
    import threading
    import time as _t

    m = walk(6000, seed=9, step=0.006)
    gate, calls = threading.Event(), {"n": 0}

    def f15(coin):
        calls["n"] += 1
        if calls["n"] > 1:
            gate.wait(5)                                        # the refresh scan is slow
        return m

    svc = candd.ScreenerDService(f15, lambda coin: h4_from(m), lambda: ["A"], cache_seconds=0)
    first = svc.get()                                           # nothing cached yet: waits for the scan
    t0 = _t.time()
    second = svc.get()                                          # stale: returned immediately, refresh runs behind it
    assert second is first and _t.time() - t0 < 1
    gate.set()
    for _ in range(100):
        if svc.get() is not first:
            break
        _t.sleep(0.05)
    assert svc.get() is not first


def test_page_lists_idle_coins_in_a_compact_table():
    rep = candd.build_report([dict(coin="AAA", state="IDLE", bias="LONG", close=1.0, dist_pct=12.3), dict(coin="BBB", state="NO_SLOPE", bias="SHORT", close=2.0)])
    page = candd.render_html(rep)
    assert "Nothing to do (2)" in page and "<td>AAA</td>" in page and "+12.3%" in page and 'class="card"' not in page


def test_fetch_retries_a_dropped_connection(monkeypatch):
    import io
    import json as _json

    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise OSError("EOF occurred in violation of protocol")
        return io.BytesIO(_json.dumps({"data": {"ok": 1}}).encode())

    monkeypatch.setattr(candd.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(candd.time, "sleep", lambda s: None)
    assert candd._get_json("http://x")["data"] == {"ok": 1} and calls["n"] == 3


def test_too_frequent_reply_is_retried_then_reported(monkeypatch):
    import io
    import json as _json

    replies = [{"success": False, "code": 510, "message": "Requests are too frequent"}] * 2 + [{"data": {"ok": 1}}]
    monkeypatch.setattr(candd.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(_json.dumps(replies.pop(0)).encode()))
    monkeypatch.setattr(candd.time, "sleep", lambda s: None)
    assert candd._get_json("http://x")["data"] == {"ok": 1}
    always = {"success": False, "code": 510, "message": "Requests are too frequent"}
    monkeypatch.setattr(candd.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(_json.dumps(always).encode()))
    try:
        candd._get_json("http://x")
        raise AssertionError("should have raised")
    except RuntimeError as e:
        assert "510" in str(e) and "too frequent" in str(e)


def test_nonblocking_get_starts_the_first_scan_and_reports_progress():
    import threading
    import time as _t

    m = walk(6000, seed=13, step=0.006)
    gate = threading.Event()

    def f15(coin):
        gate.wait(5)
        return m

    svc = candd.ScreenerDService(f15, lambda coin: h4_from(m), lambda: ["A", "B"], cache_seconds=60)
    assert svc.get(block=False) is None                         # nothing cached: scan started in the background
    assert svc.get(block=False) is None and svc.progress == (0, 2)
    page = candd.render_scanning(svc.progress)
    assert "0 of 2" in page and 'http-equiv="refresh"' in page
    gate.set()
    for _ in range(200):
        if svc.get(block=False) is not None:
            break
        _t.sleep(0.05)
    rep = svc.get(block=False)
    assert rep is not None and {r["coin"] for r in rep["rows"]} == {"A", "B"} and svc.progress == (2, 2)
