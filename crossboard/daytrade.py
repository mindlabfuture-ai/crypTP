"""Day-trade tab for crossboard: 1H 'break + RSI extreme + confirmation', traded WITH the break (momentum).

Rule (long; short is the mirror): a 1H close above the prior 7-day high within the last 6 candles; RSI(14) above 70 on 1H and 4H
and above 65 on the previous closed daily candle; at least 2 of 3 on 1H: MACD histogram rising, KDJ J above 90, a close above the
upper Bollinger band (20, 2) within the last 3 candles. Entry next 1H open, stop 1.0 ATR(14), target 3R, closed after 48 candles.
Backtest (25 tokens, ~3 years, 0.06% round-trip fee): +0.17R per trade (1,470 trades), +0.12R with 0.05% slippage per side,
+0.07R with 0.1%. Fading the extreme lost in every variant. Screening and paper-trading aid only; no orders are placed.
Logic mirrors grade1-strategy/daytrade/bt_break_confirm.py (checked on history: 2 of 435 bars differ, from indicator warm-up)."""
import json, os, threading, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd

BASE = "https://contract.mexc.com/api/v1/contract"
N_DAYS, REC, RSI_HI, RSI_LO, SM, RR, CAP, NEED, FEE = 7, 6, 70, 30, 1.0, 3, 48, 2, 0.0006
BARS = 1500; HIST = 72  # candles of history in which past signals are re-derived and paper-settled
TOP = int(os.getenv("DAY_TOP", "60")); MINVOL = float(os.getenv("DAY_MINVOL", "5000000"))
ALERT = os.getenv("ALERT_DAY", "1") != "0"
STATE = {"rows": [], "recent": [], "updated": None, "scanned": 0, "error": None, "scanning": False}
SEEN = set(); FIRST = True

def rsi(c, n=14):
    d = c.diff(); u = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); w = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + u / w)

def macdh(c):
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean(); return m - m.ewm(span=9, adjust=False).mean()

def kdj_j(h, l, c, n=9):
    ll, hh = l.rolling(n).min(), h.rolling(n).max(); rs = (c - ll) / (hh - ll).replace(0, np.nan) * 100
    k = rs.ewm(alpha=1 / 3, adjust=False).mean(); d = k.ewm(alpha=1 / 3, adjust=False).mean(); return 3 * k - 2 * d

def boll(c, n=20):
    m = c.rolling(n).mean(); s = c.rolling(n).std(); return m + 2 * s, m - 2 * s

def compute(raw):
    """raw: columns t,o,h,l,c (closed 1H candles). Returns df with indicators and boolean arrays sigL, sigS."""
    df = raw.copy(); df.index = pd.to_datetime(df.t, unit="s"); c, h, l = df.c, df.h, df.l
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1); df["atr"] = tr.ewm(span=14, adjust=False).mean()
    df["rsi1"] = rsi(c); up, lo = boll(c); df["bu"] = (c > up).astype(float); df["bl"] = (c < lo).astype(float)
    mh = macdh(c); df["mh_up"] = mh > mh.shift(); df["mh_dn"] = mh < mh.shift(); df["j"] = kdj_j(h, l, c)
    d4 = df.resample("4h", label="left", closed="left").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()
    r4 = rsi(d4.c); r4.index = r4.index + pd.Timedelta("4h"); df["rsi4"] = r4.reindex(df.index, method="ffill")
    df["rsi1d"] = rsi(c.resample("1D").last().dropna()).shift().reindex(df.index, method="ffill")
    hi = h.shift().rolling(N_DAYS * 24).max(); lw = l.shift().rolling(N_DAYS * 24).min()
    df["brk_hi"] = (c > hi).astype(float); df["brk_lo"] = (c < lw).astype(float)
    df["recH"] = df.brk_hi.rolling(REC).max() > 0; df["recL"] = df.brk_lo.rolling(REC).max() > 0
    df["ob"] = (df.rsi1 > RSI_HI) & (df.rsi4 > RSI_HI) & (df.rsi1d > RSI_HI - 5)
    df["os"] = (df.rsi1 < RSI_LO) & (df.rsi4 < RSI_LO) & (df.rsi1d < RSI_LO + 5)
    df["confL"] = df.mh_up.astype(int) + (df.j > 90).astype(int) + df.bu.rolling(3).max().fillna(0).astype(int)
    df["confS"] = df.mh_dn.astype(int) + (df.j < 10).astype(int) + df.bl.rolling(3).max().fillna(0).astype(int)
    sigL = (df.recH & df.ob & (df.confL >= NEED)).values; sigS = (df.recL & df.os & (df.confS >= NEED)).values
    both = sigL & sigS; return df, sigL & ~both, sigS & ~both

def settle(df, i, side):
    """Paper outcome of a signal on closed candle i: entry next open, stop SM*ATR, target RR, 48 candles. None while still open."""
    n = len(df)
    if i + 1 >= n: return dict(status="pending", entry=None)
    e = float(df.o.iloc[i + 1]); r = SM * float(df.atr.iloc[i]); stop = e - side * r; tgt = e + side * RR * r
    for k in range(i + 1, min(i + 1 + CAP, n)):
        lo, hi = float(df.l.iloc[k]), float(df.h.iloc[k])
        if (lo <= stop) if side == 1 else (hi >= stop): x = stop; break
        if (hi >= tgt) if side == 1 else (lo <= tgt): x = tgt; break
    else:
        if n - 1 < i + CAP: return dict(status="open", entry=e, stop=stop, target=tgt, hours_open=n - 1 - i, end=n)
        x = float(df.c.iloc[i + CAP]); k = i + CAP
    return dict(status="closed", entry=e, stop=stop, target=tgt, r=round((side * (x - e) - FEE * e) / r, 2), end=k)

