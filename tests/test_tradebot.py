import json

import numpy as np
import pandas as pd
import pytest

from cryptp.tradebot import engine as eng_mod
from cryptp.tradebot.config import Costs, Settings, load_settings
from cryptp.tradebot.engine import Engine
from cryptp.tradebot.ledger import trade_event
from cryptp.tradebot.live import LiveBroker, LiveDisabled
from cryptp.tradebot.model import CANCELLED, CLOSED, LADDER, OPEN, PENDING, SWING, Pos
from cryptp.tradebot.risk import RiskManager
from cryptp.tradebot.signals import LadderSetup, SwingSignal, swing_signal
from cryptp.tradebot.sim import BAR, advance
from cryptp.tradebot.state import State

NOCOST = Costs(fee_rate=0.0, slippage_bps=0.0)
T0 = pd.Timestamp("2026-08-03 00:00", tz="UTC")


def candles(rows, start=T0):
    """rows of (open, high, low, close), one per 15m candle."""
    ts = pd.date_range(start, periods=len(rows), freq="15min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"]).assign(ts=ts)[["ts", "open", "high", "low", "close"]]


def swing(side=1, stop=98.0, rr=5.0, cap=T0 + pd.Timedelta(hours=40)):
    return Pos(id="swing:X:1", strategy=SWING, coin="X", side=side, status=PENDING, created="", stop=stop, rr=rr, risk_usd=2.0, qty=1.0, risk_pct=0.2,
               entry_after=T0.isoformat(), cap_close=cap.isoformat(), min_risk_pct=0.2, last_ts=(T0 - BAR).isoformat())


def ladder(side=1, levels=(104.0, 103.5, 103.0), stop=98.7, far=102.0, valid_bars=16, fvg_close=T0):
    w = [1 / 6, 2 / 6, 3 / 6]
    return Pos(id="ladder:X:1", strategy=LADDER, coin="X", side=side, status=PENDING, created="", stop=stop, rr=3.0, risk_usd=2.0, qty=6.0, risk_pct=0.2,
               levels=list(levels), weights=w, filled=[False] * 3, far_edge=far, valid_until=(fvg_close + valid_bars * BAR).isoformat(),
               cap_bars=288, last_ts=(fvg_close - BAR).isoformat())


# ---- simulator: swing ----
def test_swing_long_hits_5r_target_and_reports_r():
    p = swing()
    advance(p, candles([(100, 100.5, 99.5, 100), (100, 110.0, 99.9, 109)]), NOCOST, lambda pos, px: 1.0)
    assert p.status == CLOSED and p.exit_reason == "target" and p.entry == 100 and abs(p.target - 110) < 1e-9
    assert abs(p.r - 5.0) < 1e-9 and abs(p.pnl_usd - 10.0) < 1e-9


def test_swing_stop_is_checked_before_target_on_the_same_candle():
    p = swing()
    advance(p, candles([(100, 111.0, 97.0, 100)]), NOCOST, lambda pos, px: 1.0)
    assert p.exit_reason == "stop" and abs(p.r + 1.0) < 1e-9


def test_swing_gap_through_stop_fills_at_the_open():
    p = swing()
    advance(p, candles([(100, 100.5, 99.5, 100), (95.0, 96.0, 94.0, 95.0)]), NOCOST, lambda pos, px: 1.0)
    assert p.exit_price == 95.0 and p.r < -2.4


def test_swing_short_is_the_mirror():
    p = swing(side=-1, stop=102.0)
    advance(p, candles([(100, 100.2, 99.0, 99.5), (99.5, 99.8, 89.5, 90.0)]), NOCOST, lambda pos, px: 1.0)
    assert p.exit_reason == "target" and abs(p.exit_price - 90.0) < 1e-9 and abs(p.r - 5.0) < 1e-9


def test_swing_costs_reduce_r_and_time_cap_exits_at_close():
    p = swing(cap=T0 + pd.Timedelta(minutes=45))
    rows = [(100, 100.5, 99.5, 100)] * 2 + [(100, 100.5, 99.5, 101)]
    advance(p, candles(rows), Costs(fee_rate=0.0006, slippage_bps=10), lambda pos, px: 1.0)
    assert p.exit_reason == "time cap" and p.closed_at.startswith("2026-08-03T00:45")
    assert p.fees_usd > 0 and p.r < 0.5 and abs(p.entry - 100.1) < 1e-9


def test_swing_waits_for_the_entry_candle_and_cancels_when_not_sized():
    p = swing()
    p.entry_after = (T0 + 2 * BAR).isoformat()
    advance(p, candles([(100, 101, 99, 100)] * 2), NOCOST, lambda pos, px: 1.0)
    assert p.status == PENDING
    advance(p, candles([(100, 101, 99, 100)] * 3), NOCOST, lambda pos, px: 0.0)
    assert p.status == CANCELLED


