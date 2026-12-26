import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from cryptp import ab
from cryptp.tradebot import engine as eng_mod
from cryptp.tradebot.config import Costs, Settings
from cryptp.tradebot.engine import Engine
from cryptp.tradebot.model import AB, CLOSED, OPEN, PENDING, Pos
from cryptp.tradebot.sim import BAR, advance
from cryptp.tradebot.state import State

NOCOST = Costs(fee_rate=0.0, slippage_bps=0.0)
T4 = pd.Timedelta(hours=4)


def h4_series(extra=()):
    """60 flat bars, a rise to a swing high of 110, a fall to a swing low of 90 with a bullish FVG after it, then a recovery that closes above 110."""
    c = [100.0] * 60 + list(np.linspace(100, 109, 6)) + [108, 107, 105, 102, 99, 95, 92, 90] + [95, 100, 104, 107, 109, 112, 114, 116, 118] + list(extra)
    o = [x + 0.1 for x in c]
    h = [x + 0.4 for x in c]
    l = [x - 0.4 for x in c]
    h[65] = 110.0
    ts = pd.date_range("2026-08-01", periods=len(c), freq="4h", tz="UTC")
    return pd.DataFrame(dict(ts=ts, open=o, high=h, low=l, close=c))


def test_zone_waits_for_the_break_then_arms_with_a_limit_at_the_midpoint():
    d = h4_series()
    i_low = 73                                              # the swing-low candle
    before = ab.ab_zones(d.iloc[:i_low + 6])                # recovery has not yet closed above 110
    assert before and all(z.state == "waiting" for z in before)
    assert before[0].break_level == 110.0
    full = ab.ab_zones(d)
    z = next(x for x in full if x.state == "armed")
    assert abs(z.limit - (z.zone_hi + z.zone_lo) / 2) < 1e-9 and z.stop < z.zone_lo and z.target == 110.0 and z.rr > 2.5
    assert z.arm_close == d["ts"].iloc[len(d) - 4] + T4 or z.arm_close > d["ts"].iloc[i_low + 5]
    assert z.expires == z.arm_close + 20 * T4


def test_no_lookahead_zone_set_on_truncated_data_is_a_prefix():
    d = h4_series()
    a = {z.key: z.state for z in ab.ab_zones(d.iloc[:-3])}
    b = {z.key: z.state for z in ab.ab_zones(d)}
    for k, st in a.items():                                  # a zone seen earlier is never invented later, it only advances or ends
        assert k in b or st in ("waiting", "armed")


def test_zone_dies_when_a_close_goes_below_it():
    d = h4_series(extra=[80.0])
    assert not [z for z in ab.ab_zones(d) if z.zone_lo > 80]


def test_vendored_copy_in_crossboard_is_identical():
    root = Path(__file__).resolve().parent.parent
    assert (root / "cryptp" / "ab.py").read_text() == (root / "crossboard" / "abcore.py").read_text()


def _pos(target=110.0, stop=89.0, limit=90.0):
    t0 = pd.Timestamp("2026-08-01", tz="UTC")
    return Pos(id="ab:X:1", strategy=AB, coin="X", side=1, status=PENDING, created="", stop=stop, rr=(target - limit) / (limit - stop), risk_usd=2.0, qty=2.0, risk_pct=0.25,
               ref_price=limit, levels=[limit], weights=[1.0], filled=[False], far_edge=88.0, valid_until=(t0 + 20 * T4).isoformat(), cap_bars=1600,
               last_ts=(t0 - BAR).isoformat(), fixed_target=target), t0


def _m15(rows, t0):
    ts = pd.date_range(t0, periods=len(rows), freq="15min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"]).assign(ts=ts)[["ts", "open", "high", "low", "close"]]


def test_sim_ab_fills_at_the_limit_and_exits_at_the_fixed_swing_high_target():
    pos, t0 = _pos()
    advance(pos, _m15([(95, 96, 94, 95), (95, 95, 89.5, 91), (91, 111, 90.5, 110)], t0), NOCOST)
    assert pos.status == CLOSED and pos.exit_reason == "target" and pos.entry == 90.0 and pos.target == 110.0
    assert abs(pos.r - 20.0) < 1e-9


def test_sim_ab_stop_first_expiry_and_cancel():
    pos, t0 = _pos()
    advance(pos, _m15([(91, 91.5, 88.0, 89.0)], t0), NOCOST)               # touches the limit and the stop on one candle: stop first, -1R
    assert pos.status == CLOSED and pos.exit_reason == "stop" and abs(pos.r + 1.0) < 1e-9
    pos, t0 = _pos()
    advance(pos, _m15([(95, 96, 94, 95)] * 3, t0), NOCOST)
    assert pos.status == PENDING
    pos.valid_until = (t0 + BAR).isoformat()                                # window over, never touched
    advance(pos, _m15([(95, 96, 94, 95)] * 4, t0), NOCOST)
    assert pos.status == "cancelled"


