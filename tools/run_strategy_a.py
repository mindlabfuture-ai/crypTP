"""Frozen Strategy A retest (docs/STRATEGY_A_RETEST_PREREG.md). usage: python tools/run_strategy_a.py OUT.json LIST DIR [LIST DIR ...]"""
import json, multiprocessing, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import run_grade1_ema as E
from cryptp.candd import SYMBOLS
from cryptp.grade1 import apply_limits, arrays, simulate, summary, variant
from cryptp.swing_history import swing_trades
from cryptp.tradebot.config import Swing

RULES = {"original": Swing(), "aggressive": Swing(rr=3.0, cross_window=240, pullback_bars=12, pullback_tol_atr=0.5, breakout_bars=2, min_risk_pct=0.15)}
COSTS = {"full costs": {}, "shorts receive funding": dict(shorts_receive=True), "bot costs": dict(fee=0.0003, slip=0.0005, funding=0.0), "zero costs": dict(fee=0.0, slip=0.0, funding=0.0)}
MID, MAX_OPEN = pd.Timestamp("2022-09-01").timestamp(), 25
TUNED = {c + "USDT" for c in SYMBOLS}
judged = lambda t: not (t["coin"] in TUNED and t["t_in"] >= MID)


def work(job):
    folder, coin = job
    segs = E.load(folder, coin)
    return {(r, c): [dict(t, coin=coin, folder=folder, seg=g) for g, (h, m) in enumerate(segs) for t in swing_trades(h, m, p, **kw)] for r, p in RULES.items() for c, kw in COSTS.items()}


def control(job):
    folder, coin, trades, seed, rule = job
    s = RULES[rule]
    p, rng, segs = variant(rr=s.rr, max_hold=s.cap_bars * 16, slip=0.001), np.random.default_rng(seed), E.load(folder, coin)
    fr = [({d: arrays(m, d) for d in (1, -1)}, (m["ts"].dt.year * 12 + m["ts"].dt.month).to_numpy()) for _, m in segs]
    out = np.zeros((200, len(trades)))
    for n, t in enumerate(trades):
        m, mon = fr[t["seg"]][0][t["side"]], fr[t["seg"]][1]
        for i, e in enumerate(rng.choice(np.flatnonzero(mon == mon[t["e"]]), 200)):
            fill = m["o"][e] + p.slip * abs(m["o"][e])
            risk = t["dist"] * abs(fill)
            out[i, n] = simulate(m, int(e), fill, fill - risk, fill + p.rr * risk, p, t["side"])["r"]
    return out


def main():
    jobs = [(d, x.split()[0]) for lst, d in zip(sys.argv[2::2], sys.argv[3::2]) for x in open(lst) if x.strip() and x[0] != "#"]
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as ex:
        R = list(ex.map(work, jobs, chunksize=2))
        pool = {k: apply_limits([t for r in R for t in r[k] if judged(t)], MAX_OPEN) for k in R[0]}
        ctl = {}
        for r in RULES:
            by = {}
            for t in pool[r, "full costs"]:
                by.setdefault((t["folder"], t["coin"]), []).append(t)
            ctl[r] = np.hstack(list(ex.map(control, [(*c, v, 7000 + i, r) for i, (c, v) in enumerate(by.items())], chunksize=4))).mean(axis=1)
    print("coins", len(jobs), "documented coins present", len(TUNED & {c for _, c in jobs}))
    print("-- claim check: documented coins from 2022-09, one position per coin, no other limit")
    for r in RULES:
        for c in COSTS:
            print(f"{r:10s} {c:23s}", E.fmt(summary(apply_limits([t for x in R for t in x[r, c] if not judged(t)], 999))))
    print("-- judged trades")
    for r in RULES:
        for c in COSTS:
            print(f"{r:10s} {c:23s}", E.fmt(summary(pool[r, c])))
    for r in RULES:
        T = pool[r, "full costs"]
        sub = lambda f: summary([t for t in T if f(t)])
        per = pd.Series([t["r"] for t in T]).groupby([t["coin"] for t in T]).sum().sort_values(ascending=False)
        q = {"before 2022-09": sub(lambda t: t["t_in"] < MID), "after 2022-09": sub(lambda t: t["t_in"] >= MID), "long": sub(lambda t: t["side"] > 0), "short": sub(lambda t: t["side"] < 0),
             "w/o top 5": sub(lambda t: t["coin"] not in set(per.index[:5])), "vol >= 10M": sub(lambda t: t["qv"] >= 1e7)}
        print(f"\n== {r}")
        for n, s in q.items():
            print(f"{n:15s}", E.fmt(s))
        s, b, p95 = summary(T), E.boot(T), np.quantile(ctl[r], .95)
        print(f"bootstrap 1st pct {np.quantile(b, .01):+.3f}, 5-95% {np.quantile(b, .05):+.3f}..{np.quantile(b, .95):+.3f}, share <= 0 {(b <= 0).mean():.3f}; random median {np.median(ctl[r]):+.3f}, p95 {p95:+.3f}")
        pos = lambda *n: all(q[i]["avg"] > 0 for i in n)
        for n, v in {">=200 trades": s["n"] >= 200, "bootstrap 99% > 0": np.quantile(b, .01) > 0, "PF >= 1.15": s["pf"] >= 1.15, "max DD < 25%": s["dd"] > -25,
                     "both periods > 0": pos("before 2022-09", "after 2022-09"), "long and short > 0": pos("long", "short"), "without top 5 > 0": pos("w/o top 5"), "beats random p95": s["avg"] > p95}.items():
            print("PASS" if v else "FAIL", n)
        print("exits", pd.Series([t["why"] for t in T]).value_counts().to_dict(), "median stop %", round(100 * np.median([t["dist"] for t in T]), 2), "cost R/trade", round(np.mean([t["gross"] - t["r"] for t in T]), 3))
        print(pd.Series([t["r"] for t in T]).groupby([m[:4] for m in E.months(T)]).agg(["count", "mean"]).round(2).T.to_string())
    json.dump({r: pool[r, "full costs"] for r in RULES}, open(sys.argv[1], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
