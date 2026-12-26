import numpy as np
import pandas as pd
import pytest

from cryptp.ab import ab_orders
from cryptp.ab_filters import FILTERS, ab_history, ab_trades, sim_be
from cryptp.tradebot.config import Costs
from cryptp.tradebot.model import AB, CLOSED, PENDING, Pos
from cryptp.tradebot.sim import BAR, advance
from tests.test_grade1 import agg, bars, walk

FREE = dict(min_qv=0, fee=0.0, slip=0.0, funding=0.0)


@pytest.mark.parametrize("side", [1, -1])
def test_orders_equal_the_bot_rule_bar_by_bar(side):
    h = agg(walk(n=26000, seed=4))
    ours = {(z["t_arm"], round(abs(z["lim"]), 6), round(abs(z["stop"]), 6), round(abs(z["target"]), 6)) for z in ab_history(h, side)}
    bot = set()
    for i in range(60, len(h) + 1):
        now = h["ts"].iloc[i - 1] + pd.Timedelta("4h")
        bot |= {(int(z.arm_close.timestamp()), round(z.limit, 6), round(z.stop, 6), round(z.target, 6)) for z in ab_orders(h.iloc[max(0, i - 460): i], side=side) if z.arm_close == now}
    assert len(bot) >= 5 and ours == bot


def test_exits_match_the_bot_simulator():
    m = walk(n=100000, seed=6)
    got = [t for t in ab_trades(agg(m), m, bot_fill=True, **FREE) if t["filled"]]
    n = 0
    for t in got:
        t0 = pd.Timestamp(t["t_in"], unit="s", tz="UTC")
        far = t["limit"]                                     # placeholder: fills are already filtered, so never cancel here
        pos = Pos(id="x", strategy=AB, coin="X", side=t["side"], status=PENDING, created="", stop=t["stop"], rr=t["rr"], risk_usd=1.0, qty=1.0, risk_pct=1.0, ref_price=t["limit"],
                  levels=[t["limit"]], weights=[1.0], filled=[False], far_edge=far - t["side"] * 1e9, valid_until=(t0 + pd.Timedelta("80h")).isoformat(), cap_bars=1600,
                  last_ts=(t0 - BAR).isoformat(), fixed_target=t["target"], be_r=1.0)
        advance(pos, m[(m["ts"] >= t0) & (m["ts"] < t0 + pd.Timedelta("22D"))], Costs(fee_rate=0.0, slippage_bps=0.0))
        if pos.status == CLOSED and t["why"] != "open":
            n += 1
            assert pos.r == pytest.approx(t["r"], abs=1e-6), (t, pos.exit_reason)
    assert n >= 10


def test_breakeven_and_costs():
    m = bars([(100, 101, 99, 100), (100, 111, 100.5, 110), (110, 110, 99, 100)])
    r = sim_be(m, 0, 100, 90, 140, 0.0, 0.0, 0.0)
    assert r["why"] == "breakeven" and r["r"] == pytest.approx(0.0)
    assert sim_be(m, 0, 100, 90, 140, 0.0, 0.0, 0.0, be_r=0)["why"] == "open"
    assert sim_be(m, 0, 100, 90, 140, 0.001, 0.0, 0.0)["r"] == pytest.approx(-0.02)


@pytest.mark.parametrize("filters", [(), FILTERS[:4], ("idm",), ("ema",)])
def test_mirror_and_prefix(filters):
    m = walk(seed=8)
    r = m.assign(open=10000 - m["open"], high=10000 - m["low"], low=10000 - m["high"], close=10000 - m["close"])
    a, b = ab_trades(agg(m), m, filters, **FREE), ab_trades(agg(r), r, filters, **FREE)
    key = lambda t, s: (t["t_in"], t["side"] * s, t["why"], round(t["r"], 6))
    assert a and sorted(key(t, 1) for t in a) == sorted(key(t, -1) for t in b)
    cut = m["ts"].iloc[150000].floor("4h")
    s, end = m[m["ts"] < cut], cut.timestamp()
    pick = lambda ts: sorted((t["t_in"], t["side"], t["r"], t["why"]) for t in ts if t["t_out"] < end)
    assert pick(ab_trades(agg(s), s, filters, **FREE)) == pick(a)
