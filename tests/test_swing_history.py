import pandas as pd
import pytest

from cryptp.swing_history import swing_signals, swing_trades
from cryptp.tradebot.config import Costs, Swing
from cryptp.tradebot.model import CLOSED, PENDING, SWING, Pos
from cryptp.tradebot.sim import BAR, advance
from cryptp.tradebot.signals import swing_signal
from tests.test_grade1 import agg, walk

FAST = Swing(rr=3.0, cross_window=240, pullback_bars=12, pullback_tol_atr=0.5, breakout_bars=2, min_risk_pct=0.15)


@pytest.mark.parametrize("p", [Swing(min_risk_pct=0.0), FAST])
def test_signals_equal_the_bot_rule_bar_by_bar(p):
    h = agg(walk(n=24000, seed=4))
    ours = [(s["t_in"], s["side"], round(s["stop"], 6)) for s in swing_signals(h, p)]
    bot = []
    for i in range(251, len(h) + 1):
        s = swing_signal(h.iloc[:i], "X", p)
        if s:
            bot.append((int(s.bar_close.timestamp()), s.side, round(s.stop, 6)))
    assert len(bot) >= 5 and ours == bot


@pytest.mark.parametrize("p", [Swing(), FAST])
def test_trades_equal_the_bot_simulator(p):
    m = walk(n=60000, seed=6)
    n = 0
    for t in swing_trades(agg(m), m, p, min_qv=0, fee=0.0003, slip=0.0005, funding=0.0):
        t0 = pd.Timestamp(t["t_in"], unit="s", tz="UTC")
        pos = Pos(id="x", strategy=SWING, coin="X", side=t["side"], status=PENDING, created="", stop=t["stop"], rr=p.rr, risk_usd=1.0, qty=1.0, risk_pct=1.0, ref_price=t["ref"],
                  entry_after=t0.isoformat(), cap_close=(t0 + pd.Timedelta(hours=4 * p.cap_bars)).isoformat(), min_risk_pct=p.min_risk_pct, last_ts=(t0 - BAR).isoformat())
        advance(pos, m[(m["ts"] >= t0) & (m["ts"] <= t0 + pd.Timedelta("25D"))], Costs(fee_rate=0.0003, slippage_bps=5.0))
        if pos.status == CLOSED:
            n += 1
            assert pos.r == pytest.approx(t["r"], abs=0.005) and pd.Timestamp(pos.closed_at).timestamp() == t["t_out"]      # exit slippage base differs slightly (entry vs exit price)
    assert n >= 5
