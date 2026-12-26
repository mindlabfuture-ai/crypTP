"""Frozen Grade 1 + EMA 200 run (docs/GRADE1_EMA_PREREG.md). usage: python tools/run_grade1_ema.py LIST.txt NPZDIR [OUT.json]"""
import json, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cryptp.grade1 import apply_limits, arrays, coin_trades, simulate, split_holes, summary, variant

BASE = dict(need_ema=True, min_quote_vol=2e6, slip=0.001)
VARIANTS = {"main": {}, "no EMA requirement": dict(need_ema=False), "zero costs": dict(fee=0.0, slip=0.0, funding=0.0),
            "slippage 2 bps": dict(slip=0.0002), "slippage 20 bps": dict(slip=0.002)}
P = {k: variant(**{**BASE, **v}) for k, v in VARIANTS.items()}
MAX_OPEN = 5


def load(folder, coin):
    z = np.load(f"{folder}/{coin}.npz")
    h = pd.DataFrame(z["h4"], columns=["ts", "open", "high", "low", "close", "volume"])
    m = pd.DataFrame(z["m15"], columns=["ts", "open", "high", "low", "close"])
    for d in (h, m):
        d["ts"] = pd.to_datetime(d["ts"], unit="ms", utc=True)
    return split_holes(h, m)


def work(job):
    folder, coin = job
    res, funnel, ok, n_checked = {k: [] for k in P}, {k: {} for k in P}, True, 0
    segs = load(folder, coin)
    for g, (h, m) in enumerate(segs):
        for k, p in P.items():
            t, f = coin_trades(h, m, p)
            res[k] += [dict(x, coin=coin, seg=g) for x in t]
            funnel[k] = {q: funnel[k].get(q, 0) + v for q, v in f.items()}
        whole = [x for x in res["main"] if x["seg"] == g]
        for q in (0.3, 0.55, 0.8):
            cut = m["ts"].iloc[int(len(m) * q)].floor("4h")
            hh, mm = h[h["ts"] < cut], m[m["ts"] < cut]
            if len(hh) <= 250:
                continue
            end = int(cut.timestamp())
            pick = lambda ts: [(x["t_in"], x["side"], x["fill"], x["stop"], x["r"], x["qv"]) for x in ts if x["t_out"] < end]
            a, b = pick(coin_trades(hh, mm, P["main"])[0]), pick(whole)
            ok &= a == b
            n_checked += len(b)
    last = segs[-1][1]["ts"].iloc[-1] if segs else None
    return coin, res, funnel, ok, n_checked, len(segs), last


def control(job):
    folder, coin, trades, seed = job
    p, rng, segs = P["main"], np.random.default_rng(seed), load(folder, coin)
    out, cache = np.zeros((200, len(trades))), {}
    for n, t in enumerate(trades):
        if t["seg"] not in cache:
            m15 = segs[t["seg"]][1]
            cache[t["seg"]] = ({d: arrays(m15, d) for d in (1, -1)}, (m15["ts"].dt.year * 12 + m15["ts"].dt.month).to_numpy())
        fr, mon = cache[t["seg"]]
        m = fr[t["side"]]
        for i, e in enumerate(rng.choice(np.flatnonzero(mon == mon[t["e"]]), 200)):
            fill = m["o"][e] + p.slip * abs(m["o"][e])
            stop = fill - t["dist"] * abs(fill)
            out[i, n] = simulate(m, int(e), fill, stop, fill + p.rr * (fill - stop), p, t["side"])["r"]
    return out


def fmt(s):
    return f"{s['n']:5d}  win {s['win']:5.1f}%  avg {s['avg']:+.3f}R (SE {s['se']:.3f})  PF {s['pf']:.2f}  net {s['net']:+7.1f}%  DD {s['dd']:6.1f}%"


def months(tr):
    return pd.to_datetime([t["t_in"] for t in tr], unit="s").strftime("%Y-%m")


def boot(tr, seed=7):
    g = pd.DataFrame(dict(m=months(tr), r=[t["r"] for t in tr])).groupby("m")["r"].agg(["sum", "count"]).to_numpy()
    ix = np.random.default_rng(seed).integers(0, len(g), (10000, len(g)))
    return g[ix, 0].sum(1) / g[ix, 1].sum(1)


def boot_diff(tr):
    d = pd.DataFrame(dict(m=months(tr), r=[t["r"] for t in tr], e=[t["ema_near"] for t in tr]))
    g = np.stack([d[d.e == v].groupby("m")["r"].agg(["sum", "count"]).reindex(sorted(d.m.unique()), fill_value=0).to_numpy() for v in (True, False)])
    ix = np.random.default_rng(8).integers(0, g.shape[1], (10000, g.shape[1]))
    s = g[:, ix].sum(2)
    with np.errstate(all="ignore"):
        x = s[0, :, 0] / s[0, :, 1] - s[1, :, 0] / s[1, :, 1]
    return x[np.isfinite(x)]