class Feed:
    def __init__(self, h4, m15):
        self.h4, self.m15 = h4, m15

    def f15(self, coin):
        return self.m15

    def f4(self, coin):
        return self.h4


def make_engine(tmp_path, h4, m15, funding):
    s = Settings(state_dir=str(tmp_path), symbols=["X"], equity=1000.0)
    s.ledger_in_state = True
    s.swing.enabled = s.ladder.enabled = False
    s.ab.enabled = True
    feed = Feed(h4, m15)
    return Engine(s, State.load(str(tmp_path), 1000.0), feed.f15, feed.f4, funding=lambda c: funding)


def armed_now(h4):
    z = next(x for x in ab.ab_zones(h4) if x.state == "armed")
    return z, z.arm_close.to_pydatetime() + pd.Timedelta(minutes=2)


def quiet_m15(h4, z):
    """15m candles from the arming close for 2 hours, price staying well above the limit."""
    return _m15([(z.limit + 20, z.limit + 21, z.limit + 19, z.limit + 20)] * 8, z.arm_close)


def test_engine_places_one_ab_order_and_doubles_the_risk_when_funding_is_negative(tmp_path):
    d = h4_series()
    z, now = armed_now(d)
    for k, (fund, mult) in enumerate([(-0.0002, 2.0), (0.0001, 1.0), (None, 1.0)]):
        sub = tmp_path / str(k)
        e = make_engine(sub, d, quiet_m15(d, z), fund)
        e.cycle(now)
        pos = [p for p in e.st.positions if p.strategy == AB]
        assert len(pos) == 1 and pos[0].status == PENDING and pos[0].size_mult == mult
        assert abs(pos[0].risk_pct - 0.25 * mult) < 1e-9 and pos[0].fixed_target == z.target
        e.cycle(now)                                                          # the same zone is never entered twice
        assert len([p for p in e.st.positions if p.strategy == AB]) == 1


def test_engine_skips_a_stale_ab_zone(tmp_path):
    d = h4_series()
    z, now = armed_now(d)
    e = make_engine(tmp_path, d, quiet_m15(d, z), -0.0002)
    e.cycle(now + pd.Timedelta(hours=2))
    assert not e.st.positions


def test_ab_trade_closes_into_the_report_and_dashboard(tmp_path):
    from cryptp.tradebot.dashboard import NewsCache, build_dashboard, render
    d = h4_series()
    z, now = armed_now(d)
    path = [(z.limit + 20, z.limit + 21, z.limit + 19, z.limit + 20)] * 2 + [(z.limit + 1, z.limit + 1, z.limit - 0.1, z.limit + 1), (z.limit + 1, z.target + 1, z.limit, z.target)]
    e = make_engine(tmp_path, d, _m15(path[:2], z.arm_close), -0.0001)
    e.cycle(now)                                            # order placed while price is far above the limit
    assert e.st.positions and e.st.positions[0].status == PENDING
    e.fetch15 = lambda coin: _m15(path, z.arm_close)         # next cycle: the limit fills, then the swing-high target is hit
    e.cycle(now + pd.Timedelta(minutes=15))
    assert not e.st.positions and e.st.cum_r > 1
    f = tmp_path / "ab_trades.csv"
    assert f.exists() and "target" in f.read_text()
    status = json.loads((tmp_path / "status.json").read_text())
    ab_rep = status["ab"]
    assert ab_rep["funding_negative"]["trades"] == 1 and ab_rep["all"]["sized_r"] > ab_rep["all"]["total_r"] > 0
    assert status["stats"]["ab"]["trades"] == 1
    html = render(build_dashboard(e.s, NewsCache()))
    assert "Strategy AB report" in html and "Strategy AB" in html


def test_crossboard_ab_rows():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "crossboard"))
    import ab as tab
    d = h4_series()
    rows = tab.analyze("TEST_USDT", d, 5e6)
    orders = [r for r in rows if r["state"] == "ORDER"]
    assert orders and orders[0]["target"] == 110.0 and orders[0]["limit"] > orders[0]["stop"] and orders[0]["rr"] > 2.5


def mirrored(d):
    """The same series with every price inverted around 200, so the long setup becomes a short setup with identical geometry."""
    m = d.copy()
    m["open"], m["high"], m["low"], m["close"] = 200 - d["open"], 200 - d["low"], 200 - d["high"], 200 - d["close"]
    return m