# ---- simulator: ladder ----
def test_ladder_partial_fill_moves_target_to_filled_average():
    p = ladder()
    advance(p, candles([(105, 105.5, 103.8, 104.5)]), NOCOST)       # only the top level (104) fills
    assert p.status == OPEN and p.filled == [True, False, False] and abs(p.entry - 104.0) < 1e-9
    assert abs(p.target - (104 + 3 * 5.3)) < 1e-9


def test_ladder_full_fill_then_stop_is_minus_one_r():
    p = ladder()
    advance(p, candles([(105, 105.5, 102.9, 104.0), (104, 104.2, 98.0, 98.5)]), NOCOST)
    assert p.exit_reason == "stop" and abs(p.r + 1.0) < 1e-9
    assert abs(p.entry - (104 + 2 * 103.5 + 3 * 103) / 6) < 1e-9


def test_ladder_target_is_3r_from_the_actual_average():
    p = ladder()
    risk = (104 + 2 * 103.5 + 3 * 103) / 6 - 98.7
    avg = 98.7 + risk
    advance(p, candles([(105, 105.5, 102.9, 104.0), (104, avg + 3 * risk + 0.1, 103.5, 110)]), NOCOST)
    assert p.exit_reason == "target" and abs(p.r - 3.0) < 1e-9


def test_ladder_cancels_when_a_close_goes_beyond_the_gap_or_the_window_expires():
    p = ladder()
    advance(p, candles([(105, 105.5, 104.5, 105), (105, 105.0, 99.0, 101.5)]), NOCOST)        # close 101.5 < far edge 102
    assert p.status == CANCELLED and "beyond the gap" in p.note
    q = ladder(valid_bars=2)
    advance(q, candles([(106, 107, 105, 106)] * 4), NOCOST)
    assert q.status == CANCELLED and "expired" in q.note


def test_ladder_short_mirror_fills_on_highs():
    p = ladder(side=-1, levels=(96.0, 96.5, 97.0), stop=101.3, far=98.0)
    advance(p, candles([(95, 97.1, 94.5, 95.5)]), NOCOST)
    assert p.status == OPEN and all(p.filled)


# ---- risk ----
def mk_state(tmp_path, equity=1000.0):
    return State.load(str(tmp_path / "st"), equity)


def test_risk_sizes_by_risk_and_caps_leverage(tmp_path):
    s = Settings(kill_file=str(tmp_path / "KILL"))
    rm, st = RiskManager(s), mk_state(tmp_path)
    qty, why = rm.approve(st, "X", 0.2, 100.0, 98.0)
    assert why == "ok" and abs(qty - 1.0) < 1e-9                    # 0.2% of 1000 = 2 USDT over a 2 USDT stop
    qty, _ = rm.approve(st, "X", 0.2, 100.0, 99.99)                  # tiny stop would need huge size: capped at 3x leverage
    assert abs(qty - 30.0) < 1e-9


def test_risk_blocks_daily_loss_kill_duplicates_and_open_risk(tmp_path):
    s = Settings(kill_file=str(tmp_path / "KILL"))
    s.risk.max_open_positions, s.risk.max_open_risk_pct = 2, 0.5
    rm, st = RiskManager(s), mk_state(tmp_path)
    st.positions.append(swing())
    assert "already has a position" in rm.approve(st, "X", 0.2, 100, 98)[1]
    assert rm.approve(st, "Y", 0.2, 100, 98)[0] > 0
    st.positions.append(Pos(**{**swing().__dict__, "coin": "Y", "risk_usd": 2.0}))
    assert "max open positions" in rm.approve(st, "Z", 0.2, 100, 98)[1]
    st.positions.pop()
    st.positions[0].risk_usd = 4.5
    assert "open risk" in rm.approve(st, "Z", 0.2, 100, 98)[1]
    st.positions.clear()
    st.day_pnl = -10.01
    assert "daily loss" in rm.approve(st, "Z", 0.2, 100, 98)[1]
    st.day_pnl = 0
    (tmp_path / "KILL").write_text("x")
    assert "kill file" in rm.approve(st, "Z", 0.2, 100, 98)[1]


def test_drawdown_in_r_halts_until_resumed(tmp_path):
    s = Settings(kill_file=str(tmp_path / "KILL"))
    rm, st = RiskManager(s), mk_state(tmp_path)
    st.peak_r, st.cum_r = 3.0, -12.5
    assert rm.check_drawdown(st) and "drawdown 15.5R" in st.halt
    assert rm.approve(st, "X", 0.2, 100, 98)[0] == 0