def main():
    coins = [x.split()[0] for x in open(sys.argv[1]) if x.strip() and x[0] != "#"]
    folder = sys.argv[2]
    with ProcessPoolExecutor(4) as ex:
        R = list(ex.map(work, [(folder, c) for c in coins], chunksize=2))
        raw = {k: [t for x in R for t in x[1][k]] for k in P}
        pool = {k: apply_limits(v, MAX_OPEN) for k, v in raw.items()}
        T = pool["main"]
        used = sorted({t["coin"] for t in T})
        ctl = np.hstack(list(ex.map(control, [(folder, c, [t for t in T if t["coin"] == c], 1000 + i) for i, c in enumerate(used)]))).mean(axis=1)
    sub = lambda f: summary([t for t in T if f(t)])
    S, N = summary(T), summary(pool["no EMA requirement"])
    end = max(x[6] for x in R if x[6] is not None)
    start = min(pd.Timestamp(a + "-01", tz="UTC") for a in (x.split()[1] for x in open(sys.argv[1]) if x.strip() and x[0] != "#")) + pd.DateOffset(months=1)
    mid = (start + (end - start) / 2).timestamp()
    H = [sub(lambda t: t["t_in"] < mid), sub(lambda t: t["t_in"] >= mid)]
    L, X = sub(lambda t: t["side"] > 0), sub(lambda t: t["side"] < 0)
    per = pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False)
    top5 = set(per.index[:5])
    E5 = sub(lambda t: t["coin"] not in top5)
    alive = {x[0] for x in R if x[6] is not None and x[6] >= end - pd.Timedelta("1D")}
    print(f"coins {len(R)}, with trades {len(used)}, extra histories from holes {sum(max(x[5] - 1, 0) for x in R)}, no usable history {sum(x[5] == 0 for x in R)}")
    print("MAIN       ", fmt(S))
    print("no EMA req ", fmt(N))
    for n, s in [("half 1", H[0]), ("half 2", H[1]), ("long", L), ("short", X), ("w/o top 5", E5), ("still live", sub(lambda t: t["coin"] in alive)),
                 ("stopped", sub(lambda t: t["coin"] not in alive)), ("vol >=10M", sub(lambda t: t["qv"] >= 1e7)), ("vol 2-10M", sub(lambda t: t["qv"] < 1e7))]:
        print(f"{n:11s}", fmt(s))
    print("half split at", pd.Timestamp(mid, unit="s"), " top 5:", per.head(5).round(1).to_dict())
    b = boot(T)
    b01, p95 = np.quantile(b, 0.01), np.quantile(ctl, 0.95)
    print(f"bootstrap: 1st pct {b01:+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}, share <= 0: {(b <= 0).mean():.3f}")
    print(f"random entries: median {np.median(ctl):+.3f}, p95 {p95:+.3f}")
    A = pool["no EMA requirement"]
    print("EMA trades vs non-EMA trades:", fmt(summary([t for t in A if t["ema_near"]])), "|", fmt(summary([t for t in A if not t["ema_near"]])))
    q = np.quantile(boot_diff(A), [.05, .5, .95])
    print("difference, 5/50/95%:", q.round(3))
    crit = {">=250 trades": S["n"] >= 250, "bootstrap 99% > 0": b01 > 0, "PF >= 1.15": S["pf"] >= 1.15, "max DD < 25%": S["dd"] > -25,
            "both halves > 0": H[0]["avg"] > 0 and H[1]["avg"] > 0, "long and short > 0": L["avg"] > 0 and X["avg"] > 0,
            "without top 5 coins > 0": E5["avg"] > 0, "beats random p95": S["avg"] > p95, "beats no-EMA rule": S["avg"] > N["avg"],
            "prefix test": all(x[3] for x in R)}
    for k, v in crit.items():
        print("PASS" if v else "FAIL", k)
    print("prefix-checked trades", sum(x[4] for x in R))
    for k in P:
        print(f"{k:20s}", fmt(summary(pool[k])), " skipped by limits", len(raw[k]) - len(pool[k]))
    print("funnel", {q: sum(x[2]["main"].get(q, 0) for x in R) for q in next(x[2]["main"] for x in R if x[2]["main"])})
    print("exits", pd.Series([t["why"] for t in T]).value_counts().to_dict(), "median stop %", round(100 * np.median([t["dist"] for t in T]), 2),
          "cost R/trade", round(np.mean([t["gross"] - t["r"] for t in T]), 3))
    print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in months(T)]).agg(["count", "mean", "sum"]).round(2))
    if len(sys.argv) > 3:
        json.dump(T, open(sys.argv[3], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
