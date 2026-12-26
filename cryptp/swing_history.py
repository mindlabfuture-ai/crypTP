"""Strategy A (Trend Pullback Swing) over a full history (docs/STRATEGY_A_RETEST_PREREG.md). Research only: the bot does not import this.
Signals reproduce cryptp/tradebot/signals.swing_signal on every closed 4H candle (a test compares them)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .grade1 import H4, arrays, secs, simulate, variant
from .tradebot.config import Swing


def swing_signals(h4: pd.DataFrame, p: Swing) -> list[dict]:
    c, h, l = (h4[k].astype(float) for k in ("close", "high", "low"))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean()
    e20, e100, e200 = (c.ewm(span=n, adjust=False).mean() for n in (20, 100, 200))
    xu = ((e100 > e200) & (e100.shift() <= e200.shift())).astype(float).rolling(p.cross_window).max() > 0
    xd = ((e100 < e200) & (e100.shift() >= e200.shift())).astype(float).rolling(p.cross_window).max() > 0
    up = (e100 > e200) & xu & (l.rolling(p.pullback_bars).min() <= e20 + p.pullback_tol_atr * atr) & (c > e20) & (c > h.shift().rolling(p.breakout_bars).max())
    dn = (e100 < e200) & xd & (h.rolling(p.pullback_bars).max() >= e20 - p.pullback_tol_atr * atr) & (c < e20) & (c < l.shift().rolling(p.breakout_bars).min())
    qv = ((c * h4["volume"]).rolling(180).sum() / 30).to_numpy() if "volume" in h4 else np.full(len(h4), np.nan)
    lo, hi, t = l.rolling(p.stop_bars).min() - p.stop_buf_atr * atr, h.rolling(p.stop_bars).max() + p.stop_buf_atr * atr, secs(h4["ts"])
    out = []
    for i in np.flatnonzero((up | dn).to_numpy()):
        if i < 250:
            continue
        d, px = (1, c.iloc[i]) if up.iloc[i] else (-1, c.iloc[i])
        stop = float(lo.iloc[i] if d > 0 else hi.iloc[i])
        risk = (px - stop) * d
        if risk <= p.min_risk_pct / 100 * px or (d < 0 and px - p.rr * risk <= 0):
            continue
        out.append(dict(side=d, t_in=int(t[i]) + H4, ref=float(px), stop=stop, qv=float(qv[i])))
    return out


def swing_trades(h4: pd.DataFrame, m15: pd.DataFrame, p: Swing, min_qv: float = 2e6, fee: float = 0.00055, slip: float = 0.001, funding: float = 0.0001,
                 shorts_receive: bool = False) -> list[dict]:
    """Every signal as a trade, before position limits (a signal while the coin has a position is dropped by apply_limits)."""
    fr, out = {d: arrays(m15, d) for d in (1, -1)}, []
    for s in swing_signals(h4, p):
        d, m = s["side"], fr[s["side"]]
        e = int(np.searchsorted(m["t"], s["t_in"]))
        if (min_qv and not s["qv"] >= min_qv) or e >= len(m["t"]) or m["t"][e] != s["t_in"]:
            continue
        fill, stop = m["o"][e] + slip * abs(m["o"][e]), d * s["stop"]
        risk = fill - stop
        if risk <= p.min_risk_pct / 100 * abs(fill):
            continue
        g = variant(rr=p.rr, max_hold=p.cap_bars * 16, fee=fee, slip=slip, funding=-funding if shorts_receive and d < 0 else funding)
        out.append(dict(s, e=e, fill=abs(fill), dist=risk / abs(fill), **simulate(m, e, fill, stop, fill + p.rr * risk, g, d)))
    return out