# ---- engine ----
class Feed:
    def __init__(self, m15):
        self.m15 = m15

    def f15(self, coin):
        return self.m15

    def f4(self, coin):
        return pd.DataFrame({"ts": [T0], "open": [1], "high": [1], "low": [1], "close": [1]})


def make_engine(tmp_path, feed, **kw):
    s = Settings(symbols=["X"], state_dir=str(tmp_path / "st"), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "ledger.jsonl"))
    s.costs = NOCOST
    s.ladder.enabled = False
    return Engine(s, State.load(s.state_dir, 1000.0), feed.f15, feed.f4, **kw), s


def sig(now_bar=T0, side=1, stop=98.0, ref=100.0):
    return SwingSignal("X", side, now_bar, ref, stop)


def test_engine_swing_end_to_end_writes_trades_and_analyst_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    feed = Feed(candles([(100, 100.5, 99.5, 100)], start=T0 - BAR))
    e, s = make_engine(tmp_path, feed)
    now = (T0 + pd.Timedelta(minutes=1)).to_pydatetime()
    e.cycle(now)                                              # signal seen, entry candle not closed yet: pending
    assert [p.status for p in e.st.positions] == [PENDING]
    feed.m15 = candles([(100, 100.5, 99.5, 100), (100, 100.5, 99.5, 100), (100, 111.0, 99.9, 110)], start=T0 - BAR)
    e.cycle(now)                                              # dedupe: the same signal is not entered twice; position now fills and hits 5R
    assert e.st.positions == [] and abs(e.st.equity - (1000 + 10.0)) < 1e-6 and abs(e.st.cum_r - 5.0) < 1e-9
    ev = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [x["type"] for x in ev] == ["deposit", "trade"]
    t = ev[1]
    assert t["id"].startswith("swing:X:") and t["stop_px"] == 98.0 and t["exit_px"] == 110.0 and t["strategy"] == "trend_pullback_swing"
    assert t["symbol"] == "X/USDT:USDT" and t["qty"] == pytest.approx(1000 * 0.002 / 2)


def test_engine_stale_signal_is_not_entered(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    e, _ = make_engine(tmp_path, Feed(candles([(100, 101, 99, 100)] * 3)))
    e.cycle((T0 + pd.Timedelta(hours=2)).to_pydatetime())
    assert e.st.positions == []


def test_engine_reviewer_can_size_down_or_skip(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    seen = []

    def reviewer(setup):
        seen.append(setup)
        return {**setup, "risk_pct": setup["risk_pct"] * 0.5}
    e, s = make_engine(tmp_path, Feed(candles([(100, 101, 99, 100)])), reviewer=reviewer)
    e.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    st = seen[0]
    assert st["strategy"] == "trend_pullback_swing" and st["symbol"] == "X/USDT:USDT" and st["side"] == "long" and st["mode"] == "paper"
    assert {"id", "entry", "stop", "targets", "risk_pct", "size_usd", "rationale", "ts"} <= set(st)
    assert e.st.positions[0].risk_pct == pytest.approx(s.risk.swing_risk_pct / 2)
    e2, _ = make_engine(tmp_path / "b", Feed(candles([(100, 101, 99, 100)])), reviewer=lambda x: None)
    e2.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    assert e2.st.positions == []


def test_engine_ladder_placed_only_when_fvg_just_closed_and_replayed_fills(tmp_path, monkeypatch):
    fvg_close = T0 + BAR
    setup = LadderSetup("X", 1, "X:2026-08-03 00:00", [104.0, 103.5, 103.0], [1 / 6, 2 / 6, 3 / 6], 98.7, 102.0, fvg_close, "LADDER")
    monkeypatch.setattr(eng_mod, "ladder_setup", lambda m15, h4, coin: (setup, {}))
    feed = Feed(candles([(105, 106, 104.5, 105), (105, 106, 104.5, 105)]))
    e, s = make_engine(tmp_path, feed)
    s.ladder.enabled, s.swing.enabled = True, False
    e.cycle((fvg_close + pd.Timedelta(minutes=30)).to_pydatetime())              # too old to place resting orders
    assert e.st.positions == []
    e.st.seen.clear()
    e.cycle((fvg_close + pd.Timedelta(minutes=1)).to_pydatetime())
    p = e.st.positions[0]
    assert p.status == PENDING and p.strategy == LADDER and p.valid_until == (fvg_close + 16 * BAR).isoformat()
    feed.m15 = candles([(105, 106, 104.5, 105), (105, 106, 104.5, 105), (105, 105.2, 102.9, 103.4), (103.4, 130, 103.2, 125)])
    e.cycle((fvg_close + pd.Timedelta(minutes=16)).to_pydatetime())
    assert e.st.positions == [] and e.st.cum_r == pytest.approx(3.0)


def test_state_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    feed = Feed(candles([(100, 101, 99, 100)]))
    e, s = make_engine(tmp_path, feed)
    e.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    again = State.load(s.state_dir, 1000.0)
    assert [p.id for p in again.positions] == [p.id for p in e.st.positions] and again.seen == e.st.seen


# ---- signals ----
def synthetic_4h(seed, n=700):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0.0008, 0.012, n)))
    o = np.r_[100, c[:-1]]
    return pd.DataFrame({"ts": pd.date_range("2025-01-01", periods=n, freq="4h", tz="UTC"), "open": o,
                         "high": np.maximum(o, c) * (1 + abs(r.normal(0, 0.004, n))), "low": np.minimum(o, c) * (1 - abs(r.normal(0, 0.004, n))), "close": c})


