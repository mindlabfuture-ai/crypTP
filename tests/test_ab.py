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
