"""Strategy AB tab for crossboard (4H, long and short; universe: top AB_TOP perps by volume, the same watchlist rule as the other tabs; the 25 backtest coins are marked).
Rule (cryptp/ab.py, vendored here as abcore.py): demand zone = candle of a confirmed 5/5 swing low with a bullish FVG within 3 bars; armed when a 4H close breaks above the last swing
high before that low ("need to break"); limit buy at the zone midpoint for 20 bars; stop below the zone low (0.1 ATR); target the nearest earlier swing high at least 2.5R away.
Shorts are the mirror (supply zone, break below the last swing low, limit sell, target the earlier swing low). Sizing hint: longs 2x when the current funding rate is negative (long-only rule). Backtest (25 coins, about one year, fees and slippage included): longs about +0.34R per trade at the midpoint limit
(+0.34R with negative funding vs +0.03R otherwise), shorts about +0.41R, 32-35% win rate, in-sample: a paper-trade candidate, not a proven edge. Screening aid only; no orders are placed."""
import os, threading, time
from datetime import datetime, timezone
import pandas as pd
import abcore

BASE = "https://contract.mexc.com/api/v1/contract"
COINS = "ADA APT ARB ATOM AVAX BEAT BNB BTC DOGE DOT ETH GRASS HBAR INJ LINK LTC NEAR OP SEI SOL SUI TIA TRX WLD XRP".split()
TOP = int(os.getenv("AB_TOP", "150")); MINVOL = float(os.getenv("AB_MINVOL", "2000000")); STEP = 14400; BARS = 600
STATE = {"rows": [], "updated": None, "scanned": 0, "error": None, "scanning": False}
SEEN = set(); FIRST = True

def klines(get, sym):
    now = int(time.time()); d = get(f"{BASE}/kline/{sym}?interval=Hour4&start={now - BARS * STEP}&end={now}")
    df = pd.DataFrame({"t": d["time"], "open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"]}).drop_duplicates("t").sort_values("t")
    df = df[df.t + STEP <= now].reset_index(drop=True); df["ts"] = pd.to_datetime(df.t, unit="s", utc=True)
    return df[["ts", "open", "high", "low", "close"]]

def analyze(sym, df, vol=None, params=None):
    """One row per live zone: an armed limit order (ORDER) or a zone waiting for the structure break (WAITING)."""
    coin = sym.replace("_USDT", ""); px_ = float(df["close"].iloc[-1]); rows = []
    zones = [z for side in (1, -1) for z in abcore.ab_zones(df, params, side)]
    for z in zones:
        if z.state == "armed" and z.target is None:
            continue
        rows.append(dict(symbol=coin, side="long" if z.side > 0 else "short", tested=coin in COINS, vol24_m=None if vol is None else round(vol / 1e6, 1), price=px_, state="ORDER" if z.state == "armed" else "WAITING",
                         key=z.key, limit=z.limit, stop=z.stop, target=z.target, rr=None if z.rr is None else round(z.rr, 2), break_level=z.break_level,
                         zone_lo=z.zone_lo, zone_hi=z.zone_hi, dist_to_limit_pct=round((z.limit - px_) / px_ * 100, 2), risk_pct=round(abs(z.limit - z.stop) / z.limit * 100, 2),
                         bars_left=z.bars_left, arm_t=None if z.arm_close is None else int(z.arm_close.timestamp()), funding=None, size=None))
    return rows

def funding(get, sym):
    try: return float(get(f"{BASE}/funding_rate/{sym}")["fundingRate"])
    except Exception: return None

def px(v): return f"{v:.4g}" if v < 1 else f"{v:,.2f}" if v >= 100 else f"{v:.4f}"

def universe(get, exclude=()):
    tk = [x for x in get(f"{BASE}/ticker") if x["symbol"].endswith("_USDT") and x.get("amount24", 0) >= MINVOL]
    tk = [x for x in tk if not x["symbol"][:-5].endswith("STOCK") and x["symbol"][:-5] not in exclude]
    return [(x["symbol"], x["amount24"]) for x in sorted(tk, key=lambda x: -x["amount24"])[:TOP]]

def alerts(rows, tg):
    global FIRST
    new = [r for r in rows if r["state"] == "ORDER" and ("ab", r["symbol"], r["side"], r["key"]) not in SEEN]
    for r in rows:
        if r["state"] == "ORDER": SEEN.add(("ab", r["symbol"], r["side"], r["key"]))
    if FIRST: FIRST = False; return
    for r in new:
        f = r["funding"]; fx = "short: no funding rule" if r["side"] == "short" else "funding unknown" if f is None else f"funding {f * 100:+.4f}% -> size {r['size']}x"
        tg(f"STRATEGY AB {r['side'].upper()} ORDER {r['symbol']} (4H close){'' if r['tested'] else ' - NOT in the backtest'}\n{'Buy' if r['side'] == 'long' else 'Sell'} limit {px(r['limit'])} (zone midpoint), valid {r['bars_left']} more 4H bars\n"
           f"Stop {px(r['stop'])} ({r['risk_pct']}% {'below' if r['side'] == 'long' else 'above'})\nTarget {px(r['target'])} (R:R {r['rr']})\n{fx}\nPaper-trade candidate only. Check the chart first.\n"
           f"https://www.tradingview.com/chart/?symbol=MEXC:{r['symbol']}USDT.P")
        time.sleep(0.4)

def scan(get, tg, exclude=()):
    STATE["scanning"] = True
    try:
        rows = []; uni = universe(get, exclude)
        for sym, vol in uni:
            try: df = klines(get, sym)
            except Exception: continue
            time.sleep(0.12)
            if len(df) >= 300: rows += analyze(sym, df, vol)
        for r in rows:
            if r["state"] == "ORDER":                       # funding only for live orders, to keep the scan light
                r["funding"] = funding(get, r["symbol"] + "_USDT"); r["size"] = 2 if r["side"] == "long" and r["funding"] is not None and r["funding"] < 0 else 1
        alerts(rows, tg)
        STATE.update(rows=rows, scanned=len(uni), updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), error=None)
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["scanning"] = False

def start(get, tg, every_s, exclude=()):
    def loop():
        while True:
            scan(get, tg, exclude); time.sleep(every_s)
    threading.Thread(target=loop, daemon=True).start()
