import asyncio
import json
from datetime import datetime, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from cryptp.analyst import build_report, load_ledger, orchestrator_summary, render_html, render_text, report_from_file
from cryptp.webhook import create_app

NOW = datetime(2026, 10, 13, 12, tzinfo=timezone.utc)
EV = [
    {"type": "deposit", "ts": "2026-10-01T00:00:00Z", "amount": 1000},
    {"type": "deposit", "ts": "2026-10-05T00:00:00Z", "amount": 500},
    {"type": "withdrawal", "ts": "2026-10-06T00:00:00Z", "amount": 100},
    {"type": "trade", "id": "a", "strategy": "trend", "symbol": "ETH/USDT:USDT", "side": "long", "qty": 1, "entry_px": 100, "stop_px": 95,
     "entry_liquidity": "maker", "exit_px": 110, "exit_liquidity": "maker", "entry_ts": "2026-10-02T00:00:00Z", "exit_ts": "2026-10-02T08:00:00Z",
     "fee_entry": 0.02, "fee_exit": 0.022, "funding_paid": 0.0, "intended_entry_px": 100, "intended_exit_px": 110},
    {"type": "trade", "id": "b", "strategy": "sweep", "symbol": "SOL/USDT:USDT", "side": "short", "qty": 10, "entry_px": 50, "stop_px": 52,
     "entry_liquidity": "taker", "exit_px": 52, "exit_liquidity": "taker", "entry_ts": "2026-10-03T00:00:00Z", "exit_ts": "2026-10-03T08:00:00Z",
     "intended_entry_px": 50, "intended_exit_px": 51.5},
    {"type": "trade", "id": "c", "strategy": "trend", "symbol": "BTC/USDT:USDT", "side": "long", "qty": 0.1, "entry_px": 60000, "stop_px": 58800,
     "entry_liquidity": "taker", "entry_ts": "2026-10-13T00:00:00Z"},
    {"type": "mark", "symbol": "BTC/USDT:USDT", "px": 60600},
]


def test_balance_equity_and_r():
    r = build_report(EV, now=NOW)
    a = next(t for t in r["closed_trades"] if t["id"] == "a")
    assert a["net"] == pytest.approx(10 - 0.042) and a["r_net"] == pytest.approx((10 - 0.042) / 5)
    b = next(t for t in r["closed_trades"] if t["id"] == "b")
    assert b["gross"] == pytest.approx(-20)
    assert b["fees"] == pytest.approx(50 * 10 * 0.0006 + 52 * 10 * 0.0006)           # taker both legs, estimated
    assert b["slippage"] == pytest.approx((52 - 51.5) * 10)                           # short buying back 0.5 above intended
    assert "fee_entry" in b["estimated"]
    assert r["capital"]["net_funds"] == 1400
    assert r["capital"]["balance"] == pytest.approx(1400 + a["net"] + b["net"])
    c = r["open_positions"][0]
    assert c["gross"] == pytest.approx(60) and r["pnl"]["unrealized"] == pytest.approx(c["net"])
    assert r["capital"]["equity"] == pytest.approx(r["capital"]["balance"] + c["net"])
    assert r["exposure"]["notional"] == pytest.approx(6000) and r["exposure"]["open_risk"] == pytest.approx(120)
    assert set(r["by_strategy"]) == {"trend", "sweep"}


def test_missing_mark_stop_and_bad_lines(tmp_path):
    ev = [{"type": "deposit", "amount": 100}, {"type": "trade", "id": "x", "symbol": "ETH", "qty": 1, "entry_px": 10},
          {"type": "deposit", "amount": "oops"}, {"type": "trade", "qty": 1}]
    r = build_report(ev, now=NOW)
    assert r["pnl"]["unrealized"] == 0 and r["capital"]["equity"] == 100
    assert sum("skipped bad" in w for w in r["warnings"]) == 2 and any("no mark" in w for w in r["warnings"])
    p = tmp_path / "l.jsonl"
    p.write_text(json.dumps(ev[0]) + "\n{broken\n")
    events, problems = load_ledger(p)
    assert len(events) == 1 and len(problems) == 1
    assert load_ledger(tmp_path / "none")[0] == []


def test_limits_flagged_and_empty_ledger():
    r = build_report(EV, cfg={"max_leverage": 1.0, "max_open_risk_pct": 1.0}, now=NOW)
    assert any("x equity" in w for w in r["warnings"]) and any("of equity" in w for w in r["warnings"])
    assert build_report([], now=NOW)["capital"]["equity"] == 0
    assert "Financial analyst" in render_text(r) and "<table" in render_html(r)


def test_orchestrator_summary(tmp_path):
    p = tmp_path / "o.jsonl"
    p.write_text('{"action":"allow"}\n{"action":"size_down","size_multiplier":0.5}\nnot json\n{"action":"skip"}\n')
    s = orchestrator_summary(p)
    assert s["decisions"] == {"allow": 1, "size_down": 1, "skip": 1} and s["avg_size_multiplier"] == 0.5
    assert orchestrator_summary(tmp_path / "none") is None


def test_routes_and_token(tmp_path):
    led = tmp_path / "l.jsonl"
    led.write_text("\n".join(json.dumps(e) for e in EV))

    async def go():
        app = create_app(None, "s", None, "tok", analyst=lambda: report_from_file(led))
        async with TestClient(TestServer(app)) as c:
            assert (await c.get("/api/analyst")).status == 403
            r = await c.get("/api/analyst?token=tok")
            assert (await r.json())["capital"]["net_funds"] == 1400
            assert "Financial analyst" in await (await c.get("/analyst?token=tok")).text()
        async with TestClient(TestServer(create_app(None, "s"))) as c:
            assert (await c.get("/api/analyst")).status == 404
    asyncio.run(go())