def test_short_zones_are_the_exact_mirror_of_the_long_ones():
    d = h4_series()
    long = next(z for z in ab.ab_zones(d) if z.state == "armed")
    m = mirrored(d)
    short = next(z for z in ab.ab_zones(m, side=-1) if z.state == "armed")
    assert short.side == -1 and long.side == 1
    assert abs(short.limit - (200 - long.limit)) < 1e-9 and abs(short.stop - (200 - long.stop)) < 1e-9 and abs(short.target - (200 - long.target)) < 1e-9
    assert short.zone_lo < short.zone_hi and abs(short.zone_lo - (200 - long.zone_hi)) < 1e-9 and short.stop > short.zone_hi and short.target < short.limit
    assert abs(short.rr - long.rr) < 1e-9
    assert not [z for z in ab.ab_zones(m, side=1) if z.state == "armed"]            # the mirrored series has no long order


def test_sim_short_ab_fills_on_a_high_and_hits_the_fixed_low_target():
    t0 = pd.Timestamp("2026-08-01", tz="UTC")
    pos = Pos(id="ab:X:S1", strategy=AB, coin="X", side=-1, status=PENDING, created="", stop=111.0, rr=20.0, risk_usd=2.0, qty=2.0, risk_pct=0.25, ref_price=110.0, levels=[110.0],
              weights=[1.0], filled=[False], far_edge=112.0, valid_until=(t0 + 20 * T4).isoformat(), cap_bars=1600, last_ts=(t0 - BAR).isoformat(), fixed_target=90.0)
    advance(pos, _m15([(105, 106, 104, 105), (105, 110.5, 104, 109), (109, 109.5, 89, 90)], t0), NOCOST)
    assert pos.status == CLOSED and pos.exit_reason == "target" and pos.entry == 110.0 and abs(pos.r - 20.0) < 1e-9


def test_engine_places_a_short_without_the_funding_boost_and_the_report_splits_sides(tmp_path):
    d = mirrored(h4_series())
    z = next(x for x in ab.ab_zones(d, side=-1) if x.state == "armed")
    now = z.arm_close.to_pydatetime() + pd.Timedelta(minutes=2)
    e = make_engine(tmp_path, d, _m15([(z.limit - 20, z.limit - 19, z.limit - 21, z.limit - 20)] * 2, z.arm_close), -0.0005)     # negative funding must not size a short up
    e.cycle(now)
    pos = [p for p in e.st.positions if p.strategy == AB]
    assert len(pos) == 1 and pos[0].side == -1 and pos[0].size_mult == 1.0 and abs(pos[0].risk_pct - 0.25) < 1e-9
    assert pos[0].stop > pos[0].ref_price > pos[0].fixed_target and pos[0].far_edge == z.zone_hi
    e.cycle(now)
    assert len([p for p in e.st.positions if p.strategy == AB]) == 1
    path = [(z.limit - 20, z.limit - 19, z.limit - 21, z.limit - 20)] * 2 + [(z.limit - 1, z.limit + 0.1, z.limit - 1, z.limit - 1), (z.limit - 1, z.limit, z.target - 1, z.target)]
    e.fetch15 = lambda coin: _m15(path, z.arm_close)
    e.cycle(now + pd.Timedelta(minutes=15))
    rep = json.loads((tmp_path / "status.json").read_text())["ab"]
    assert rep["short"]["trades"] == 1 and rep["long"]["trades"] == 0 and rep["short"]["avg_r"] > 1
    assert rep["funding_negative"]["trades"] == 0                                    # the funding split is long only


def test_crossboard_rows_include_the_short_side():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "crossboard"))
    import ab as tab
    rows = tab.analyze("TEST_USDT", mirrored(h4_series()), 5e6)
    orders = [r for r in rows if r["state"] == "ORDER"]
    assert orders and orders[0]["side"] == "short" and orders[0]["stop"] > orders[0]["limit"] > orders[0]["target"] and orders[0]["risk_pct"] > 0


def test_breakeven_moves_after_the_fill_candle_and_r_stays_vs_the_original_stop():
    pos, t0 = _pos()
    pos.be_r = 1.0
    advance(pos, _m15([(95, 96, 89.5, 95)], t0), NOCOST)                   # fills at 90; this candle also ran +6R but breakeven waits for the next candle
    assert pos.status == OPEN and pos.stop == 89.0 and pos.stop0 is None
    advance(pos, _m15([(95, 96, 94, 95)], t0 + BAR), NOCOST)               # +1R seen: stop to the entry
    assert pos.stop == 90.0 and pos.stop0 == 89.0
    advance(pos, _m15([(95, 95, 89.8, 90)], t0 + 2 * BAR), NOCOST)         # comes back: out at breakeven, 0R vs the original 1R risk
    assert pos.status == CLOSED and pos.exit_reason == "stop" and abs(pos.r) < 1e-9


