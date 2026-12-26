"""Frozen target test (docs/GRADE1_TARGETS_PREREG.md). usage: python tools/run_grade1_targets.py LIST_A DIR_A LIST_B DIR_B LIST_SIX DIR_SIX [OUT.json]"""
import json, multiprocessing, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import run_grade1_ema as E
from cryptp.grade1 import apply_limits, arrays, coin_trades, simulate, split_exit, summary, variant

RRS = (2.0, 3.0, 5.0)
BIG = dict(min_quote_vol=2e6, slip=0.001)
RULES = {"v1": BIG, "v2": dict(BIG, strong_body=1.0, order_block=True), "v1 zero cost": dict(BIG, fee=0.0, slip=0.0, funding=0.0),
         "v2 zero cost": dict(BIG, strong_body=1.0, order_block=True, fee=0.0, slip=0.0, funding=0.0), "six v1": {}}
EXITS = ("1:2", "1:3", "1:5", "1:3+1:5")


def work(job):
    folder, coin, group = job
    out, segs = {}, E.load(folder, coin)
    for name, kw in RULES.items():
        if (group == "six") != (name == "six v1"):
            continue
        t = {}
        for rr in RRS:
            t[rr] = [dict(x, coin=coin, seg=g, group=group, folder=folder) for g, (h, m) in enumerate(segs) for x in coin_trades(h, m, variant(**kw, rr=rr))[0]]
        out[name] = dict(zip(EXITS, [t[2.0], t[3.0], t[5.0], split_exit(t[3.0], t[5.0])]))
    return out


def control(job):
    """200 random entries per trade: same coin, month, side, stop distance and split exit."""
    folder, coin, trades, seed = job
    p, rng, segs = variant(**BIG), np.random.default_rng(seed), E.load(folder, coin)
    out = np.zeros((200, len(trades)))
    fr = [({d: arrays(m, d) for d in (1, -1)}, (m["ts"].dt.year * 12 + m["ts"].dt.month).to_numpy()) for _, m in segs]
    for n, t in enumerate(trades):
        m, mon = fr[t["seg"]][0][t["side"]], fr[t["seg"]][1]
        for i, e in enumerate(rng.choice(np.flatnonzero(mon == mon[t["e"]]), 200)):
            fill = m["o"][e] + p.slip * abs(m["o"][e])
            risk = t["dist"] * abs(fill)
            out[i, n] = np.mean([simulate(m, int(e), fill, fill - risk, fill + k * risk, p, t["side"])["r"] for k in (3, 5)])
    return out


def main():
    jobs = []
    for g, lst, d in zip(("A", "B", "six"), sys.argv[1:6:2], sys.argv[2:7:2]):
        jobs += [(d, x.split()[0], g) for x in open(lst) if x.strip() and x[0] != "#"]
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as ex:
        R = list(ex.map(work, jobs, chunksize=2))
        pool = {(n, x): apply_limits([t for r in R if n in r for t in r[n][x]], 3 if n == "six v1" else E.MAX_OPEN) for n in RULES for x in EXITS}
        ctl = {}
        for n in ("v1", "v2"):
            by = {}
            for t in pool[n, "1:3+1:5"]:
                by.setdefault((t["folder"], t["coin"]), []).append(t)
            ctl[n] = np.hstack(list(ex.map(control, [(*k, v, 3000 + i) for i, (k, v) in enumerate(by.items())], chunksize=4))).mean(axis=1)
    for n in RULES:
        for x in EXITS:
            print(f"{n:13s} {x:8s}", E.fmt(summary(pool[n, x])))
    for n in ("v1", "v2"):
        T = pool[n, "1:3+1:5"]
        sub = lambda f: summary([t for t in T if f(t)])
        ts = [t["t_in"] for t in T]
        mid = pd.Timestamp("2022-06-01").timestamp()          # same split as the 281-coin tests
        per = pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False)
        q = {"half 1": sub(lambda t: t["t_in"] < mid), "half 2": sub(lambda t: t["t_in"] >= mid), "long": sub(lambda t: t["side"] > 0),
             "short": sub(lambda t: t["side"] < 0), "281 coins": sub(lambda t: t["group"] == "A"), "273 coins": sub(lambda t: t["group"] == "B"),
             "w/o top 5": sub(lambda t: t["coin"] not in set(per.index[:5]))}
        print(f"\n== {n}, half at 1:3 and half at 1:5")
        for k, s in q.items():
            print(f"{k:10s}", E.fmt(s))
        s, b, p95 = summary(T), E.boot(T), np.quantile(ctl[n], .95)
        print(f"bootstrap 1st pct {np.quantile(b, .01):+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}; random median {np.median(ctl[n]):+.3f}, p95 {p95:+.3f}")
        pos = lambda *k: all(q[i]["avg"] > 0 for i in k)
        for k, v in {"bootstrap 99% > 0": np.quantile(b, .01) > 0, "PF >= 1.15": s["pf"] >= 1.15, "max DD < 25%": s["dd"] > -25, "both halves > 0": pos("half 1", "half 2"),
                     "long and short > 0": pos("long", "short"), "both coin sets > 0": pos("281 coins", "273 coins"), "without top 5 > 0": pos("w/o top 5"),
                     "beats random p95": s["avg"] > p95}.items():
            print("PASS" if v else "FAIL", k)
        w = pd.Series([t["why"] for t in T]).value_counts()
        print("exits (first half + second half)", w.to_dict())
        print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in E.months(T)]).agg(["count", "mean"]).round(2).T.to_string())
    if len(sys.argv) > 7:
        json.dump({n: pool[n, "1:3+1:5"] for n in ("v1", "v2")}, open(sys.argv[7], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
