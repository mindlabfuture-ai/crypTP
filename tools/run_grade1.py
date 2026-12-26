"""Frozen Grade 1 run (docs/GRADE1_PREREG.md). usage: python tools/run_grade1.py DATADIR [OUT.json]"""
import json, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cryptp.grade1 import G1Params, apply_limits, arrays, coin_trades, find_bos, simulate, summary, variant

COINS = ["BTC", "ETH", "BNB", "XRP", "ADA", "SOL"]
VARIANTS = {
    "main": {}, "zero costs": dict(fee=0.0, slip=0.0, funding=0.0),
    "limit on touch": dict(entry="touch"), "limit on touch, zero costs": dict(entry="touch", fee=0.0, slip=0.0, funding=0.0),
    "no inducement": dict(use_idm=False), "no discount": dict(use_discount=False), "highest gap": dict(gap="highest"),
    "opposite-liquidity target": dict(target="liquidity"),
}
KEEP = ("open", "high", "low", "close")


def load(folder, coin):
    r = [pd.read_csv(f"{folder}/{coin}USDT_{tf}.csv") for tf in ("4h", "15m")]
    for d in r:
        d["ts"] = pd.to_datetime(d["ts"], format="ISO8601", utc=True)
    return r[0], r[1]


def order_blocks(h4):
    """Author-style count on 4H: last opposite candle of each BOS leg, first return, stop at its far edge, 1:2, no costs."""
    win = loss = 0
    for d in (1, -1):
        a = arrays(h4, d)
        for j, sw in find_bos(a, 5):
            org = sw + int(np.argmin(a["l"][sw: j + 1]))
            red = [i for i in range(sw, org + 1) if a["c"][i] < a["o"][i]]
            if not red:
                continue
            hi, lo = a["h"][red[-1]], a["l"][red[-1]]
            hit = np.flatnonzero(a["l"][j + 1:] <= hi)
            if not len(hit) or hi <= lo:
                continue
            e = j + 1 + int(hit[0])
            for x in range(e, len(a["c"])):
                if a["l"][x] <= lo:
                    loss += 1
                    break
                if x > e and a["h"][x] >= hi + 2 * (hi - lo):
                    win += 1
                    break
    return win, loss


def work(job):
    folder, coin = job
    h4, m15 = load(folder, coin)
    res = {}
    for name, kw in VARIANTS.items():
        t, f = coin_trades(h4, m15, variant(**kw))
        res[name] = ([dict(x, coin=coin) for x in t], f)
    # prefix test on the real data at three cuts
    ok, p = True, G1Params()
    for q in (0.3, 0.55, 0.8):
        cut = m15["ts"].iloc[int(len(m15) * q)].floor("4h")
        part = coin_trades(h4[h4["ts"] < cut], m15[m15["ts"] < cut], p)[0]
        end = int(cut.timestamp())
        pick = lambda ts: [(x["t_in"], x["side"], x["fill"], x["stop"], x["r"]) for x in ts if x["t_out"] < end]
        ok &= pick(part) == pick(res["main"][0])
    return coin, res, ok, order_blocks(h4), (h4["ts"].iloc[0], h4["ts"].iloc[-1])


def control(job):
    """200 random-entry runs for one coin: same side, month, stop distance, target and costs."""
    folder, coin, trades, seed = job
    _, m15 = load(folder, coin)
    p, rng = G1Params(), np.random.default_rng(seed)
    fr = {d: arrays(m15, d) for d in (1, -1)}
    mon = (m15["ts"].dt.year * 12 + m15["ts"].dt.month).to_numpy()
    out = np.zeros((200, len(trades)))
    for n, t in enumerate(trades):
        m = fr[t["side"]]
        w = np.flatnonzero(mon == mon[t["e"]])
        for i, e in enumerate(rng.choice(w, 200)):
            fill = m["o"][e] + p.slip * abs(m["o"][e])
            stop = fill - t["dist"] * abs(fill)
            out[i, n] = simulate(m, int(e), fill, stop, fill + p.rr * (fill - stop), p, t["side"])["r"]
    return out