def analyze(sym, vol, raw):
    df, sL, sS = compute(raw); n = len(df); i = n - 1; px_ = float(df.c.iloc[i]); a = float(df.atr.iloc[i])
    taken = {}; busy = -1  # one position per token, as in the backtest: skip signals while an earlier paper trade is open
    for k in range(max(250, n - HIST - CAP), n):
        if (sL[k] or sS[k]) and k > busy:
            side = 1 if sL[k] else -1; taken[k] = (side, settle(df, k, side)); busy = taken[k][1].get("end", n)
    sig = None if i not in taken else "long" if taken[i][0] == 1 else "short"
    # setup: a recent break and extreme RSI on all three frames, but not enough confirmations yet
    watch = None
    if not sig:
        if df.recH.iloc[i] and df.ob.iloc[i]: watch = "long"
        elif df.recL.iloc[i] and df.os.iloc[i]: watch = "short"
    row = dict(bar_t=int(df.t.iloc[i]), symbol=sym.replace("_USDT", ""), price=px_, vol24_m=round(vol / 1e6, 1),
               rsi_1h=round(float(df.rsi1.iloc[i]), 1), rsi_4h=round(float(df.rsi4.iloc[i]), 1), rsi_1d=round(float(df.rsi1d.iloc[i]), 1),
               signal=sig, watch=watch, atr_pct=round(a / px_ * 100, 2), j=round(float(df.j.iloc[i]), 1),
               conf=int(df.confL.iloc[i] if (sig == "long" or watch == "long" or df.rsi1.iloc[i] >= 50) else df.confS.iloc[i]),
               stop=None, target=None, risk_pct=None)
    if sig:
        d = 1 if sig == "long" else -1; row.update(stop=px_ - d * SM * a, target=px_ + d * RR * SM * a, risk_pct=round(SM * a / px_ * 100, 2))
    recent = [dict(symbol=row["symbol"], side="long" if side == 1 else "short", signal_t=int(df.t.iloc[k]) + 3600,
                   **{x: y for x, y in o.items() if x != "end"}) for k, (side, o) in taken.items() if k >= n - HIST]
    return row, recent

def klines(get, sym):
    now = int(time.time()); d = get(f"{BASE}/kline/{sym}?interval=Min60&start={now - BARS * 3600}&end={now}")
    df = pd.DataFrame({"t": d["time"], "o": d["open"], "h": d["high"], "l": d["low"], "c": d["close"]}).drop_duplicates("t").sort_values("t")
    return df[df.t + 3600 <= now].reset_index(drop=True)

def px(v): return f"{v:.4g}" if v < 1 else f"{v:,.2f}" if v >= 100 else f"{v:.4f}"

def alerts(rows, tg):
    global FIRST
    new = [r for r in rows if r["signal"] and ("day", r["symbol"], r["signal"], r["bar_t"]) not in SEEN]
    for r in rows:
        if r["signal"]: SEEN.add(("day", r["symbol"], r["signal"], r["bar_t"]))
    if FIRST: FIRST = False; return
    for r in new:
        if not ALERT: continue
        tg(f"DAY-TRADE {r['signal'].upper()} {r['symbol']} (1H close)\nBreak of the 7-day {'high' if r['signal'] == 'long' else 'low'} with RSI {r['rsi_1h']}/{r['rsi_4h']}/{r['rsi_1d']} (1H/4H/1D)\n"
           f"Price {px(r['price'])}\nStop {px(r['stop'])} ({r['risk_pct']}% away)\nTarget 3R {px(r['target'])}. Close after 48h.\nEnter at the next 1H open. Check the chart first.\n"
           f"https://www.tradingview.com/chart/?symbol=MEXC:{r['symbol']}USDT.P")
        time.sleep(0.4)

def scan(get, tg, exclude=()):
    STATE["scanning"] = True
    try:
        tk = [x for x in get(f"{BASE}/ticker") if x["symbol"].endswith("_USDT") and x.get("amount24", 0) >= MINVOL]
        tk = [x for x in tk if not x["symbol"][:-5].endswith("STOCK") and x["symbol"][:-5] not in exclude]
        tk.sort(key=lambda x: -x["amount24"]); tk = tk[:TOP]; rows, recent = [], []
        for x in tk:
            try: raw = klines(get, x["symbol"])
            except Exception: continue
            time.sleep(0.12)
            if len(raw) >= 700:
                r, rc = analyze(x["symbol"], x["amount24"], raw); rows.append(r); recent += rc
        recent.sort(key=lambda r: -r["signal_t"]); alerts(rows, tg)
        STATE.update(rows=rows, recent=recent, scanned=len(tk), updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), error=None)
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["scanning"] = False

def start(get, tg, every_s, exclude=()):
    def loop():
        while True:
            scan(get, tg, exclude); time.sleep(every_s)
    threading.Thread(target=loop, daemon=True).start()
