"""Grade 1 strategy (docs/GRADE1_PREREG.md, frozen): 4H BOS -> lowest FVG of the leg -> inducement taken -> first return in discount ->
15m CHoCH body close -> stop beyond the leg origin, 1:2 target. The short side runs the same code on negated prices, so it is an exact mirror.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .indicators import atr, ema

H4, M15, H8 = 4 * 3600, 900, 8 * 3600


@dataclass(frozen=True)
class G1Params:
    swing: int = 5
    small_swing: int = 2
    ltf_swing: int = 3
    min_gap_atr: float = 0.1
    stop_atr: float = 0.1
    near_atr: float = 0.5
    front_atr: float = 0.25
    touch_bars: int = 120               # 4H bars the zone stays valid after the BOS
    confirm_bars: int = 96              # 15m bars after the touch bar
    max_hold: int = 2880                # 15m bars
    min_stop: float = 0.005
    max_stop: float = 0.10
    rr: float = 2.0
    fee: float = 0.00055
    slip: float = 0.0002
    funding: float = 0.0001
    use_idm: bool = True
    use_discount: bool = True
    gap: str = "lowest"                 # lowest | highest
    entry: str = "confirm"              # confirm | touch
    target: str = "rr"                  # rr | liquidity
    need_ema: bool = False              # docs/GRADE1_EMA_PREREG.md: 4H EMA200 at the gap is required
    strong_body: float = 0.0            # docs/GRADE1_V2_PREREG.md: body of the gap's middle candle >= this x its ATR
    order_block: bool = False           # ... and the candle before it closed against the trade direction
    kiss: str = ""                      # docs/GRADE1_KISS_PREREG.md: "" | wick | stack | full (4H wick to the EMA50 that closes back, at the gap)
    kiss_only: bool = False             # the kiss replaces the 15m CHoCH instead of adding to it
    kiss_levels: bool = False           # stop beyond the kiss wick, target the last high
    kiss_exit: bool = False             # also close the trade on a 4H close beyond the EMA50
    min_quote_vol: float = 0.0          # average daily quote volume over the last 180 closed 4H candles (needs a volume column)


def secs(ts) -> np.ndarray:
    return pd.DatetimeIndex(ts).as_unit("s").asi8


def arrays(df: pd.DataFrame, d: int) -> dict:
    """Candles as arrays; d=-1 negates prices (high and low swap) so that a short becomes a long."""
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    return dict(t=secs(df["ts"]), o=d * o, h=h if d > 0 else -l, l=l if d > 0 else -h, c=d * c)


def swings(x: np.ndarray, k: int) -> np.ndarray:
    """Bars that are swing highs of x: strictly above the k bars to the left, >= the k bars to the right. Known only at the close of bar i+k."""
    s = pd.Series(x)
    left = s.shift(1).rolling(k).max()
    right = s[::-1].shift(1).rolling(k).max()[::-1]
    return np.flatnonzero((s > left) & (s >= right))


def find_bos(a: dict, k: int) -> list[tuple[int, int]]:
    """(BOS bar, broken swing bar): first close beyond the latest confirmed swing high."""
    conf = {int(i) + k: int(i) for i in swings(a["h"], k)}
    out, cur = [], None
    for j in range(len(a["c"])):
        if cur is not None and a["c"][j] > a["h"][cur]:
            out.append((j, cur))
            cur = None
        if j in conf:
            cur = conf[j]
    return out


def last_swing_level(x: np.ndarray, k: int) -> np.ndarray:
    """Latest swing high confirmed at or before the close of each bar."""
    s = np.full(len(x), np.nan)
    i = swings(x, k)
    s[i + k] = x[i]
    return pd.Series(s).ffill().to_numpy()


def simulate(m: dict, e: int, fill: float, stop: float, target: float, p: G1Params, d: int, intrabar: bool = False) -> dict:
    """Walk 15m bars from entry bar e. Stop first when a bar holds both. Prices are in the (possibly negated) frame of side d."""
    end = min(e + p.max_hold, len(m["c"]))
    lo, hi = m["l"][e:end], m["h"][e:end]
    s_hit, t_hit = lo <= stop, hi >= target
    if intrabar:
        t_hit = t_hit.copy()
        t_hit[0] = False                                    # filled inside the bar: the high may have come before the fill
    s = int(np.argmax(s_hit)) if s_hit.any() else len(lo)
    t = int(np.argmax(t_hit)) if t_hit.any() else len(lo)
    slip = p.slip * abs(fill)
    if s < len(lo) and s <= t:
        x, why = e + s, "stop"
        px = (min(m["o"][x], stop) if not (intrabar and s == 0) else stop) - slip
    elif t < len(lo):
        x, why = e + t, "target"
        px = max(m["o"][x], target)
    else:
        x, why = end - 1, "time" if end == e + p.max_hold else "open"
        px = m["c"][x] - slip
    n_fund = m["t"][x] // H8 - m["t"][e] // H8
    risk = fill - stop
    gross = (px - fill) / risk
    cost = (p.fee * (abs(fill) + abs(px)) + p.funding * abs(fill) * n_fund) / risk
    return dict(x=x, t_out=int(m["t"][x]) + M15, why=why, gross=gross, r=gross - cost)


def kiss_state(a: dict, e: np.ndarray, A: np.ndarray) -> np.ndarray:
    """Per 4H bar: how many separate EMA kisses came before the current approach. A kiss is a bar that reaches the EMA and closes back on the trend side, after price
    had been >= 1 ATR away since the last contact. Two closes in a row beyond the EMA (the "break-up") reset the count. Uses closed bars up to each bar only."""
    n = armed_n = below = 0
    away, out = False, np.zeros(len(e), int)
    for i in range(len(e)):
        if not np.isfinite(e[i]):
            continue
        out[i] = armed_n
        below = below + 1 if a["c"][i] < e[i] else 0
        if below >= 2:
            n, armed_n, away = 0, 0, False
        elif a["l"][i] <= e[i]:
            n += bool(away and a["c"][i] > e[i])
            away = False
        elif not away and a["h"][i] - e[i] >= A[i]:
            away, armed_n = True, n
    return out


def side_setups(h4: pd.DataFrame, m15: pd.DataFrame, d: int, p: G1Params) -> tuple[list[dict], dict]:
    """All trades of one side, before position limits, plus the funnel."""
    a, m = arrays(h4, d), arrays(m15, d)
    A = atr(h4).to_numpy()
    e200 = ema(h4["close"], 200).to_numpy() * d
    e200[:200] = np.nan
    qv = (h4["close"] * h4["volume"]).rolling(180).sum().to_numpy() / 30 if "volume" in h4 else np.full(len(h4), np.nan)
    if p.kiss:
        e20, e50, e100 = (ema(h4["close"], n).to_numpy() * d for n in (20, 50, 100))
        prior = kiss_state(a, np.where(np.isfinite(e200), e50, np.nan), A)
        good = (a["l"] <= e50) & (a["c"] > e50) & np.isfinite(e200)
        if p.kiss in ("stack", "full"):
            good &= (e20 > e50) & (e50 > e100) & (e100 > e200)
        if p.kiss == "full":
            good &= prior >= 2
    bos = find_bos(a, p.swing)
    other = [j for j, _ in find_bos(arrays(h4, -d), p.swing)]
    all_bos = np.array(sorted({j for j, _ in bos} | set(other)))
    small = swings(-a["l"], p.small_swing)
    lvl15 = last_swing_level(m["h"], p.ltf_swing)
    f = dict.fromkeys(("bos", "gap", "gap_open", "touched", "idm", "discount", "confirmed", "volume", "ema", "strong", "order_block", "entered", "untouched", "front_run", "kiss"), 0)
    out = []
    for j, sw in bos:
        f["bos"] += 1
        org = sw + int(np.argmin(a["l"][sw: j + 1]))
        ks = np.arange(org + 2, j + 1)
        ks = ks[a["l"][ks] - a["h"][ks - 2] >= p.min_gap_atr * A[ks]]
        if not len(ks):
            continue
        f["gap"] += 1
        k = int(ks[np.argmin(a["l"][ks])] if p.gap == "lowest" else ks[np.argmax(a["l"][ks])])
        top, bot = a["l"][k], a["h"][k - 2]
        if k < j and a["l"][k + 1: j + 1].min() <= top:
            continue
        f["gap_open"] += 1
        # zone life: from the BOS close to the next BOS close (either side) or the time limit
        nxt = all_bos[np.searchsorted(all_bos, j, side="right"):]
        last4 = min(j + p.touch_bars, int(nxt[0]) if len(nxt) else len(a["c"]) - 1, len(a["c"]) - 1)
        b0, b1 = np.searchsorted(m["t"], [a["t"][j] + H4, a["t"][last4] + H4])
        hit = np.flatnonzero(m["l"][b0:b1] <= top)
        if not len(hit):
            f["untouched"] += 1
            near = np.flatnonzero(m["l"][b0:b1] <= top + p.front_atr * A[j])
            if len(near):
                n0 = b0 + near[0]
                rh = max(a["h"][org: j + 1].max(), m["h"][b0: n0 + 1].max())
                f["front_run"] += bool((m["h"][n0 + 1: b1] >= rh).any())
            continue
        f["touched"] += 1
        q = b0 + int(hit[0])
        t_q = m["t"][q]
        if p.use_idm:
            c = small[(small > org) & (small > k)]
            c = c[(a["l"][c] > top) & (a["t"][np.minimum(c + p.small_swing, len(a["t"]) - 1)] + H4 <= t_q)]
            if not len(c):
                continue
        f["idm"] += 1
        rng_hi = max(a["h"][org: j + 1].max(), m["h"][b0:q].max() if q > b0 else -np.inf)
        mid = (a["l"][org] + rng_hi) / 2
        if p.use_discount and top > mid:
            continue
        f["discount"] += 1
        stop = a["l"][org] - p.stop_atr * A[j]
        if p.entry == "touch":
            e, fill = q, min(m["o"][q], top)
        else:
            if p.kiss:                                      # first good kiss that also reaches the gap, with no 4H close beyond the EMA since the touch
                i, lim, ki = int(np.searchsorted(a["t"], t_q, side="right")) - 1, t_q + p.confirm_bars * M15, None
                while i < len(a["t"]) and a["t"][i] + H4 <= lim and a["c"][i] >= e50[i]:
                    if good[i] and a["l"][i] <= top:
                        ki = i
                        break
                    i += 1
                if ki is None:
                    continue
                f["kiss"] += 1
                e_kiss = int(np.searchsorted(m["t"], a["t"][ki] + H4))
            w = slice(q + 1, min(q + 1 + p.confirm_bars, len(m["c"])))
            ok = np.flatnonzero(m["c"][w] > lvl15[w])
            if m["l"][q] <= stop or not (len(ok) or p.kiss_only):
                continue
            cb = e_kiss - 1 if p.kiss_only else q + 1 + int(ok[0])
            if p.kiss:
                cb = max(cb, e_kiss - 1)
                done = slice(ki, int(np.searchsorted(a["t"], m["t"][cb] + M15 - H4, side="right")))     # 4H bars closed by the entry
                if (a["c"][done] < e50[done]).any():
                    continue
                if p.kiss_levels:
                    stop = a["l"][ki] - p.stop_atr * A[ki]
            if m["l"][(e_kiss if p.kiss_levels else q): cb + 1].min(initial=np.inf) <= stop or cb + 1 >= len(m["c"]):
                continue
            e = cb + 1
            fill = m["o"][e]
            if p.use_discount and fill > mid:
                continue
            fill += p.slip * abs(fill)
        f["confirmed"] += 1
        i4 = np.searchsorted(a["t"], t_q - H4, side="right") - 1          # last closed 4H bar at the touch
        near = p.near_atr * A[j]
        ema_near = bool(bot - near <= e200[i4] <= top + near)
        if p.min_quote_vol and not qv[i4] >= p.min_quote_vol:
            continue
        f["volume"] += 1
        if p.need_ema and not ema_near:
            continue
        f["ema"] += 1
        if p.strong_body and not a["c"][k - 1] - a["o"][k - 1] >= p.strong_body * A[k - 1]:
            continue
        f["strong"] += 1
        if p.order_block and not a["c"][k - 2] < a["o"][k - 2]:
            continue
        f["order_block"] += 1
        dist = (fill - stop) / abs(fill)
        if not p.min_stop <= dist <= p.max_stop:
            continue
        f["entered"] += 1
        target = fill + p.rr * (fill - stop) if p.target == "rr" and not p.kiss_levels else rng_hi
        if target <= fill:
            continue
        pp = p
        if p.kiss_exit:                                     # leave at the close of the first 4H bar that closes beyond the EMA after the entry
            i0 = int(np.searchsorted(a["t"] + H4, m["t"][e], side="right"))
            bad = np.flatnonzero(a["c"][i0:] < e50[i0:])
            if len(bad):
                pp = replace(p, max_hold=max(1, min(p.max_hold, int(np.searchsorted(m["t"], a["t"][i0 + bad[0]] + H4)) - e)))
        res = simulate(m, e, fill, stop, target, pp, d, intrabar=p.entry == "touch")
        out.append(dict(side=d, t_bos=int(a["t"][j]) + H4, t_touch=int(t_q), t_gap=int(a["t"][k]), t_in=int(m["t"][e]), e=e, fill=abs(fill), stop=abs(stop),
                        dist=dist, ema_near=ema_near, qv=float(qv[i4]), **res))
    return out, f


def coin_trades(h4, m15, p: G1Params, sides=(1, -1)) -> tuple[list[dict], dict]:
    out, funnel = [], {}
    for d in sides:
        t, f = side_setups(h4, m15, d, p)
        out += t
        funnel = {k: funnel.get(k, 0) + v for k, v in f.items()}
    return sorted(out, key=lambda r: (r["t_in"], -r["side"])), funnel


def split_holes(h4: pd.DataFrame, m15: pd.DataFrame, max_gap: str = "3D") -> list[tuple[pd.DataFrame, pd.DataFrame]]:
    """Separate histories on each side of a hole in the 15m candles; 4H candles that reach across a hole are dropped."""
    seg = (m15["ts"].diff() > pd.Timedelta(max_gap)).cumsum()
    out = []
    for _, m in m15.groupby(seg):
        lo, hi = m["ts"].iloc[0], m["ts"].iloc[-1] + pd.Timedelta("15min")
        h = h4[(h4["ts"] >= lo) & (h4["ts"] + pd.Timedelta("4h") <= hi)]
        if len(h) > 250:                                     # shorter than the EMA200 and swing warm-up
            out.append((h.reset_index(drop=True), m.reset_index(drop=True)))
    return out


def apply_limits(trades: list[dict], max_open: int = 3) -> list[dict]:
    """One position per coin and at most max_open in total, first come first served."""
    out, live = [], []
    for t in sorted(trades, key=lambda r: (r["t_in"], r["coin"], -r["side"])):
        live = [x for x in live if x["t_out"] > t["t_in"]]
        if len(live) >= max_open or any(x["coin"] == t["coin"] for x in live):
            continue
        live.append(t)
        out.append(t)
    return out


def summary(tr: list[dict], key: str = "r", risk: float = 0.01) -> dict:
    if not tr:
        return dict(n=0, win=np.nan, avg=np.nan, se=np.nan, pf=np.nan, dd=np.nan, net=np.nan)
    r = np.array([t[key] for t in sorted(tr, key=lambda t: t["t_out"])])
    eq = np.r_[1.0, np.cumprod(1 + risk * r)]
    loss = -r[r < 0].sum()
    return dict(n=len(r), win=100 * (r > 0).mean(), avg=r.mean(), se=r.std(ddof=1) / len(r) ** 0.5 if len(r) > 1 else np.nan,
                pf=r[r > 0].sum() / loss if loss else np.inf, dd=100 * (eq / np.maximum.accumulate(eq) - 1).min(), net=100 * (eq[-1] - 1))


def variant(**kw) -> G1Params:
    return replace(G1Params(), **kw)


def split_exit(near: list[dict], far: list[dict]) -> list[dict]:
    """Half the position at the near target, half at the far one, same entry and stop: R is the mean, the trade ends with its last half."""
    assert len(near) == len(far)
    out = []
    for a, b in zip(near, far):
        assert (a["t_in"], a["side"], a["fill"], a["stop"], a.get("coin")) == (b["t_in"], b["side"], b["fill"], b["stop"], b.get("coin"))
        out.append(dict(b, t_out=max(a["t_out"], b["t_out"]), r=(a["r"] + b["r"]) / 2, gross=(a["gross"] + b["gross"]) / 2, why=a["why"] + "+" + b["why"]))
    return out