def test_swing_signal_has_no_lookahead_and_sane_geometry():
    found = 0
    for seed in range(12):
        df = synthetic_4h(seed)
        for end in range(260, len(df)):
            part = df.iloc[:end].reset_index(drop=True)
            s1 = swing_signal(part, "X")
            if s1:
                found += 1
                s2 = swing_signal(df.iloc[:end].copy().reset_index(drop=True), "X")        # same window again: deterministic
                assert s2 and s2.stop == s1.stop and s2.side == s1.side
                assert (s1.ref_price - s1.stop) * s1.side > 0
                assert s1.bar_close == part["ts"].iloc[-1] + pd.Timedelta(hours=4)
    assert found > 0


# ---- live gates ----
class FakeEx:
    def __init__(self, stop_visible=True):
        self.orders, self.stop_visible, self.positions = [], stop_visible, []

    def load_markets(self): ...
    def market(self, s): return {"contractSize": 1}
    def amount_to_precision(self, s, a): return f"{a:.3f}"
    def price_to_precision(self, s, p): return f"{p:.4f}"
    def set_margin_mode(self, *a, **k): ...
    def set_leverage(self, *a, **k): ...
    def cancel_all_orders(self, s): ...
    def cancel_order(self, i, s): ...

    def create_order(self, sym, typ, side, amt, price=None, params=None):
        self.orders.append((sym, typ, side, amt, price, params or {}))
        return {"id": str(len(self.orders))}

    def fetch_open_orders(self, sym):
        return [{"stopLossPrice": o[5]["stopLossPrice"]} for o in self.orders if "stopLossPrice" in o[5]] if self.stop_visible else []

    def fetch_positions(self, syms=None): return self.positions


ENV = {"CRYPTP_LIVE": "yes", "MEXC_API_KEY": "k", "MEXC_API_SECRET": "s"}


def live_settings(tmp_path, enabled=True):
    s = Settings(kill_file=str(tmp_path / "KILL"))
    s.live.enabled, s.live.max_order_usd = enabled, 50.0
    return s


@pytest.mark.parametrize("armed,enabled,env", [(False, True, ENV), (True, False, ENV), (True, True, {**ENV, "CRYPTP_LIVE": "no"}),
                                                (True, True, {"CRYPTP_LIVE": "yes"})])
def test_live_needs_every_gate(tmp_path, armed, enabled, env):
    with pytest.raises(LiveDisabled):
        LiveBroker(live_settings(tmp_path, enabled), armed=armed, exchange=FakeEx(), env=env)


def test_live_swing_entry_has_exchange_stop_and_respects_the_order_cap(tmp_path):
    ex = FakeEx()
    b = LiveBroker(live_settings(tmp_path), armed=True, exchange=ex, env=ENV)
    p = swing()
    p.qty, p.ref_price = 5.0, 100.0                                  # 500 USDT wanted, cap is 50
    b.on_new(p)
    sym, typ, side, amt, _, params = ex.orders[0]
    assert (typ, side, params["stopLossPrice"]) == ("market", "buy", 98.0) and amt == pytest.approx(0.5)


def test_live_flattens_and_writes_kill_when_the_stop_is_not_confirmed(tmp_path):
    ex = FakeEx(stop_visible=False)
    ex.positions = [{"symbol": "X/USDT:USDT", "contracts": 0.5, "side": "long"}]
    b = LiveBroker(live_settings(tmp_path), armed=True, exchange=ex, env=ENV)
    p = swing()
    p.qty, p.ref_price = 0.4, 100.0
    with pytest.raises(RuntimeError, match="stop not confirmed"):
        b.on_new(p)
    assert (tmp_path / "KILL").exists() and ex.orders[-1][2] == "sell" and ex.orders[-1][5] == {"reduceOnly": True}


