"""Strategy signals on CLOSED candles.

Trend Pullback Swing (4H): same rule as grade1-strategy/scanner/scan_4h.py and crossboard/app.py.
Sweep Reversal Ladder (candidate D): delegated to cryptp.candd.evaluate, the screener that mirrors the backtest.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..candd import evaluate as evaluate_ladder
from .config import Swing


@dataclass
class SwingSignal:
    coin: str
    side: int                  # +1 long, -1 short
    bar_close: pd.Timestamp    # close time of the signal 4H candle = open time of the entry candle
    ref_price: float           # close of the signal candle (the real entry is the next open)
    stop: float


def swing_signal(h4: pd.DataFrame, coin: str, p: Swing | None = None) -> SwingSignal | None:
    """Rule on the last closed 4H candle. `h4` columns: ts (candle OPEN, UTC), open, high, low, close; oldest first, closed only."""
    p = p or Swing()
    if len(h4) < 251:
        return None
    c, h, l = (h4[k].astype(float) for k in ("close", "high", "low"))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean()
    e20, e100, e200 = (c.ewm(span=n, adjust=False).mean() for n in (20, 100, 200))
    cross_up = ((e100 > e200) & (e100.shift() <= e200.shift())).astype(float)
    cross_dn = ((e100 < e200) & (e100.shift() >= e200.shift())).astype(float)
    up = (e100 > e200) & (cross_up.rolling(p.cross_window).max() > 0)
    dn = (e100 < e200) & (cross_dn.rolling(p.cross_window).max() > 0)
    near_low = (l.rolling(p.pullback_bars).min() <= e20 + p.pullback_tol_atr * atr) & (c > e20)
    near_high = (h.rolling(p.pullback_bars).max() >= e20 - p.pullback_tol_atr * atr) & (c < e20)
    brk_up = c > h.shift().rolling(p.breakout_bars).max()
    brk_dn = c < l.shift().rolling(p.breakout_bars).min()
    last_atr, px = float(atr.iloc[-1]), float(c.iloc[-1])
    if p.allow_long and bool((up & near_low & brk_up).iloc[-1]):
        side, stop = 1, float(l.iloc[-p.stop_bars:].min() - p.stop_buf_atr * last_atr)
    elif p.allow_short and bool((dn & near_high & brk_dn).iloc[-1]):
        side, stop = -1, float(h.iloc[-p.stop_bars:].max() + p.stop_buf_atr * last_atr)
    else:
        return None
    risk = (px - stop) * side
    if risk <= p.min_risk_pct / 100 * px:
        return None
    if side < 0 and px - p.rr * risk <= 0:             # a short whose target would be below zero is unreachable
        return None
    return SwingSignal(coin, side, pd.Timestamp(h4["ts"].iloc[-1]) + pd.Timedelta(hours=4), px, stop)


@dataclass
class LadderSetup:
    coin: str
    side: int
    key: str                   # unique per setup (coin + CHoCH time): a setup is traded at most once
    levels: list[float]        # real prices, in fill order (gap top first)
    weights: list[float]       # sum to 1
    stop: float
    far_edge: float            # a close beyond this (before the first fill) cancels the ladder
    fvg_close: pd.Timestamp    # close time of the FVG bar; the ladder is valid 16 bars after it
    state: str                 # LADDER (nothing filled yet) | OPEN (already touched)


def ladder_setup(m15: pd.DataFrame, h4: pd.DataFrame, coin: str) -> tuple[LadderSetup | None, dict]:
    """Candidate D screener row for one coin, converted to an actionable setup when a ladder is live. Returns (setup, row)."""
    row = evaluate_ladder(m15, h4, coin)
    if row["state"] not in ("LADDER", "OPEN"):
        return None, row
    side = 1 if row["bias"] == "LONG" else -1
    return LadderSetup(coin, side, f"{coin}:{row['choch_time']}", list(row["levels"]), list(row["weights"]), float(row["stop"]),
                       float(row["far_edge"]), pd.Timestamp(row["fvg_time"]), row["state"]), row