def fmt(s):
    return f"{s['n']:5d}  win {s['win']:5.1f}%  avg {s['avg']:+.3f}R (SE {s['se']:.3f})  PF {s['pf']:.2f}  net {s['net']:+7.1f}%  DD {s['dd']:6.1f}%"


def main():
    folder = sys.argv[1]
    with ProcessPoolExecutor(4) as ex:
        R = list(ex.map(work, [(folder, c) for c in COINS]))
        pools = {v: apply_limits([t for _, res, *_ in R for t in res[v][0]]) for v in VARIANTS}
        main_t = pools["main"]
        by = {c: [t for t in main_t if t["coin"] == c] for c in COINS}
        ctl = np.hstack(list(ex.map(control, [(folder, c, by[c], 100 + i) for i, c in enumerate(COINS) if by[c]]))).mean(axis=1)
    S = summary(main_t)
    print("MAIN     ", fmt(S))
    lo, hi = min(x[4][0] for x in R), max(x[4][1] for x in R)
    mid = (lo + (hi - lo) / 2).timestamp()
    halves = [summary([t for t in main_t if (t["t_in"] >= mid) == b]) for b in (False, True)]
    coins = {c: summary(by[c]) for c in COINS}
    exb = summary([t for t in main_t if t["coin"] != "BTC"])
    for n, s in [("half 1", halves[0]), ("half 2", halves[1]), ("ex-BTC", exb), *coins.items(),
                 ("long", summary([t for t in main_t if t["side"] > 0])), ("short", summary([t for t in main_t if t["side"] < 0])),
                 ("EMA near", summary([t for t in main_t if t["ema_near"]])), ("EMA far", summary([t for t in main_t if not t["ema_near"]]))]:
        print(f"{n:9s}", fmt(s))
    m = pd.to_datetime([t["t_in"] for t in main_t], unit="s").strftime("%Y-%m")
    g = pd.DataFrame(dict(m=m, r=[t["r"] for t in main_t])).groupby("m")["r"].agg(["sum", "count"]).to_numpy()
    ix = np.random.default_rng(7).integers(0, len(g), (10000, len(g)))
    boot = g[ix, 0].sum(1) / g[ix, 1].sum(1)
    b01, p95 = np.quantile(boot, 0.01), np.quantile(ctl, 0.95)
    print(f"bootstrap: 1st pct {b01:+.3f}, 5-95% {np.quantile(boot, .05):+.3f}..{np.quantile(boot, .95):+.3f}; share <= 0: {(boot <= 0).mean():.3f}")
    print(f"random entries: median {np.median(ctl):+.3f}, p95 {p95:+.3f}")
    print("exits", pd.Series([t["why"] for t in main_t]).value_counts().to_dict(), "median stop %", round(100 * np.median([t["dist"] for t in main_t]), 2),
          "cost R/trade", round(np.mean([t["gross"] - t["r"] for t in main_t]), 3))
    crit = {">=200 trades": S["n"] >= 200, "bootstrap 99% > 0": b01 > 0, "PF >= 1.15": S["pf"] >= 1.15, "max DD < 25%": S["dd"] > -25,
            "both halves > 0": all(h["avg"] > 0 for h in halves), ">=4 coins > 0": sum(c["avg"] > 0 for c in coins.values()) >= 4,
            "ex-BTC > 0": exb["avg"] > 0, "beats random p95": S["avg"] > p95, "prefix test": all(x[2] for x in R)}
    for k, v in crit.items():
        print("PASS" if v else "FAIL", k)
    print("\nVARIANTS")
    for v in VARIANTS:
        print(f"{v:28s}", fmt(summary(pools[v])))
    for v in ("main", "limit on touch"):
        print("funnel", v, {k: sum(x[1][v][1][k] for x in R) for k in R[0][1][v][1]})
    w, l = R[0][3]
    print(f"BTC order blocks, first return: {w}/{w + l} = {100 * w / (w + l):.1f}% (author: 200/555 = 36.0%)")
    if len(sys.argv) > 2:
        json.dump(main_t, open(sys.argv[2], "w"), default=lambda x: x.item())


if __name__ == "__main__":
    main()
