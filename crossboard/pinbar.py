"""Golden pin bar SHORT tab for crossboard (universe: top PIN_TOP perps by volume plus the 25 backtest coins; coins outside the 25 are flagged untested): 4H bearish pin bar inside the 50-61.8% retrace zone of a down-trend, traded at the bar close.

Rule (short only; the long side lost in 2025-26 and is not shown): on a CLOSED 4H candle: EMA21 < EMA50 and close < EMA50; the bar's range is
>= 0.8 ATR(14), its upper wick >= 60% of the range, lower wick <= 20%, and it makes a new high vs the previous bar (a bearish pin bar); the last
confirmed down-swing (5-bar pivots, >= 2 ATR tall, no new low since) was retraced so the bar's high is inside the 50% to 61.8% zone (0.25 ATR
tolerance). Entry at the pin bar close, stop 0.1 ATR above its high, target 3R, closed after 42 candles (7 days), one position per coin.
Backtest (25 tokens, 2020 to Oct 2026, 360 trades, 0.06% round-trip fee): +0.19R per trade (profit factor 1.27), +0.14R with 0.05% slippage per side;
positive in 2020-22, 2023-24 and 2025-26. The strategy was picked from 162 variants and the short side after seeing results, so treat it as a paper-trade
candidate, not a proven edge. Logic mirrors video-strategy-4-pinbar/bt_pinbar.py (project files). Only the 25 coins were backtested; the rest of the universe uses the same rule with no backtest behind it. Screening aid only; no orders are placed."""
import os, threading, time
from datetime import datetime, timezone
import numpy as np, pandas as pd

BASE = "https://contract.mexc.com/api/v1/contract"
COINS = "ADA APT ARB ATOM AVAX BEAT BNB BTC DOGE DOT ETH GRASS HBAR INJ LINK LTC NEAR OP SEI SOL SUI TIA TRX WLD XRP".split()
K, TAIL, OPP, MINR, BUF, TOL, RR, CAP, FEE, STEP = 5, 0.60, 0.20, 0.8, 0.10, 0.25, 3, 42, 0.0006, 14400
BARS = 1500; HIST = 90        # candles of history in which past signals are re-derived and paper-settled (15 days)
TOP = int(os.getenv("PIN_TOP", "150")); MINVOL = float(os.getenv("PIN_MINVOL", "2000000"))   # universe: top perps by 24h volume (USDT), plus the 25 backtest coins
STATE = {"rows": [], "recent": [], "updated": None, "scanned": 0, "error": None, "scanning": False}
SEEN = set(); FIRST = True

def atr(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]; tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False).mean().values

def pivots(x, k, low):
    s = pd.Series(x); m = s.rolling(2 * k + 1, center=True).min() if low else s.rolling(2 * k + 1, center=True).max()
    return np.where((s == m).values & ~np.isnan(m.values))[0]

def compute(raw):
    """raw: columns t,o,h,l,c (closed 4H candles). Returns arrays: pin (bearish pin bar), gold (pin bar high in the 50-61.8% zone of the last down-swing),
    zone (the zone test alone, without the pin bar), trend (down-trend), plus atr and the swing used."""
    o, h, l, c = (raw[x].values.astype(float) for x in "ohlc"); n = len(c); a = atr(h, l, c)
    e21 = pd.Series(c).ewm(span=21, adjust=False).mean().values; e50 = pd.Series(c).ewm(span=50, adjust=False).mean().values
    rng = h - l; up_w = h - np.maximum(o, c); lo_w = np.minimum(o, c) - l
    with np.errstate(divide="ignore", invalid="ignore"):
        pin = (rng >= MINR * a) & (rng > 0) & (up_w / rng >= TAIL) & (lo_w / rng <= OPP) & (h > np.r_[-np.inf, h[:-1]])
    trend = (e21 < e50) & (c < e50); ph, pl = pivots(h, K, False), pivots(l, K, True)
    zone = np.zeros(n, bool); gold = np.zeros(n, bool)
    for i in range(60, n):
        if not trend[i]: continue
        ll_ = pl[pl <= i - K]
        if not len(ll_): continue
        j = ll_[-1]; hh = ph[ph < j]
        if not len(hh) or (j + 1 <= i and l[j + 1:i + 1].min() < l[j] - 1e-12): continue
        top = h[hh[-1]]; r = top - l[j]
        if r < 2 * a[i]: continue
        tol = TOL * a[i]; zone[i] = l[j] + 0.5 * r - tol <= h[i] <= l[j] + 0.618 * r + tol
    return dict(o=o, h=h, l=l, c=c, a=a, pin=pin, zone=zone, gold=pin & zone, trend=trend, t=raw.t.values)

