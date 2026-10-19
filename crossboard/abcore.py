"""Strategy AB: 4H FVG demand zone (long) / supply zone (short) + "need to break" structure break, limit entry at the zone midpoint.

Derived from the RoadToMillions Zigzag+SnD screenshots; backtest in the project files (rtm-zigzag-snd/results.md). On CLOSED 4H candles:
  zone    the candle of a confirmed swing low (5 bars each side) with a bullish FVG (candle k high < candle k+2 low) within 3 bars of it; dies when a close is below its low
  armed   a close above the last confirmed swing high that came before the zone's low ("need to break"); a zone not armed within 150 bars dies
  order   limit buy at the zone midpoint, valid `valid` bars after arming (the bar after arming is the first that can fill); stop = zone low - buf_atr * ATR(14) of the arming bar;
          target = nearest earlier swing high at least min_rr away (no such high: no order)
Shorts are the exact mirror (the same rules on the price-inverted series: supply zone at a swing high with a bearish FVG, armed by a close below the prior swing low, limit sell at the midpoint,
  stop above the zone, target the nearest earlier swing low). Sizing by funding is the caller's job (Engine; the funding boost is long only: it did not help shorts in the backtest). Pure functions on a DataFrame with columns ts (candle OPEN, UTC), open, high, low, close; closed candles only.
crossboard/abcore.py is a vendored copy of this file (a test fails if they differ): copy it over after any change.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

BAR4H = pd.Timedelta(hours=4)


@dataclass
class AbParams:
    nmaj: int = 5            # swing pivot bars each side (confirmed nmaj bars late, so no lookahead)
    valid: int = 20          # 4H bars a limit order stays valid after arming
    min_rr: float = 2.5      # nearest swing high must be at least this many R away
    buf_atr: float = 0.1     # stop buffer below the zone low, in ATR
    dead_after: int = 150    # an unarmed zone dies after this many bars
    history: int = 450       # 4H bars replayed (a zone cannot live longer than dead_after + valid)


@dataclass
class AbZone:
    key: str                 # zone candle open time (unix s): one setup per zone and side
    side: int                # +1 long (demand zone), -1 short (supply zone)
    state: str               # "armed" (limit order live) | "waiting" (zone valid, structure not yet broken)
    zone_lo: float          # lower edge of the zone in real prices
    zone_hi: float
    limit: float             # zone midpoint
    stop: float
    target: float | None     # None when no earlier swing extreme is >= min_rr away
    rr: float | None
    break_level: float       # a 4H close above (long) / below (short) this arms the zone
    zone_ts: pd.Timestamp    # open time of the zone candle
    arm_close: pd.Timestamp | None   # close time of the arming candle (armed only)
    expires: pd.Timestamp | None     # last 4H close at which the order is still valid (armed only)
    bars_left: int | None


def _pivots(h: np.ndarray, l: np.ndarray, n: int):
    N = len(h)
    ph = np.zeros(N, bool)
    pl = np.zeros(N, bool)
    for i in range(n, N - n):
        if h[i] == h[i - n:i + n + 1].max() and h[i] > h[i - n:i].max():
            ph[i] = True
        if l[i] == l[i - n:i + n + 1].min() and l[i] < l[i - n:i].min():
            pl[i] = True
    return ph, pl


def ab_zones(h4: pd.DataFrame, p: AbParams | None = None, side: int = 1) -> list[AbZone]:
    """Live zones on the last closed 4H candle: orders (state armed, not yet touched) and zones waiting for the structure break. side=-1 mirrors every rule for shorts."""
    if side >= 0:
        return _zones(h4, p or AbParams(), 1)
    inv = h4.copy()
    inv["open"], inv["high"], inv["low"], inv["close"] = -h4["open"], -h4["low"], -h4["high"], -h4["close"]
    out = []
    for z in _zones(inv, p or AbParams(), -1):
        z.zone_lo, z.zone_hi = -z.zone_hi, -z.zone_lo
        z.limit, z.stop, z.break_level = -z.limit, -z.stop, -z.break_level
        z.target = None if z.target is None else -z.target
        out.append(z)
    return out


def _zones(h4: pd.DataFrame, p: AbParams, side: int) -> list[AbZone]:
    d = h4.tail(p.history).reset_index(drop=True)
    N = len(d)
    if N < 60:
        return []
    h, l, c = (d[k].astype(float).values for k in ("high", "low", "close"))
    pc = np.r_[c[0], c[:-1]]
    atr = pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).rolling(14, min_periods=1).mean().values
    ph, pl = _pivots(h, l, p.nmaj)
    last_highs: list[tuple[int, float]] = []
    zones: list[dict] = []
    for i in range(N):
        q = i - p.nmaj                                    # the pivot candle confirmed on bar i
        if q >= p.nmaj:
            prior = [x for x in last_highs if x[0] < q]
            if pl[q] and prior and any(l[k + 2] > h[k] for k in range(max(q - 1, 1), min(q + 3, N - 2)) if k + 2 <= i):
                zones.append(dict(lo=l[q], hi=h[q], brk=prior[-1][1], q=q, t=i, state="new", arm=None))
            if ph[q]:
                last_highs.append((q, h[q]))
        for z in zones:
            if z["state"] in ("dead", "filled"):
                continue
            if c[i] < z["lo"]:
                z["state"] = "dead"
                continue
            if z["state"] == "new" and i > z["t"]:
                if c[i] > z["brk"]:
                    z["state"], z["arm"] = "armed", i
                elif i - z["t"] > p.dead_after:
                    z["state"] = "dead"
            elif z["state"] == "armed":
                if i - z["arm"] > p.valid:
                    z["state"] = "dead"
                elif i > z["arm"] and l[i] <= (z["hi"] + z["lo"]) / 2:
                    z["state"] = "filled"                 # price already touched the limit on a closed 4H bar
    out: list[AbZone] = []
    for z in zones:
        if z["state"] not in ("new", "armed"):
            continue
        ref = z["arm"] if z["arm"] is not None else N - 1
        lim = (z["hi"] + z["lo"]) / 2
        stop = z["lo"] - p.buf_atr * atr[ref]
        risk = lim - stop
        if risk <= 0:
            continue
        cands = [x[1] for x in last_highs if x[1] > lim + p.min_rr * risk]
        tp = min(cands) if cands else None
        armed = z["state"] == "armed"
        ts = pd.Timestamp(d["ts"].iloc[z["q"]])
        arm_close = pd.Timestamp(d["ts"].iloc[z["arm"]]) + BAR4H if armed else None
        out.append(AbZone(key=str(int(ts.timestamp())), side=side, state="armed" if armed else "waiting", zone_lo=float(z["lo"]), zone_hi=float(z["hi"]), limit=float(lim),
                          stop=float(stop), target=None if tp is None else float(tp), rr=None if tp is None else float((tp - lim) / risk), break_level=float(z["brk"]),
                          zone_ts=ts, arm_close=arm_close, expires=arm_close + p.valid * BAR4H if armed else None,
                          bars_left=(p.valid - (N - 1 - z["arm"])) if armed else None))
    return out


def ab_orders(h4: pd.DataFrame, p: AbParams | None = None, side: int = 1) -> list[AbZone]:
    """Armed zones that can actually be traded: a limit order is live and a target at least min_rr away exists."""
    return [z for z in ab_zones(h4, p, side) if z.state == "armed" and z.target is not None]
