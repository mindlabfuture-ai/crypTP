import numpy as np
import pandas as pd
import pytest

from cryptp.grade1 import G1Params, apply_limits, arrays, coin_trades, find_bos, simulate, split_exit, split_holes, swings, variant

FREE = dict(fee=0.0, slip=0.0, funding=0.0, min_stop=0.0, max_stop=10.0)


def agg(m):
    g = m.groupby(m["ts"].dt.floor("4h"))
    return pd.DataFrame(dict(open=g["open"].first(), high=g["high"].max(), low=g["low"].min(), close=g["close"].last(), volume=g["close"].count() * 1.0)).rename_axis("ts").reset_index()


def walk(n=200000, seed=1):
    rng = np.random.default_rng(seed)
    c = 5000 + np.cumsum(rng.normal(0, 1, n) * np.repeat(rng.choice([.5, 1, 2.5], n // 100), 100))
    o = np.r_[5000, c[:-1]]
    return pd.DataFrame(dict(ts=pd.date_range("2022-01-01", periods=n, freq="15min", tz="UTC"), open=o,
                             high=np.maximum(o, c) + rng.random(n), low=np.minimum(o, c) - rng.random(n), close=c))


def path(points):
    """15m candles through 4H closes: each 4H bar moves in a straight line to the next point."""
    x = np.concatenate([np.linspace(a, b, 17)[1:] for a, b in zip(points, points[1:])])
    o = np.r_[points[0], x[:-1]]
    return pd.DataFrame(dict(ts=pd.date_range("2022-01-01", periods=len(x), freq="15min", tz="UTC"), open=o,
                             high=np.maximum(o, x), low=np.minimum(o, x), close=x))


#  swing high 110, origin 90, impulse 90->98->106->114 (BOS), small pullback low 118 (IDM), high 130, return to the gap
UP = [94, 96, 98, 100, 102, 104, 106, 108, 110, 107, 104, 101, 98, 94, 90, 98, 106, 114, 122, 126, 121, 118, 122, 127, 130]
SETUP = UP + [122, 114, 107, 102, 97, 100, 103]


def test_swing_and_bos():
    a = arrays(agg(path(SETUP)), 1)
    assert 7 in swings(a["h"], 5)
    assert find_bos(a, 5)[0] == (16, 7)                       # the bar closing at 114 is the first close above 110


def one(points, **kw):
    m = path(points)
    return coin_trades(agg(m), m, variant(**{**FREE, **kw}), sides=(1,))


def test_hand_built_long():
    tr, f = one(SETUP + [115, 125, 135, 140], entry="touch")
    # origin bar 94->90; gap = low of 98->106 (98) over high of 94->90 (94): top 98
    assert len(tr) == 1 and f["idm"] == 1 and f["discount"] == 1
    t = tr[0]
    assert t["fill"] == pytest.approx(98) and t["stop"] < 90
    assert t["why"] == "target" and t["r"] == pytest.approx(2.0)
    assert t["t_touch"] >= t["t_bos"]


def test_confirmation_enters_after_the_touch_and_below_mid():
    tr, _ = one(SETUP + [115, 125, 135, 140])
    assert all(t["t_in"] > t["t_touch"] and t["fill"] <= 110 for t in tr)


def test_no_inducement_no_trade():
    pts = [94, 96, 98, 100, 102, 104, 106, 108, 110, 107, 104, 101, 98, 94, 90, 98, 106, 114, 122, 130, 122, 114, 106, 97, 100, 103, 115, 130]
    assert not one(pts, entry="touch")[0]
    assert len(one(pts, entry="touch", use_idm=False)[0]) == 1


def test_premium_gap_rejected():
    # low peak (116): the 50% line is 103, below the highest gap's top (106)
    tr, f = one(SETUP[:17] + [116, 112, 105, 100, 103, 115], entry="touch", gap="highest", use_idm=False)
    assert f["touched"] >= 1 and f["discount"] == 0 and not tr


def bars(rows):
    o, h, l, c = map(np.array, zip(*rows))
    return dict(t=np.arange(len(rows)) * 900, o=o * 1., h=h * 1., l=l * 1., c=c * 1.)


def test_exits_costs_and_funding():
    p = G1Params(**FREE)
    assert simulate(bars([(100, 130, 80, 100)]), 0, 100, 90, 120, p, 1)["r"] == -1             # both hit: stop first
    assert simulate(bars([(100, 101, 99, 100), (85, 86, 84, 85)]), 0, 100, 90, 120, p, 1)["r"] == -1.5   # gap through the stop
    assert simulate(bars([(100, 121, 99, 120)]), 0, 100, 90, 120, p, 1)["r"] == 2
    assert simulate(bars([(100, 121, 99, 100), (100, 101, 89, 90)]), 0, 100, 90, 120, p, 1, intrabar=True)["why"] == "stop"
    m = bars([(100, 101, 99, 100)] * 40 + [(100, 121, 99, 120)])                             # 10h: crosses one 8h boundary
    q = simulate(m, 0, 100, 90, 120, variant(slip=0.0), 1)
    assert q["r"] == pytest.approx(2 - (0.00055 * 220 + 0.0001 * 100) / 10)


@pytest.mark.parametrize("entry", ["confirm", "touch"])
def test_mirror(entry):
    m = walk()
    r = m.assign(open=10000 - m["open"], high=10000 - m["low"], low=10000 - m["high"], close=10000 - m["close"])
    p = variant(**FREE, entry=entry)
    a, b = coin_trades(agg(m), m, p)[0], coin_trades(agg(r), r, p)[0]
    key = lambda t, s: (t["t_in"], t["side"] * s, round(t["gross"], 6))
    assert len(a) > 10 and {x["side"] for x in a} == {1, -1}
    assert sorted(key(t, 1) for t in a) == sorted(key(t, -1) for t in b)


@pytest.mark.parametrize("entry", ["confirm", "touch"])
@pytest.mark.parametrize("cut", [100000, 135008, 177777])
def test_prefix_no_lookahead(cut, entry):
    m = walk(seed=3)
    s = m.iloc[:cut]
    h = agg(s)
    if cut % 16:
        h = h.iloc[:-1]                                       # closed 4H candles only
    p = variant(**FREE, entry=entry)
    t_end = int(s["ts"].iloc[-1].timestamp()) + 900
    full = [t for t in coin_trades(agg(m), m, p)[0] if t["t_out"] < t_end]
    part = [t for t in coin_trades(h, s, p)[0] if t["t_out"] < t_end]
    pick = lambda ts: [(t["t_in"], t["side"], t["fill"], t["stop"], t["r"], t["ema_near"]) for t in ts]
    assert len(full) > 3 and pick(full) == pick(part)


def test_limits():
    mk = lambda c, a, b: dict(coin=c, side=1, t_in=a, t_out=b)
    got = apply_limits([mk("A", 0, 10), mk("A", 5, 8), mk("B", 1, 10), mk("C", 2, 10), mk("D", 3, 9), mk("D", 10, 12)])
    assert [(t["coin"], t["t_in"]) for t in got] == [("A", 0), ("B", 1), ("C", 2), ("D", 10)]


def test_ema_and_volume_filters_are_causal_subsets():
    m = walk(seed=5)
    h = agg(m)
    h["volume"] = np.where(np.arange(len(h)) % 2000 < 1000, 10.0, 1.0)
    base = coin_trades(h, m, variant(**FREE, entry="touch"))[0]
    both = variant(**FREE, entry="touch", need_ema=True, min_quote_vol=150000.0)
    got = coin_trades(h, m, both)[0]
    assert 0 < len(got) < len(base)
    assert [t["t_in"] for t in got] == [t["t_in"] for t in base if t["ema_near"] and t["qv"] >= 150000]
    for t in got[:5]:                                        # recompute both filters from closed candles only
        c = h[h["ts"] + pd.Timedelta("4h") <= pd.Timestamp(t["t_touch"], unit="s", tz="UTC")]
        assert t["qv"] == pytest.approx((c["close"] * c["volume"]).tail(180).sum() / 30)
    cut = m["ts"].iloc[120000].floor("4h")
    part = coin_trades(h[h["ts"] < cut], m[m["ts"] < cut], both)[0]
    end = cut.timestamp()
    pick = lambda ts: [(t["t_in"], t["r"], t["qv"]) for t in ts if t["t_out"] < end]
    assert pick(part) == pick(got) and pick(got)


def test_split_holes():
    m = walk(n=20000)
    h = agg(m)
    m2 = m.drop(index=range(8000, 8400))                     # just over 4 days
    segs = split_holes(h, m2)
    assert len(segs) == 2 and segs[0][1]["ts"].iloc[-1] < segs[1][1]["ts"].iloc[0]
    for a, b in segs:
        assert a["ts"].iloc[0] >= b["ts"].iloc[0] and a["ts"].iloc[-1] + pd.Timedelta("4h") <= b["ts"].iloc[-1] + pd.Timedelta("15min")
    assert len(split_holes(h, m.drop(index=range(8000, 8100)))) == 1


V2 = dict(entry="touch", strong_body=1.0, order_block=True)


def test_v2_filters_match_a_direct_recount():
    from cryptp.indicators import atr
    m = walk(seed=9)
    h = agg(m)
    base = coin_trades(h, m, variant(**FREE, entry="touch"))[0]
    got = coin_trades(h, m, variant(**FREE, **V2))[0]
    x = h.assign(atr=atr(h), s=h["ts"].astype("int64") // pd.Timedelta(1, "s").value if h["ts"].dt.unit == "ns" else pd.DatetimeIndex(h["ts"]).as_unit("s").asi8).set_index("s")
    def ok(t):                                               # t_gap is the last of the three gap candles
        mid, ob = x.loc[t["t_gap"] - 4 * 3600], x.loc[t["t_gap"] - 8 * 3600]
        return t["side"] * (mid["close"] - mid["open"]) >= mid["atr"] and t["side"] * (ob["close"] - ob["open"]) < 0
    want = [(t["t_in"], t["side"], t["r"]) for t in base if ok(t)]
    assert 0 < len(want) < len(base) and [(t["t_in"], t["side"], t["r"]) for t in got] == want


def test_v2_mirror_and_prefix():
    m, p = walk(seed=9), variant(**FREE, **V2)
    r = m.assign(open=10000 - m["open"], high=10000 - m["low"], low=10000 - m["high"], close=10000 - m["close"])
    a, b = coin_trades(agg(m), m, p)[0], coin_trades(agg(r), r, p)[0]
    key = lambda t, s: (t["t_in"], t["side"] * s, round(t["gross"], 6))
    assert a and sorted(key(t, 1) for t in a) == sorted(key(t, -1) for t in b)
    cut = m["ts"].iloc[150000].floor("4h")
    s, end = m[m["ts"] < cut], cut.timestamp()
    pick = lambda ts: [(t["t_in"], t["side"], t["r"]) for t in ts if t["t_out"] < end]
    assert pick(a) and pick(coin_trades(agg(s), s, p)[0]) == pick(a)


def test_split_exit():
    m = bars([(100, 101, 99, 100), (100, 131, 99, 130), (130, 130, 89, 90)])
    mk = lambda rr: dict(t_in=0, side=1, fill=100, stop=90, **simulate(m, 0, 100, 90, 100 + rr * 10, variant(**FREE), 1))
    t = split_exit([mk(3)], [mk(5)])[0]                      # half reaches +3R, half returns to the stop
    assert t["why"] == "target+stop" and t["r"] == pytest.approx(1.0) and t["t_out"] == mk(5)["t_out"] > mk(3)["t_out"]
    w = walk(seed=9)
    a, b = (coin_trades(agg(w), w, variant(**FREE, entry="touch", rr=k))[0] for k in (3.0, 5.0))
    assert len(split_exit(a, b)) == len(a) > 10


def test_kiss_state_counts_separate_kisses_and_resets_on_a_break_up():
    from cryptp.grade1 import kiss_state
    e, A = np.full(12, 100.0), np.ones(12)
    #      away  kiss  touch again(not away)  away  kiss  away | one close below: not a reset | away | two closes below: reset | away
    h = [102, 101, 100.5, 102, 101, 102, 101, 102, 100, 100, 102, 101]
    l = [101, 99, 99, 101, 99, 101, 98, 101, 98, 98, 101, 99]
    c = [101.5, 100.5, 100.2, 101.5, 100.5, 101.5, 99, 101.5, 99, 99, 101.5, 100.5]
    out = kiss_state(dict(h=np.array(h, float), l=np.array(l, float), c=np.array(c, float)), e, A)
    touch = [1, 2, 4, 6, 8, 11]                              # only bars that reach the EMA are ever used
    assert out[touch].tolist() == [0, 0, 1, 2, 2, 0]


KISS = [dict(kiss="wick"), dict(kiss="stack"), dict(kiss="wick", kiss_only=True), dict(kiss="wick", kiss_only=True, kiss_levels=True), dict(kiss="wick", kiss_exit=True)]


@pytest.mark.parametrize("kw", KISS)
def test_kiss_mirror_and_prefix(kw):
    p, n = variant(**FREE, **kw), 0
    for seed in (9, 11, 12):
        m = walk(seed=seed)
        r = m.assign(open=10000 - m["open"], high=10000 - m["low"], low=10000 - m["high"], close=10000 - m["close"])
        h = agg(m)
        a, b = coin_trades(h, m, p)[0], coin_trades(agg(r), r, p)[0]
        key = lambda t, s: (t["t_in"], t["side"] * s, round(t["gross"], 6))
        assert sorted(key(t, 1) for t in a) == sorted(key(t, -1) for t in b)
        for q in (90001, 150000):
            cut = m["ts"].iloc[q].floor("4h")
            s, end = m[m["ts"] < cut], cut.timestamp()
            pick = lambda ts: [(t["t_in"], t["side"], t["stop"], t["r"]) for t in ts if t["t_out"] < end]
            assert pick(coin_trades(agg(s), s, p)[0]) == pick(a)
        n += len(a)
    assert n >= 3


def test_kiss_trades_meet_the_rule_on_closed_candles():
    n = 0
    for seed in range(9, 15):
        m = walk(seed=seed)
        h = agg(m)
        e = h["close"].ewm(span=50, adjust=False).mean()
        close_t = (h["ts"] + pd.Timedelta("4h")).map(lambda x: x.timestamp())
        base = {(t["t_bos"], t["side"]): t for t in coin_trades(h, m, variant(**FREE))[0]}
        for t in coin_trades(h, m, variant(**FREE, kiss="wick"))[0]:
            n += 1
            b = base.get((t["t_bos"], t["side"]))
            assert b is None or (t["t_in"] >= b["t_in"] and t["t_touch"] == b["t_touch"])
            w = (close_t > t["t_touch"]) & (close_t <= t["t_in"])
            d = t["side"]
            wick = (h["low"] <= e) if d > 0 else (h["high"] >= e)
            assert (d * (h["close"] - e)[w] >= 0).all() and wick[w].any()
    assert n >= 5