def settle(d, i):
    """Paper outcome of a signal on closed candle i: short at its close, stop 0.1 ATR above its high, 3R target, 42 candles. None status while open."""
    n = len(d["c"]); e = float(d["c"][i]); stop = float(d["h"][i]) + BUF * float(d["a"][i]); r = stop - e
    if r <= 0 or r / e < 0.0005: return None
    tgt = e - RR * r
    for k in range(i + 1, min(i + 1 + CAP, n)):
        if d["h"][k] >= stop: x = stop; break
        if d["l"][k] <= tgt: x = tgt; break
    else:
        if n - 1 < i + CAP: return dict(status="open", entry=e, stop=stop, target=tgt, hours_open=(n - 1 - i) * 4, end=n)
        x = float(d["c"][i + CAP]); k = i + CAP
    return dict(status="closed", entry=e, stop=stop, target=tgt, r=round((e - x) / r - FEE * e / r, 2), end=k)

def analyze(sym, raw, vol=None):
    d = compute(raw); n = len(d["c"]); i = n - 1; px_ = float(d["c"][i]); a = float(d["a"][i]); taken = {}; busy = -1
    for k in range(max(60, n - HIST - CAP), n):     # one position per coin, as in the backtest: skip signals while an earlier paper trade is open
        if d["gold"][k] and k > busy:
            o = settle(d, k)
            if o: taken[k] = o; busy = o["end"]
    sig = i in taken; watch = bool(not sig and d["trend"][i] and d["zone"][i])   # price is in the retrace zone, no pin bar yet
    coin = sym.replace("_USDT", "")
    row = dict(bar_t=int(d["t"][i]), symbol=coin, tested=coin in COINS, vol24_m=None if vol is None else round(vol / 1e6, 1), price=px_, trend="down" if d["trend"][i] else "no", zone=bool(d["zone"][i]),
               signal="short" if sig else None, watch="short" if watch else None, atr_pct=round(a / px_ * 100, 2), stop=None, target=None, risk_pct=None)
    if sig: row.update(stop=taken[i]["stop"], target=taken[i]["target"], risk_pct=round((taken[i]["stop"] - px_) / px_ * 100, 2))
    recent = [dict(symbol=row["symbol"], tested=row["tested"], side="short", signal_t=int(d["t"][k]) + STEP, **{x: y for x, y in o.items() if x != "end"}) for k, o in taken.items() if k >= n - HIST]
    return row, recent

def klines(get, sym):
    now = int(time.time()); d = get(f"{BASE}/kline/{sym}?interval=Hour4&start={now - BARS * STEP}&end={now}")
    df = pd.DataFrame({"t": d["time"], "o": d["open"], "h": d["high"], "l": d["low"], "c": d["close"]}).drop_duplicates("t").sort_values("t")
    return df[df.t + STEP <= now].reset_index(drop=True)

def px(v): return f"{v:.4g}" if v < 1 else f"{v:,.2f}" if v >= 100 else f"{v:.4f}"

def universe(get, exclude=()):
    """[(symbol, 24h volume)]: the 25 backtest coins plus the top TOP USDT perps by volume (stock/commodity perps excluded)."""
    tk = [x for x in get(f"{BASE}/ticker") if x["symbol"].endswith("_USDT")]
    vol = {x["symbol"]: x.get("amount24", 0) for x in tk}
    top = [x for x in tk if x.get("amount24", 0) >= MINVOL and not x["symbol"][:-5].endswith("STOCK") and x["symbol"][:-5] not in exclude]
    top = [x["symbol"] for x in sorted(top, key=lambda x: -x["amount24"])[:TOP]]
    return [(s, vol.get(s, 0)) for s in dict.fromkeys([f"{c}_USDT" for c in COINS if f"{c}_USDT" in vol] + top)]

def alerts(rows, tg):
    global FIRST
    new = [r for r in rows if r["signal"] and ("pin", r["symbol"], r["bar_t"]) not in SEEN]
    for r in rows:
        if r["signal"]: SEEN.add(("pin", r["symbol"], r["bar_t"]))
    if FIRST: FIRST = False; return
    for r in new:
        tg(f"GOLDEN PIN BAR SHORT {r['symbol']} (4H close){'' if r['tested'] else ' - NOT in the backtest'}\nBearish pin bar in the 50-61.8% retrace zone of a down-trend\nEntry at the close {px(r['price'])}\n"
           f"Stop {px(r['stop'])} ({r['risk_pct']}% away)\nTarget 3R {px(r['target'])}. Close after 7 days.\nPaper-trade candidate only. Check the chart first.\n"
           f"https://www.tradingview.com/chart/?symbol=MEXC:{r['symbol']}USDT.P")
        time.sleep(0.4)

def scan(get, tg, exclude=()):
    STATE["scanning"] = True
    try:
        rows, recent = [], []
        uni = universe(get, exclude)
        for sym, vol in uni:
            try: raw = klines(get, sym)
            except Exception: continue
            time.sleep(0.12)
            if len(raw) >= 300: r, rc = analyze(sym, raw, vol); rows.append(r); recent += rc
        recent.sort(key=lambda r: -r["signal_t"]); alerts(rows, tg)
        STATE.update(rows=rows, recent=recent, scanned=len(uni), updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), error=None)
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["scanning"] = False

def start(get, tg, every_s, exclude=()):
    def loop():
        while True:
            scan(get, tg, exclude); time.sleep(every_s)
    threading.Thread(target=loop, daemon=True).start()