def test_live_reconcile_flags_unmanaged_exchange_positions(tmp_path):
    ex = FakeEx()
    b = LiveBroker(live_settings(tmp_path), armed=True, exchange=ex, env=ENV)
    assert b.reconcile([]) is None
    ex.positions = [{"symbol": "DOGE/USDT:USDT", "contracts": 10}]
    assert "unmanaged" in b.reconcile([swing()])


def test_default_settings_are_paper_and_live_is_off():
    s = load_settings(None)
    assert s.live.enabled is False and s.symbols == "auto" and s.universe.top == 150


def test_ledger_trade_event_matches_analyst_format():
    p = swing()
    advance(p, candles([(100, 100.5, 99.5, 100), (100, 111.0, 99.9, 109)]), Costs(0.0006, 5.0), lambda pos, px: 1.0)
    ev = trade_event(p, Costs(0.0006, 5.0))
    for k in ("id", "strategy", "symbol", "side", "qty", "entry_ts", "entry_px", "stop_px", "exit_ts", "exit_px", "fee_entry", "fee_exit"):
        assert k in ev
    assert ev["exit_liquidity"] == "maker" and ev["fee_entry"] + ev["fee_exit"] == pytest.approx(p.fees_usd)


# ---- Bybit demo venue ----
from cryptp.tradebot.live import BybitDemoBroker  # noqa: E402

DEMO_ENV = {"BYBIT_DEMO_API_KEY": "k", "BYBIT_DEMO_API_SECRET": "s"}


class DemoEx(FakeEx):
    urls = {"api": {"private": "https://api-demo.{hostname}"}}
    markets = {"X/USDT:USDT": {}}

    def fetch_open_orders(self, sym): return []                      # Bybit keeps the stop on the position, not as a resting order

    def fetch_positions(self, syms=None):
        return [{"symbol": "X/USDT:USDT", "contracts": 0.5, "side": "long", "stopLossPrice": 98.0}] if self.orders else []


def test_bybit_demo_gates_and_mainnet_refusal(tmp_path):
    s = live_settings(tmp_path, enabled=False)                     # live.enabled/CRYPTP_LIVE are MEXC real-money gates, not needed here
    with pytest.raises(LiveDisabled, match="--venue bybit-demo"):
        BybitDemoBroker(s, armed=False, exchange=DemoEx(), env=DEMO_ENV)
    with pytest.raises(LiveDisabled, match="BYBIT_DEMO"):
        BybitDemoBroker(s, armed=True, exchange=DemoEx(), env={"BYBIT_API_KEY": "mainnet", "BYBIT_API_SECRET": "x"})
    mainnet = DemoEx()
    mainnet.urls = {"api": {"private": "https://api.{hostname}"}}
    with pytest.raises(LiveDisabled, match="not pointed at Bybit Demo"):
        BybitDemoBroker(s, armed=True, exchange=mainnet, env=DEMO_ENV)


def test_bybit_demo_uses_stoploss_param_and_sees_the_stop_on_the_position(tmp_path):
    ex = DemoEx()
    b = BybitDemoBroker(live_settings(tmp_path, enabled=False), armed=True, exchange=ex, env=DEMO_ENV)
    assert b.supports("X") and not b.supports("DOGE")
    p = swing()
    p.qty, p.ref_price = 0.4, 100.0
    b.on_new(p)
    assert ex.orders[0][5] == {"stopLoss": 98.0} and not (tmp_path / "KILL").exists()


def test_engine_skips_coins_the_venue_does_not_list(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())

    class NoCoin(eng_mod.NullBroker):
        def supports(self, coin): return False
    e, _ = make_engine(tmp_path, Feed(candles([(100, 101, 99, 100)])), broker=NoCoin())
    e.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    assert e.st.positions == []


# ---- status snapshot, worker endpoint, crossboard page ----
import sys  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

from cryptp.tradebot import status as status_mod  # noqa: E402


