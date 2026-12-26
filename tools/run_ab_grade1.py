"""Frozen Strategy AB + Grade 1 filter run (docs/AB_GRADE1_PREREG.md). usage: python tools/run_ab_grade1.py OUT.json LIST DIR [LIST DIR ...]"""
import json, multiprocessing, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import run_grade1_ema as E
from cryptp.ab_filters import ab_trades, sim_be
from cryptp.candd import SYMBOLS
from cryptp.grade1 import apply_limits, arrays, summary

G = ("idm", "discount", "strong", "ob")
FREE, BOT = dict(fee=0.0, slip=0.0, funding=0.0), dict(fee=0.0003, slip=0.0005, funding=0.0)
V = {"AB baseline": {}, "AB + G1 filters": dict(filters=G), "+ inducement": dict(filters=("idm",)), "+ discount": dict(filters=("discount",)),
     "+ strong move": dict(filters=("strong",)), "+ order block": dict(filters=("ob",)), "+ EMA 200": dict(filters=("ema",)),
     "AB zero costs": FREE, "G1 zero costs": dict(filters=G, **FREE), "AB bot costs": BOT, "AB bot fill rule": dict(bot_fill=True), "AB bot fill+costs": dict(bot_fill=True, **BOT)}
CUT, MID, MAX_OPEN = pd.Timestamp("2025-09-01").timestamp(), pd.Timestamp("2022-06-01").timestamp(), 10


def work(job):
    folder, coin = job
    segs = E.load(folder, coin)
    return {k: [dict(t, coin=coin, folder=folder, seg=g) for g, (h, m) in enumerate(segs) for t in ab_trades(h, m, **kw)] for k, kw in V.items()}


def control(job):
    folder, coin, trades, seed = job
    rng, segs = np.random.default_rng(seed), E.load(folder, coin)
    fr = [({d: arrays(m, d) for d in (1, -1)}, (m["ts"].dt.year * 12 + m["ts"].dt.month).to_numpy()) for _, m in segs]
    out = np.zeros((200, len(trades)))
    for n, t in enumerate(trades):
        m, mon = fr[t["seg"]][0][t["side"]], fr[t["seg"]][1]
        for i, e in enumerate(rng.choice(np.flatnonzero(mon == mon[t["e"]]), 200)):
            fill = m["o"][e]
            risk = t["dist"] * abs(fill)
            out[i, n] = sim_be(m, int(e), fill, fill - risk, fill + t["rr"] * risk, 0.00055, 0.001, 0.0001)["r"]
    return out


def main():
    jobs = [(d, x.split()[0]) for lst, d in zip(sys.argv[2::2], sys.argv[3::2]) for x in open(lst) if x.strip() and x[0] != "#"]
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as ex:
        R = list(ex.map(work, jobs, chunksize=2))
        orders = {k: apply_limits([t for r in R for t in r[k]], MAX_OPEN) for k in V}
        full = {k: [t for t in v if t["filled"]] for k, v in orders.items()}
        old = {k: [t for t in v if t["t_in"] < CUT] for k, v in full.items()}
        ctl = {}
        for k in ("AB baseline", "AB + G1 filters"):
            by = {}
            for t in old[k]:
                by.setdefault((t["folder"], t["coin"]), []).append(t)
            ctl[k] = np.hstack(list(ex.map(control, [(*c, v, 5000 + i) for i, (c, v) in enumerate(by.items())], chunksize=4))).mean(axis=1)
    print(f"coins {len(jobs)}; judged period: orders before 2025-09-01\n-- judged period")
    for k in V:
        print(f"{k:18s}", E.fmt(summary(old[k])))
    tuned = {c + "USDT" for c in SYMBOLS}
    late = lambda k, f: summary([t for r in R for t in r[k] if t["filled"] and t["t_in"] >= CUT and f(t)])
    print("-- from 2025-09-01, no position limit (tuning period)")
    for k in ("AB baseline", "AB bot fill+costs", "AB + G1 filters"):
        print(f"{k:18s} 25 tuned coins", E.fmt(late(k, lambda t: t["coin"] in tuned)), "\n" + " " * 18, "other coins   ", E.fmt(late(k, lambda t: t["coin"] not in tuned)))
    print("tuned coins present:", len(tuned & {c for _, c in jobs}))
    base = summary(old["AB baseline"])["avg"]
    for k in ctl:
        T = old[k]
        sub = lambda f: summary([t for t in T if f(t)])
        per = pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False)
        q = {"half 1": sub(lambda t: t["t_in"] < MID), "half 2": sub(lambda t: t["t_in"] >= MID), "long": sub(lambda t: t["side"] > 0), "short": sub(lambda t: t["side"] < 0),
             "w/o top 5": sub(lambda t: t["coin"] not in set(per.index[:5])), "25 tuned coins": sub(lambda t: t["coin"] in tuned)}
        print(f"\n== {k}")
        for n, s in q.items():
            print(f"{n:15s}", E.fmt(s))
        s, b, p95 = summary(T), E.boot(T), np.quantile(ctl[k], .95)
        print(f"bootstrap 1st pct {np.quantile(b, .01):+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}; random median {np.median(ctl[k]):+.3f}, p95 {p95:+.3f}")
        pos = lambda *n: all(q[i]["avg"] > 0 for i in n)
        crit = {">=200 trades": s["n"] >= 200, "bootstrap 99% > 0": np.quantile(b, .01) > 0, "PF >= 1.15": s["pf"] >= 1.15, "max DD < 25%": s["dd"] > -25,
                "both halves > 0": pos("half 1", "half 2"), "long and short > 0": pos("long", "short"), "without top 5 > 0": pos("w/o top 5"), "beats random p95": s["avg"] > p95}
        if k != "AB baseline":
            crit["beats AB baseline"] = s["avg"] > base
        for n, v in crit.items():
            print("PASS" if v else "FAIL", n)
        print("exits", pd.Series([t["why"] for t in T]).value_counts().to_dict(), "median stop %", round(100 * np.median([t["dist"] for t in T]), 2), "median target R", round(np.median([t["rr"] for t in T]), 2),
              "orders", sum(t["t_in"] < CUT for t in orders[k]), "before limits", sum(t["t_in"] < CUT for r in R for t in r[k]))
        print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in E.months(T)]).agg(["count", "mean"]).round(2).T.to_string())
    json.dump({k: old[k] for k in ctl}, open(sys.argv[1], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
