import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "crossboard"))
import watchlist as w


def candles(n=700, seed=1):
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n)))
    return pd.DataFrame({"t": 1_700_000_000 // 14400 * 14400 + np.arange(n) * 14400, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c})


def test_change_uses_the_close_that_many_days_back():
    df = candles()
    assert w.change(df, 200.0, 7) == round((200 / df.c.iloc[-43] - 1) * 100, 1)
    assert w.change(df.tail(20), 200.0, 7) is None


def test_scan_keeps_every_coin_even_when_one_fails():
    tk = [dict(symbol=c[0] + "_USDT", lastPrice=5.0, amount24=1e6 if c[0] == "CKB" else 9e6) for c in w.COINS if c[0] not in ("QRL", "TAO")]     # TAO missing
    calls = []
    analyze = lambda sym, vol, df: calls.append(sym) or dict(signal="long" if sym == "SOL_USDT" else None, armed="short" if sym == "BTC_USDT" else "", group="")
    w.scan(lambda url: tk, lambda sym: candles(), analyze, spot=lambda c: (candles(), 1.3, 7e4))
    rows = {r["symbol"]: r for r in w.STATE["rows"]}
    assert len(rows) == len(w.COINS) == 17 and w.STATE["scanned"] == 16 and w.STATE["error"] == "no data for TAO"
    assert rows["TAO"]["price"] is None and rows["TAO"]["status"] == "live"
    assert rows["SOL"]["a"] == "SIGNAL long" and rows["BTC"]["a"] == "armed short" and rows["ETH"]["a"] == "none"
    assert rows["QRL"]["a"] is None and rows["QRL"]["thin"] and rows["QRL"]["price"] == 1.3 and "QRL_USDT" not in calls
    assert rows["CKB"]["thin"] and not rows["SOL"]["thin"] and rows["SOL"]["tested"] and not rows["ALGO"]["tested"]


def test_only_strategy_a_ab_and_the_watchlist_are_served(monkeypatch):
    pytest.importorskip("fastapi"); pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    import app
    monkeypatch.setattr(app, "TOKEN", "t k")
    c = TestClient(app.app)                                   # no `with`: the scanners do not start
    for page, title in (("/", "Strategy A<"), ("/ab", "Strategy AB<"), ("/watchlist", "Quantum watchlist<")):
        assert c.get(page).status_code == 401
        html = c.get(page, params={"token": "t k"}).text
        assert title in html and "daytrade" not in html and "screener-d" not in html and html.count("data-nav href") == 3
    for old in ("/daytrade", "/screener-d"):
        r = c.get(old, params={"token": "t k"}, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "/?token=t%20k"
        assert c.get("/api" + old, params={"token": "t k"}).status_code == 404
    assert c.get("/api/watchlist").status_code == 401 and c.get("/api/watchlist", params={"token": "t k"}).status_code == 200


def test_spot_candles_join_two_pages_in_order():
    t0, step = 1_700_000_000 // 14400 * 14400 * 1000, 14_400_000
    bars = [[t0 + i * step, "1", "2", "0.5", str(i + 1), "9"] for i in range(1000)]

    def get_json(path):
        if path.startswith("ticker"):
            return dict(lastPrice="1.5", quoteVolume="70000")
        end = int(path.split("endTime=")[1]) if "startTime" in path and "endTime" in path else 10 ** 15       # like MEXC: endTime alone is ignored
        return [b for b in bars if b[0] <= end][-500:]
    df, price, vol = w.spot_candles("QRL", get_json)
    assert len(df) == 1000 and df.t.is_monotonic_increasing and df.t.is_unique and (price, vol) == (1.5, 70000.0)
    assert w.change(df, price, 90) is not None