def test_status_snapshot_has_open_r_and_stats(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    feed = Feed(candles([(100, 100.5, 99.5, 100), (100, 101, 99.5, 101)], start=T0 - BAR))
    e, _ = make_engine(tmp_path, feed)
    e.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    e.cycle((T0 + pd.Timedelta(minutes=2)).to_pydatetime())
    d = json.loads((e.st.dir / "status.json").read_text())
    o = d["open"][0]
    assert o["coin"] == "X" and o["status"] == "open" and o["r_now"] == pytest.approx(0.5) and d["equity"] == 1000.0
    assert d["stats"]["all"]["trades"] == 0 and d["mode"] == "paper"


def test_worker_endpoint_requires_the_token_and_serves_status(tmp_path):
    f = tmp_path / "status.json"
    srv = status_mod.serve(f, 0, token="s3cret")
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert json.load(urllib.request.urlopen(url + "/healthz"))["ok"]
        with pytest.raises(urllib.error.HTTPError) as ex:
            urllib.request.urlopen(url + "/api/trades?token=wrong")
        assert ex.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as ex:
            urllib.request.urlopen(url + "/api/trades?token=s3cret")
        assert ex.value.code == 503                                   # no cycle yet
        f.write_text(json.dumps({"equity": 1}))
        assert json.load(urllib.request.urlopen(url + "/api/trades?token=s3cret")) == {"equity": 1}
    finally:
        srv.shutdown()


# ---- auto watchlist ----
def test_auto_watchlist_adds_open_positions_and_survives_ticker_failure(tmp_path):
    feed = Feed(candles([(100, 101, 99, 100)]))
    s = Settings(symbols="auto", state_dir=str(tmp_path / "st"), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "l.jsonl"))
    st = State.load(s.state_dir, 1000.0)
    calls = []

    def universe():
        calls.append(1)
        if len(calls) > 1:
            raise OSError("ticker down")
        return ["BTC", "ETH"]
    e = Engine(s, st, feed.f15, feed.f4, universe=universe)
    held = swing()
    held.coin = "DOGE"
    st.positions.append(held)
    assert e.coins() == ["BTC", "ETH", "DOGE"]                      # coins with trades are always scanned, even off the list
    e._universe_at = 0                                              # force a refresh: the ticker now fails, the last list is kept
    assert e.coins() == ["BTC", "ETH", "DOGE"] and len(calls) == 2
    cold = Engine(s, st, feed.f15, feed.f4, universe=lambda: (_ for _ in ()).throw(OSError("down")))
    assert len(cold.coins()) >= 25                                  # cold start falls back to the 25 backtested coins


def test_cycle_scans_the_whole_watchlist_and_reports_it(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: None)
    s = Settings(symbols="auto", state_dir=str(tmp_path / "st"), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "l.jsonl"))
    s.ladder.enabled = False
    seen = []
    feed = Feed(candles([(100, 101, 99, 100)]))
    e = Engine(s, State.load(s.state_dir, 1000.0), lambda c: (seen.append(c), feed.m15)[1], feed.f4, universe=lambda: [f"C{i}" for i in range(40)])
    stats = e.cycle((T0 + pd.Timedelta(minutes=1)).to_pydatetime())
    assert stats["coins"] == 40 and sorted(seen) == sorted(f"C{i}" for i in range(40))
    assert json.loads((e.st.dir / "status.json").read_text())["symbols"] == 40


# ---- live dashboard served by the worker ----
def test_dashboard_renders_and_serves(tmp_path):
    import threading
    import urllib.request
    from cryptp.tradebot.dashboard import NewsCache, build_dashboard, render
    from cryptp.tradebot.status import build_status, make_handler, write_status
    from http.server import ThreadingHTTPServer

    s = Settings(state_dir=str(tmp_path), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "none.jsonl"))
    st = State.load(tmp_path, 1000.0)
    write_status(tmp_path / "status.json", build_status(st, {}, "paper", ["BTC", "ETH"]))
    rec = {"ts": "2026-10-13T10:00:00Z", "setup": {"id": "x", "symbol": "ETH/USDT:USDT", "strategy": "trend_pullback_swing", "side": "long"},
           "context": {"blackout": False}, "decision": {"setup_id": "x", "action": "size_down", "size_multiplier": 0.5, "reasons": ["CPI <b>soon</b>"], "source": "model"}}
    (tmp_path / "orchestrator.jsonl").write_text(json.dumps(rec) + "\n")

    class FakeSvc:
        def risk(self): return {"status": "CAUTION", "reason": "CPI in 2h", "resume_at": None, "next_event": None}
        def get_context(self): return {"news": [{"headline": "BTC up"}], "degraded": False}
    d = build_dashboard(s, NewsCache(FakeSvc()))
    assert d["status"]["watchlist"] == ["BTC", "ETH"] and d["orchestrator"]["counts"] == {"size_down": 1} and d["news"]["status"] == "CAUTION"
    page = render(d)
    assert "CAUTION" in page and "Brainer" in page and "&lt;b&gt;soon" in page and "<b>soon" not in page and "ETH" in page

    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(tmp_path / "status.json", "tok", lambda: (render(d), d)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert b"Paper trading monitor" in urllib.request.urlopen(base + "/?token=tok").read()
        assert json.load(urllib.request.urlopen(base + "/api/dashboard?token=tok"))["limits"]["max_open_positions"] == 6
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/")
    finally:
        srv.shutdown()


def test_dashboard_without_data(tmp_path):
    from cryptp.tradebot.dashboard import NewsCache, build_dashboard, render

    class Boom:
        def risk(self): raise RuntimeError("down")
    s = Settings(state_dir=str(tmp_path), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "none.jsonl"))
    page = render(build_dashboard(s, NewsCache(Boom())))
    assert "No cycle has finished" in page and "UNKNOWN" in page


