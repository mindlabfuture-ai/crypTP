"""Frozen Grade 1 v2 run (docs/GRADE1_V2_PREREG.md). usage: python tools/run_grade1_v2.py STAGE(1|2) LIST.txt NPZDIR [OUT.json]
Reuses the loader, workers, bootstrap and random-entry control of the EMA run with v2 parameters."""
import json, multiprocessing, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import run_grade1_ema as E
from cryptp.grade1 import apply_limits, summary, variant

BASE = dict(min_quote_vol=2e6, slip=0.001, strong_body=1.0, order_block=True)
V = {"main": {}, "v1": dict(strong_body=0.0, order_block=False), "strong move only": dict(order_block=False),
     "order block only": dict(strong_body=0.0), "zero costs": dict(fee=0.0, slip=0.0, funding=0.0)}
E.P.clear()
E.P.update({k: variant(**{**BASE, **v}) for k, v in V.items()})


def main():
    stage, lst, folder = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    rows = [x.split() for x in open(lst) if x.strip() and x[0] != "#"]
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as ex:
        R = list(ex.map(E.work, [(folder, x[0]) for x in rows], chunksize=2))
        pool = {k: apply_limits([t for x in R for t in x[1][k]], E.MAX_OPEN) for k in E.P}
        T = pool["main"]
        used = sorted({t["coin"] for t in T})
        ctl = np.hstack(list(ex.map(E.control, [(folder, c, [t for t in T if t["coin"] == c], 1000 + i) for i, c in enumerate(used)]))).mean(axis=1)
    sub = lambda f: summary([t for t in T if f(t)])
    S, N = summary(T), summary(pool["v1"])
    end = max(x[6] for x in R if x[6] is not None)
    start = min(pd.Timestamp(x[1] + "-01", tz="UTC") for x in rows) + pd.DateOffset(months=1)
    mid = (start + (end - start) / 2).timestamp()
    H = [sub(lambda t: t["t_in"] < mid), sub(lambda t: t["t_in"] >= mid)]
    L, X = sub(lambda t: t["side"] > 0), sub(lambda t: t["side"] < 0)
    top5 = set(pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False).index[:5])
    E5 = sub(lambda t: t["coin"] not in top5)
    b = E.boot(T)
    b01, p95 = np.quantile(b, 0.01), np.quantile(ctl, 0.95)
    print(f"STAGE {stage}: coins {len(R)}, with trades {len(used)}, half split {pd.Timestamp(mid, unit='s')}")
    for k in pool:
        print(f"{k:18s}", E.fmt(summary(pool[k])))
    for n, s in [("half 1", H[0]), ("half 2", H[1]), ("long", L), ("short", X), ("w/o top 5", E5)]:
        print(f"{n:18s}", E.fmt(s))
    print(f"bootstrap: 1st pct {b01:+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}, share <= 0: {(b <= 0).mean():.3f}")
    print(f"random entries: median {np.median(ctl):+.3f}, p95 {p95:+.3f}")
    ok = all(x[3] for x in R)
    print("prefix test", "PASS" if ok else "FAIL", sum(x[4] for x in R), "trades checked")
    if stage == 1:
        print("STAGE 1:", "SURVIVES" if ok and S["avg"] > 0 and S["avg"] > N["avg"] else "STOP")
    else:
        for k, v in {">=150 trades": S["n"] >= 150, "bootstrap 99% > 0": b01 > 0, "PF >= 1.15": S["pf"] >= 1.15, "max DD < 25%": S["dd"] > -25,
                     "both halves > 0": H[0]["avg"] > 0 and H[1]["avg"] > 0, "long and short > 0": L["avg"] > 0 and X["avg"] > 0,
                     "without top 5 coins > 0": E5["avg"] > 0, "beats random p95": S["avg"] > p95, "beats v1": S["avg"] > N["avg"], "prefix test": ok}.items():
            print("PASS" if v else "FAIL", k)
    print("funnel", {q: sum(x[2]["main"].get(q, 0) for x in R) for q in next(x[2]["main"] for x in R if x[2]["main"])})
    print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in E.months(T)]).agg(["count", "mean", "sum"]).round(2))
    if len(sys.argv) > 4:
        json.dump(T, open(sys.argv[4], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
