"""Frozen Grade 1 + EMA 50 kiss test (docs/GRADE1_KISS_PREREG.md). usage: python tools/run_grade1_kiss.py OUT.json LIST DIR [LIST DIR ...]"""
import json, multiprocessing, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import run_grade1_ema as E
from cryptp.grade1 import apply_limits, coin_trades, split_exit, summary, variant

BIG = dict(min_quote_vol=2e6, slip=0.001)
FREE = dict(fee=0.0, slip=0.0, funding=0.0)
RULES = {"v1": {}, "full": dict(kiss="full"), "kiss only": dict(kiss="wick"), "kiss + line-up": dict(kiss="stack"),
         "full, zero cost": dict(kiss="full", **FREE), "kiss only, zero cost": dict(kiss="wick", **FREE),
         "full, EMA exit": dict(kiss="full", kiss_exit=True), "kiss only, EMA exit": dict(kiss="wick", kiss_exit=True),
         "full, no CHoCH": dict(kiss="full", kiss_only=True), "kiss only, no CHoCH": dict(kiss="wick", kiss_only=True),
         "full, reel stop+target": dict(kiss="full", kiss_only=True, kiss_levels=True), "kiss only, reel stop+target": dict(kiss="wick", kiss_only=True, kiss_levels=True)}
JUDGED, MID = ("full", "kiss only"), pd.Timestamp("2022-06-01").timestamp()


def work(job):
    folder, coin = job
    segs, out = E.load(folder, coin), {}
    run = lambda **kw: [dict(x, coin=coin, folder=folder, seg=g) for g, (h, m) in enumerate(segs) for x in coin_trades(h, m, variant(**{**BIG, **kw}))[0]]
    for n, kw in RULES.items():
        out[n] = run(**kw)
    for n in JUDGED:
        out[n + ", 1:3+1:5"] = split_exit(run(**RULES[n], rr=3.0), run(**RULES[n], rr=5.0))
    kissed = {(t["t_bos"], t["side"], t["seg"]) for t in out["kiss only"]}
    out["v1 without a kiss"] = [t for t in out["v1"] if (t["t_bos"], t["side"], t["seg"]) not in kissed]
    return out


def main():
    jobs = [(d, x.split()[0]) for lst, d in zip(sys.argv[2::2], sys.argv[3::2]) for x in open(lst) if x.strip() and x[0] != "#"]
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as ex:
        R = list(ex.map(work, jobs, chunksize=2))
        pool = {n: apply_limits([t for r in R for t in r[n]], E.MAX_OPEN) for n in R[0]}
        ctl = {}
        for n in JUDGED:
            by = {}
            for t in pool[n]:
                by.setdefault((t["folder"], t["coin"]), []).append(t)
            ctl[n] = np.hstack(list(ex.map(E.control, [(*k, v, 5000 + i) for i, (k, v) in enumerate(by.items())], chunksize=2))).mean(axis=1)
    print("coins", len(jobs))
    for n, t in pool.items():
        print(f"{n:28s}", E.fmt(summary(t)))
    for n in JUDGED:
        T = pool[n]
        sub = lambda f: summary([t for t in T if f(t)])
        per = pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False)
        q = {"before 2022-06": sub(lambda t: t["t_in"] < MID), "after 2022-06": sub(lambda t: t["t_in"] >= MID), "long": sub(lambda t: t["side"] > 0), "short": sub(lambda t: t["side"] < 0),
             "w/o top 5": sub(lambda t: t["coin"] not in set(per.index[:5]))}
        print(f"\n== {n}")
        for k, s in q.items():
            print(f"{k:15s}", E.fmt(s))
        s, b, p95 = summary(T), E.boot(T), np.quantile(ctl[n], .95)
        print(f"bootstrap 1st pct {np.quantile(b, .01):+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}; random median {np.median(ctl[n]):+.3f}, p95 {p95:+.3f}")
        pos = lambda *k: all(q[i]["avg"] > 0 for i in k)
        for k, v in {">=150 trades": s["n"] >= 150, "bootstrap 99% > 0": np.quantile(b, .01) > 0, "PF >= 1.15": s["pf"] >= 1.15, "max DD < 25%": s["dd"] > -25,
                     "both periods > 0": pos("before 2022-06", "after 2022-06"), "long and short > 0": pos("long", "short"), "without top 5 > 0": pos("w/o top 5"),
                     "beats random p95": s["avg"] > p95, "beats v1": s["avg"] > summary(pool["v1"])["avg"]}.items():
            print("PASS" if v else "FAIL", k)
        print("exits", pd.Series([t["why"] for t in T]).value_counts().to_dict(), "median stop %", round(100 * np.median([t["dist"] for t in T]), 2))
        print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in E.months(T)]).agg(["count", "mean"]).round(2).T.to_string())
    json.dump({n: pool[n] for n in JUDGED}, open(sys.argv[1], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