# ---- Strategy A instance: fixed notional and daily trade cap ----
def test_fixed_notional_sizing_ignores_risk_pct(tmp_path):
    s = Settings(state_dir=str(tmp_path), kill_file=str(tmp_path / "KILL"))
    s.risk.fixed_notional_usd, s.risk.max_open_risk_pct = 2.0, 100.0
    qty, why = RiskManager(s).approve(State.load(s.state_dir, 100.0), "X", 0.2, 50.0, 49.0)
    assert why == "ok" and qty == pytest.approx(2.0 / 50.0)


def test_daily_trade_cap_blocks_extra_entries_and_resets_next_day(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "swing_signal", lambda h4, coin, p: sig())
    feed = Feed(candles([(100, 100.5, 99.5, 100)], start=T0 - BAR))
    e, s = make_engine(tmp_path, feed)
    s.risk.max_trades_per_day = 1
    s.risk.fixed_notional_usd = 2.0
    now = (T0 + pd.Timedelta(minutes=1)).to_pydatetime()
    e.st.roll_day(now)
    e.st.day_entries = 1                                     # already at the cap today
    e.cycle(now)
    assert e.st.positions == [] and e.st.day_entries == 1
    e.st.day_entries = 0
    e.st.seen.clear()
    e.cycle(now)
    assert len(e.st.positions) == 1 and e.st.day_entries == 1
    p = e.st.positions[0]
    assert p.qty == pytest.approx(2.0 / 100.0) and p.risk_pct == pytest.approx(0.02 * 2.0 / e.st.equity * 100)
    e.st.roll_day(now + pd.Timedelta(days=1))
    assert e.st.day_entries == 0


def test_strategy_a_profile_loads():
    s = load_settings("strategy-a.yaml")
    assert s.risk.max_trades_per_day == 25 and s.risk.fixed_notional_usd == 5.0 and s.equity == 100
    assert not s.ladder.enabled and s.swing.enabled and not s.orchestrator_allowed and s.ledger_in_state


def test_scorecard_stats_and_dashboard_section(tmp_path):
    from cryptp.tradebot.dashboard import NewsCache, build_dashboard, render
    from cryptp.tradebot.scorecard import compute
    s = Settings(state_dir=str(tmp_path), kill_file=str(tmp_path / "KILL"), ledger_path=str(tmp_path / "l.jsonl"))
    s.scorecard = True
    s.swing.rr = 3.0
    assert compute(s, tmp_path, None)["trades"] == 0
    (tmp_path / "trades.csv").write_text("id,strategy,coin,side,opened_at,closed_at,entry,exit_price,exit_reason,qty,pnl_usd,fees_usd,r\n" +
                                         "".join(f"{i},swing,X,long,,,1,1,stop,1,0,0,{r}\n" for i, r in enumerate([3.0, -1.0, -1.0, -1.0, 3.0])))
    c = compute(s, tmp_path, None)
    assert c["trades"] == 5 and c["avg_r"] == pytest.approx(0.6) and c["win_pct"] == 40.0 and c["profit_factor"] == pytest.approx(2.0)
    assert c["max_dd_r"] == pytest.approx(3.0) and c["breakeven_win_pct"] == 25.0
    html = render(build_dashboard(s, type("N", (), {"get": lambda self: dict(status="CLEAR", reason="", headlines=[])})()))
    assert "Scorecard" in html
    s.scorecard = False
    assert build_dashboard(s, type("N", (), {"get": lambda self: dict(status="CLEAR", reason="", headlines=[])})())["scorecard"] is None