def test_breakeven_off_keeps_the_original_stop_and_the_short_mirror_works():
    pos, t0 = _pos()
    advance(pos, _m15([(95, 96, 89.5, 95), (95, 96, 94, 95)], t0), NOCOST)
    assert pos.stop == 89.0 and pos.stop0 is None                         # be_r default 0 = off
    t0 = pd.Timestamp("2026-08-01", tz="UTC")
    pos = Pos(id="ab:X:S1", strategy=AB, coin="X", side=-1, status=PENDING, created="", stop=111.0, rr=20.0, risk_usd=2.0, qty=2.0, risk_pct=0.25, ref_price=110.0, levels=[110.0],
              weights=[1.0], filled=[False], far_edge=112.0, valid_until=(t0 + 20 * T4).isoformat(), cap_bars=1600, last_ts=(t0 - BAR).isoformat(), fixed_target=90.0, be_r=1.0)
    advance(pos, _m15([(105, 106, 104, 105), (105, 110.5, 104, 109), (109, 109.5, 108.5, 109)], t0), NOCOST)
    assert pos.status == OPEN and pos.stop == 110.0 and pos.stop0 == 111.0
    advance(pos, _m15([(109, 110.2, 109, 110)], t0 + 3 * BAR), NOCOST)
    assert pos.status == CLOSED and pos.exit_reason == "stop" and abs(pos.r) < 1e-9


def test_streak_risk_reverse_rule_and_it_persists(tmp_path):
    eng = make_engine(tmp_path, h4_series(), None, -0.01)
    eng.s.risk.ab_risk_pct = 2.0
    eng.s.ab.risk_after_losses_pct, eng.s.ab.risk_after_wins_pct = 1.0, 3.0
    assert eng._ab_base_risk()[0] == 2.0                                   # no history
    eng.st.ab_results = [True, False]
    assert eng._ab_base_risk()[0] == 2.0                                   # mixed last two
    eng.st.ab_results = [True, False, False]
    base, note = eng._ab_base_risk()
    assert base == 1.0 and "2 losses" in note                              # reverse: back off after losses
    eng.st.ab_results = [False, True, True]
    assert eng._ab_base_risk()[0] == 3.0                                   # press after wins
    eng.s.ab.risk_after_wins_pct = 0.0
    assert eng._ab_base_risk()[0] == 2.0                                   # 0 = off
    eng.st.save()
    assert State.load(str(tmp_path), 1000.0).ab_results == [False, True, True]


def test_record_close_keeps_only_ab_results(tmp_path):
    st = State.load(str(tmp_path), 1000.0)
    pos, t0 = _pos()
    for strat, r in (("ab", 1.5), ("ab", -0.1), ("swing", 2.0)):
        pos.strategy, pos.r, pos.pnl_usd, pos.opened_at, pos.closed_at, pos.entry, pos.exit_price = strat, r, 1.0, "", "", 1.0, 1.0
        st.record_close(pos)
    assert st.ab_results == [True, False]


def test_engine_sizes_the_next_order_from_the_streak(tmp_path):
    d = h4_series()
    z, now = armed_now(d)
    for k, (results, want) in enumerate([([False, False], 1.0), ([True, True], 3.0), ([True, False], 2.0)]):
        e = make_engine(tmp_path / str(k), d, quiet_m15(d, z), 0.0001)           # funding positive: x1
        e.s.risk.ab_risk_pct, e.s.ab.risk_after_losses_pct, e.s.ab.risk_after_wins_pct = 2.0, 1.0, 3.0
        e.s.risk.max_open_risk_pct = 30.0
        e.st.ab_results = results
        e.cycle(now)
        pos = [p for p in e.st.positions if p.strategy == AB]
        assert len(pos) == 1 and abs(pos[0].risk_pct - want) < 0.05, (results, pos and pos[0].risk_pct)


def test_sim_ab_limit_fills_even_when_that_candle_closes_beyond_the_zone():
    """A resting limit fills when price reaches it; the candle's later close cannot undo the fill (it used to cancel the order and hide the loss)."""
    pos, t0 = _pos()                                                       # limit 90, zone edge 88, stop 87.5
    pos.stop = 87.5
    advance(pos, _m15([(91, 91.5, 87.8, 87.9)], t0), NOCOST)               # through the limit, closes beyond the zone, stop not reached
    assert pos.status == OPEN and pos.entry == 90.0
    advance(pos, _m15([(91, 91.5, 87.8, 87.9), (87.9, 88, 87, 87.2)], t0), NOCOST)
    assert pos.status == CLOSED and pos.exit_reason == "stop" and abs(pos.r + 1.0) < 1e-9
    pos, t0 = _pos()                                                       # crash through limit and stop on one candle: a full loss, not a cancelled order
    advance(pos, _m15([(91, 91.5, 85, 86)], t0), NOCOST)
    assert pos.status == CLOSED and abs(pos.r + 1.0) < 1e-9
