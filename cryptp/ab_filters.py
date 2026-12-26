"""Strategy AB over a full history with optional Grade 1 filters (docs/AB_GRADE1_PREREG.md). Research only: the bot does not import this.
Orders reproduce cryptp/ab.py (a test compares them bar by bar); shorts run on negated prices."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .ab import AbParams
from .grade1 import H4, H8, M15, arrays, swings
from .indicators import ema

FILTERS = ("idm", "discount", "strong", "ob", "ema")


def ab_history(h4: pd.DataFrame, d: int, p: AbParams = AbParams()) -> list[dict]:
    """Every order AB would have placed on side d, with the filter flags known at placement. Prices are in the (possibly negated) frame of side d."""
    a = arrays(h4, d)
    t, o, h, l, c = (a[k] for k in "tohlc")
    N, n = len(c), p.nmaj
    pc = np.r_[c[0], c[:-1]]
    atr = pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).rolling(14, min_periods=1).mean().to_numpy()
    e200 = d * ema(h4["close"], 200).to_numpy()
    e200[:200] = np.nan
    qv = (h4["close"] * h4["volume"]).rolling(180).sum().to_numpy() / 30 if "volume" in h4 else np.full(N, np.nan)
    hi, lo, small = swings(h, n), swings(-l, n), swings(-l, 2)
    out = []
    for q in lo:
        born = q + n
        prior = hi[hi < q]
        gaps = [k for k in range(max(q - 1, 1), q + 3) if k + 2 <= born and l[k + 2] > h[k]]
        if born >= N or not len(prior) or not gaps:
            continue
        end = min(born + p.dead_after + 1, N - 1)
        w = c[born: end + 1]
        up = np.flatnonzero(w[1:] > h[prior[-1]])
        dead = np.flatnonzero(w < l[q])
        if not len(up) or (len(dead) and dead[0] <= up[0] + 1):
            continue
        arm = born + 1 + int(up[0])
        first = max(arm - p.history + 1, 0) + n               # the bot only replays the last `history` bars
        if arm < 59 or prior[-1] < first:
            continue
        lim, stop = (h[q] + l[q]) / 2, l[q] - p.buf_atr * atr[arm]
        risk = lim - stop
        known = hi[(hi >= first) & (hi + n <= arm)]
        tgt = h[known][h[known] > lim + p.min_rr * risk]
        if risk <= 0 or not len(tgt):
            continue
        k = min(gaps, key=lambda g: l[g + 2])
        z = dict(side=d, arm=arm, lim=lim, stop=stop, target=tgt.min(), far=l[q], t_arm=int(t[arm]) + H4, t_exp=int(t[arm]) + H4 * (1 + p.valid), qv=float(qv[arm]),
                 strong=bool(c[k + 1] - o[k + 1] >= atr[k + 1]), ob=bool(c[k] < o[k]))
        for tag, at in (("", arm), ("i_", None)):            # flags at the arming bar, and at the bar that confirms the inducement if later
            if at is None:
                s = small[(small > q) & (l[small] > h[q])]
                z["idm_bar"] = at = max(int(s[0]) + 2, arm) if len(s) else None
                if at is None or at >= N:
                    z["idm_bar"] = None
                    continue
            near = 0.5 * atr[at]
            z[tag + "discount"] = bool(lim <= (l[q] + h[q: at + 1].max()) / 2)
            z[tag + "ema"] = bool(l[q] - near <= e200[at] <= h[q] + near)
        z["t_idm"] = None if z["idm_bar"] is None else int(t[z["idm_bar"]]) + H4
        out.append(z)
    return out


def sim_be(m: dict, e: int, fill: float, stop: float, target: float, fee: float, slip: float, funding: float, be_r: float = 1.0, cap: int = 1600) -> dict:
    """Walk 15m bars from the fill bar e: stop first, no target on the fill bar, stop to entry from the bar after +be_r R is reached."""
    end = min(e + cap, len(m["c"]))
    lo, hi, op = m["l"][e:end], m["h"][e:end], m["o"][e:end]
    risk, n = fill - stop, end - e
    first = lambda x: int(np.argmax(x)) if x.any() else n
    up = hi >= fill + be_r * risk
    up[0] = False
    b = first(up) + 1                                        # breakeven stop is live from this bar
    lvl = np.where(np.arange(n) >= b, fill, stop) if be_r > 0 else np.full(n, stop)
    tg = hi >= target
    tg[0] = False
    s, g = first(lo <= lvl), first(tg)
    sl = slip * abs(fill)
    if s < n and s <= g:
        x, why, px = s, "breakeven" if s >= b and be_r > 0 else "stop", (min(op[s], lvl[s]) if s else lvl[s]) - sl
    elif g < n:
        x, why, px = g, "target", target
    else:
        x, why, px = n - 1, "time" if n == cap else "open", m["c"][end - 1] - sl
    n_f = m["t"][e + x] // H8 - m["t"][e] // H8
    gross = (px - fill) / risk
    return dict(t_out=int(m["t"][e + x]) + M15, why=why, gross=gross, r=gross - (fee * (abs(fill) + abs(px)) + funding * abs(fill) * n_f) / risk)


def ab_trades(h4: pd.DataFrame, m15: pd.DataFrame, filters: tuple = (), min_qv: float = 2e6, fee: float = 0.00055, slip: float = 0.001, funding: float = 0.0001,
              bot_fill: bool = False) -> list[dict]:
    """Orders (filled or not) after the filters. t_in = placement time, so an unfilled order also holds a position slot."""
    out = []
    for d in (1, -1):
        m = arrays(m15, d)
        for z in ab_history(h4, d):
            tag, t0 = ("i_", z["t_idm"]) if "idm" in filters else ("", z["t_arm"])
            if t0 is None or t0 >= z["t_exp"] or (min_qv and not z["qv"] >= min_qv):
                continue
            if not all(z[tag + f] if f in ("discount", "ema") else z[f] for f in filters if f != "idm"):
                continue
            a0, b0, b1 = np.searchsorted(m["t"], [z["t_arm"], t0, z["t_exp"]])
            if (m["l"][a0:b0] <= z["lim"]).any() or b0 >= len(m["t"]):
                continue
            hit = np.flatnonzero(m["l"][b0:b1] <= z["lim"])
            base = dict(side=d, t_in=int(t0), limit=abs(z["lim"]), stop=abs(z["stop"]), target=abs(z["target"]), dist=(z["lim"] - z["stop"]) / abs(z["lim"]),
                        rr=(z["target"] - z["lim"]) / (z["lim"] - z["stop"]), qv=z["qv"])
            e = b0 + int(hit[0]) if len(hit) else None
            if e is None or (bot_fill and m["c"][e] < z["far"]):
                out.append(dict(base, filled=False, t_out=int(z["t_exp"] if e is None else m["t"][e] + M15), r=0.0, why="unfilled" if e is None else "cancelled"))
                continue
            out.append(dict(base, filled=True, e=e, t_fill=int(m["t"][e]), **sim_be(m, e, z["lim"], z["stop"], z["target"], fee, slip, funding)))
    return out