def test_companion_instance_has_separate_state_and_is_served_under_its_name(tmp_path, monkeypatch):
    import json as _json
    import urllib.request
    from cryptp.tradebot import cli
    from cryptp.tradebot.status import serve
    main = tmp_path / "main.yaml"
    main.write_text(f"symbols: [X]\nstate_dir: {tmp_path}/data/tradebot\nledger_path: {tmp_path}/m.jsonl\nkill_file: {tmp_path}/KILL\n")
    comp = tmp_path / "strategy-b.yaml"
    comp.write_text("symbols: [X]\nequity: 100\nledger_in_state: true\nrisk: {fixed_notional_usd: 5.0, max_trades_per_day: 25}\n")
    monkeypatch.setenv("TRADEBOT_STATE_DIR", str(tmp_path / "data" / "tradebot"))
    s = load_settings(str(main))
    a = type("A", (), {"also": [str(comp)], "venue": "paper", "orchestrator": False})()
    extra = cli.companions(a, s, cli.MarketData(fetch=lambda coin, iv, n: candles([(1, 1, 1, 1)])))
    assert [n for n, _ in extra] == ["strategy-b"]
    e = extra[0][1]
    assert e.s.state_dir == str(tmp_path / "data" / "strategy-b") and e.st.equity == 100 and e.broker.live is False
    assert e.st.dir != State.load(s.state_dir, 1000.0).dir
    (e.st.dir / "status.json").write_text(_json.dumps({"companion": True}))
    (tmp_path / "data" / "tradebot").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "tradebot" / "status.json").write_text(_json.dumps({"companion": False}))
    srv = serve(tmp_path / "data" / "tradebot" / "status.json", 0, "", None, {"strategy-b": (e.st.dir / "status.json", None)})
    try:
        port = srv.server_address[1]
        get = lambda p: _json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}{p}"))
        assert get("/api/trades") == {"companion": False} and get("/strategy-b/api/trades") == {"companion": True}
    finally:
        srv.shutdown()


def test_telegram_only_for_armed_setups_and_entry_fills():
    from cryptp.tradebot.engine import Engine
    from cryptp.tradebot.model import AB, Pos
    sent = []
    e = Engine.__new__(Engine)
    e.notify = sent.append; e.s = type("S", (), {"title": "T"})(); e.st = type("St", (), {"log": lambda self, m: None})()
    pos = Pos(id="x", strategy=AB, coin="SOL", side=1, status="pending", created="", stop=90.0, rr=2.5, risk_usd=1, last_ts="", levels=[100.0], fixed_target=120.0)
    e._announce_new(pos); pos.status, pos.entry = "open", 100.0; e._announce_new(pos); pos.status = "closed"; e._announce_new(pos)
    assert len(sent) == 2 and "WATCH" in sent[0] and "ENTRY" in sent[1]
    e.notify = lambda m: 1 / 0
    e._tell("x")                                            # a failing send is swallowed


def test_strategy_a_runs_the_original_rule_on_the_documented_coins():
    from cryptp.candd import SYMBOLS
    from cryptp.tradebot.config import Swing
    s = load_settings("strategy-a.yaml")
    assert s.swing == Swing() and s.swing.rr == 5.0
    assert s.symbols == list(SYMBOLS) and len(s.symbols) == 25


def test_strategy_ab_is_paused_but_still_manages_existing_trades(tmp_path):
    from cryptp.tradebot.dashboard import NewsCache, build_dashboard, render
    from cryptp.tradebot.model import AB, Pos
    s = load_settings("strategy-ab.yaml", env_state_dir=False)
    assert not (s.ab.enabled or s.swing.enabled or s.ladder.enabled) and s.symbols == []
    s.state_dir, s.kill_file = str(tmp_path), str(tmp_path / "KILL")
    feed = Feed(candles([(100, 100.5, 99.5, 100), (100, 100, 80, 81)], start=T0))
    e = eng_mod.Engine(s, State.load(s.state_dir, 1000.0), feed.f15, feed.f4)
    now = (T0 + pd.Timedelta(minutes=31)).to_pydatetime()
    assert e.coins() == [] and e.cycle(now)["errors"] == 0                                     # nothing to scan, no failure
    e.st.positions.append(Pos(id="ab:X:1", strategy=AB, coin="X", side=1, status="pending", created="", stop=90.0, rr=3.0, risk_usd=1.0, qty=0.2, risk_pct=0.1, ref_price=95.0,
                              levels=[95.0], weights=[1.0], filled=[False], far_edge=91.0, valid_until=(T0 + 20 * pd.Timedelta(hours=4)).isoformat(), cap_bars=1600,
                              last_ts=(T0 - BAR).isoformat(), fixed_target=110.0))
    assert e.coins() == ["X"]
    r = e.cycle(now)
    assert r["closed"] == 1 and e.st.positions == [] and e.coins() == []
    page = render(build_dashboard(s, type("N", (), {"get": lambda self: dict(status="CLEAR", reason="", headlines=[])})()))
    assert "(paused)" in page and "Strategy AB report" in page and "lost 0.14R" in page
