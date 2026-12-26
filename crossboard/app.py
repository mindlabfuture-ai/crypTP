"""crossboard: Strategy A, Strategy AB and a quantum watchlist for MEXC USDT perpetuals. Strategy A = Trend Pullback Swing (4H 100/200 EMA cross, then a pullback to the 20 EMA).

Background thread scans the top perps by 24h volume every REFRESH_MIN minutes (closed 4H candles only) and serves
  GET /            Strategy A page
  GET /api/data    JSON snapshot
  GET /ab          Strategy AB tab (ab.py: 4H FVG demand zone + structure break, limit at the zone midpoint, 2x when funding < 0; env AB_TOP, AB_MINVOL), JSON at /api/ab
  GET /watchlist   quantum watchlist (watchlist.py: a fixed coin list with hand-written readiness notes), JSON at /api/watchlist
  GET /trades      redirect to the tradebot worker's live monitor page (env TRADEBOT_URL, TRADEBOT_TOKEN); crossboard itself only screens
  GET /healthz     liveness
Telegram alerts (optional): set TELEGRAM_BOT_TOKEN (from @BotFather) and TELEGRAM_CHAT_ID; the only message crossboard sends is the watchlist update (ALERT_WATCH, on by default; one message for tokens within WATCH_HOURS (24) of crossing or that crossed in the last day).
Env: TOP (default 150), MINVOL (USDT 24h volume, default 2000000), REFRESH_MIN (15), DASHBOARD_TOKEN (optional, then ?token=... is required),
     INCLUDE_NONCRYPTO=1 to keep stock/commodity perps.
Screening and paper-trading aid only: no orders are placed. Backtest basis: docs/STRATEGY_A_RETEST_PREREG.md and docs/AB_GRADE1_PREREG.md."""
import contextlib, json, os, threading, time, urllib.parse, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
import ab, watchlist

BASE = "https://contract.mexc.com/api/v1/contract"
TOP = int(os.getenv("TOP", "150")); MINVOL = float(os.getenv("MINVOL", "2000000")); REFRESH = int(os.getenv("REFRESH_MIN", "15")) * 60
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", ""); TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "");
ALERT_WATCH = os.getenv("ALERT_WATCH", "1") != "0"; WATCH_HOURS = int(os.getenv("WATCH_HOURS", "24"))
TOKEN = os.getenv("DASHBOARD_TOKEN", ""); KEEP_NONCRYPTO = os.getenv("INCLUDE_NONCRYPTO") == "1"
XW, K, TOL, MLB, SW, BUF, RR, MINRISK = 120, 8, 0.25, 3, 5, 0.3, 5, 0.002
NONCRYPTO = {"USOIL","UKOIL","BR","COPPER","SILVER","GOLD","PLATINUM","PALLADIUM","NATGAS","EWY","KORU","SOXL","SOXS","TQQQ","SQQQ","SPY","QQQ","DRAM","US"}

def get(url):
    return json.load(urllib.request.urlopen(url, timeout=30))["data"]

def klines(sym, bars=700):
    now = int(time.time()); d = get(f"{BASE}/kline/{sym}?interval=Hour4&start={now - bars * 14400}&end={now}")
    df = pd.DataFrame({"t": d["time"], "o": d["open"], "h": d["high"], "l": d["low"], "c": d["close"]}).drop_duplicates("t").sort_values("t")
    return df[df.t + 14400 <= now].reset_index(drop=True)

def analyze(sym, vol, df):
    c, h, l = df.c, df.h, df.l
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1); atr = tr.ewm(span=14, adjust=False).mean()
    e20, e100, e200 = (c.ewm(span=n, adjust=False).mean() for n in (20, 100, 200))
    gap = (e100 - e200) / c * 100; g = float(gap.iloc[-1]); speed = float((gap.iloc[-1] - gap.iloc[-4]) / 3)
    sg = np.sign(gap.values); xi = np.where(sg[1:] != sg[:-1])[0]; since = int(len(df) - 1 - (xi[-1] + 1)) if len(xi) else None
    cu = ((e100 > e200) & (e100.shift() <= e200.shift())).astype(float); cd = ((e100 < e200) & (e100.shift() >= e200.shift())).astype(float)
    upT = bool(((e100 > e200) & (cu.rolling(XW).max() > 0)).iloc[-1]); dnT = bool(((e100 < e200) & (cd.rolling(XW).max() > 0)).iloc[-1])
    lowk, highk = l.rolling(K).min(), h.rolling(K).max()
    pbL = bool(((lowk <= e20 + TOL * atr) & (c > e20)).iloc[-1]); pbS = bool(((highk >= e20 - TOL * atr) & (c < e20)).iloc[-1])
    brkL = bool((c > h.shift().rolling(MLB).max()).iloc[-1]); brkS = bool((c < l.shift().rolling(MLB).min()).iloc[-1])
    px = float(c.iloc[-1]); a = float(atr.iloc[-1]); sig = None; stop = tgt = None
    if upT and pbL and brkL: stop = float(l.iloc[-SW:].min() - BUF * a); sig = "long"
    elif dnT and pbS and brkS: stop = float(h.iloc[-SW:].max() + BUF * a); sig = "short"
    if sig:
        risk = abs(px - stop)
        if risk <= MINRISK * px: sig = None; stop = None
        else:
            tgt = px + (RR * risk if sig == "long" else -RR * risk)
            if tgt <= 0: sig = None; stop = tgt = None  # 5R target below zero is unreachable: skip
    row = dict(bar_t=int(df.t.iloc[-1]), symbol=sym.replace("_USDT", ""), price=px, vol24_m=round(vol / 1e6, 1), gap_pct=round(g, 3), group="", direction="", est_hours=None,
               since_bars=since, since_days=None if since is None else round(since / 6, 1), trend_long=upT, trend_short=dnT, pullback_long=pbL, pullback_short=pbS,
               signal=sig, stop=stop, target=tgt, risk_pct=None if not sig else round(abs(px - stop) / px * 100, 2))
    closing = (g < 0 and speed > 0) or (g > 0 and speed < 0)
    if abs(g) <= 1.0 and closing and abs(speed) > 1e-5 and abs(g / speed) <= 60:
        row.update(group="APPROACHING", direction="golden (long)" if g < 0 else "death (short)", est_hours=round(abs(g / speed) * 4))
    elif since is not None and since <= XW:
        row.update(group="JUST CROSSED", direction="golden (long)" if g > 0 else "death (short)")
    row["armed"] = "long" if upT and pbL else "short" if dnT and pbS else ""
    row["ema200"] = float(e200.iloc[-1]); row["ema100"] = float(e100.iloc[-1])
    inval = side = note = None
    if sig:
        inval, side, note = stop, "below" if sig == "long" else "above", "stop: a hit invalidates the trade"
    elif row["armed"]:
        side = "below" if row["armed"] == "long" else "above"
        inval = float(l.iloc[-SW:].min() - BUF * a) if row["armed"] == "long" else float(h.iloc[-SW:].max() + BUF * a)
        note = "a close beyond this means the pullback failed"
    elif row["group"] == "JUST CROSSED":
        side = "below" if g > 0 else "above"; inval = row["ema200"]; note = "a close beyond the 200 EMA means the cross is failing"
    if inval is not None:
        row.update(inval_price=inval, inval_side=side, inval_note=note, inval_dist_pct=round((inval - px) / px * 100, 2))
    return row

def px(v):
    return f"{v:.4g}" if v < 1 else f"{v:,.2f}" if v >= 100 else f"{v:.4f}"

def tg(text):
    if not (TG_TOKEN and TG_CHAT): return False
    try:
        body = json.dumps({"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read(); return True
    except Exception as e:
        STATE["tg_error"] = str(e).replace(TG_TOKEN, "***"); return False

SEEN = set(); FIRST = True

def alerts(rows):
    """Send one Telegram watchlist message for tokens newly approaching or just past a 100/200 cross. The first scan after a start only seeds SEEN."""
    global FIRST
    new = []
    for r in rows:
        keys = []
        if ALERT_WATCH and r["group"] == "APPROACHING" and r["est_hours"] is not None and r["est_hours"] <= WATCH_HOURS:
            keys.append(("approach", r["symbol"], r["direction"], r["bar_t"] // (4 * 86400)))
        if ALERT_WATCH and r["group"] == "JUST CROSSED" and r["since_bars"] is not None and r["since_bars"] <= 6:
            keys.append(("crossed", r["symbol"], r["direction"], r["bar_t"] - r["since_bars"] * 14400))
        for k in keys:
            if k not in SEEN: SEEN.add(k); new.append((k, r))
    if FIRST: FIRST = False; return
    watch = new
    if watch:
        lines = ["WATCHLIST UPDATE (add to your TradingView list, MEXC perps)"]
        for k, r in watch:
            what = f"~{r['est_hours']}h to cross, {r['direction']}, gap {r['gap_pct']}%" if k[0] == "approach" else f"crossed within the last day, {r['direction']}. Watch for the 20 EMA pullback"
            lines.append(f"{'APPROACHING' if k[0] == 'approach' else 'JUST CROSSED'} MEXC:{r['symbol']}USDT.P  {what}")
        tg("\n".join(lines))

STATE = {"rows": [], "updated": None, "scanned": 0, "error": None, "scanning": False}

def scan():
    STATE["scanning"] = True
    try:
        tk = [x for x in get(f"{BASE}/ticker") if x["symbol"].endswith("_USDT") and x.get("amount24", 0) >= MINVOL]
        if not KEEP_NONCRYPTO: tk = [x for x in tk if not x["symbol"][:-5].endswith("STOCK") and x["symbol"][:-5] not in NONCRYPTO]
        tk.sort(key=lambda x: -x["amount24"]); tk = tk[:TOP]; rows = []
        for x in tk:
            try: df = klines(x["symbol"])
            except Exception: continue
            time.sleep(0.12)
            if len(df) >= 300: rows.append(analyze(x["symbol"], x["amount24"], df))
        alerts(rows)
        STATE.update(rows=rows, scanned=len(tk), updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), error=None)
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["scanning"] = False

def loop():
    while True:
        scan(); time.sleep(REFRESH)

@contextlib.asynccontextmanager
async def lifespan(_app):
    """Start the scanners with the server, not on import (so tests can import this file without network scans)."""
    threading.Thread(target=loop, daemon=True).start()
    ab.start(get, REFRESH, set() if KEEP_NONCRYPTO else NONCRYPTO)
    watchlist.start(get, klines, analyze, REFRESH)
    yield

app = FastAPI(title="crossboard", lifespan=lifespan)

def check(request: Request):
    if TOKEN and request.query_params.get("token") != TOKEN: raise HTTPException(401, "token required")

@app.get("/healthz")
def healthz(): return {"ok": True, "updated": STATE["updated"]}

@app.get("/api/telegram-test")
def telegram_test(request: Request):
    check(request)
    ok = tg("crossboard test message: Telegram alerts are connected.")
    return {"configured": bool(TG_TOKEN and TG_CHAT), "sent": ok, "error": STATE.get("tg_error")}

@app.get("/api/data")
def data(request: Request):
    check(request); return JSONResponse({k: v for k, v in STATE.items() if k != "tg_error"} | {"telegram": bool(TG_TOKEN and TG_CHAT)})

@app.get("/api/ab")
def api_ab(request: Request):
    check(request); return JSONResponse(ab.STATE | {"telegram": bool(TG_TOKEN and TG_CHAT)})

@app.get("/ab")
def ab_page(request: Request):
    check(request); return FileResponse(os.path.join(os.path.dirname(__file__), "static", "ab.html"))

@app.get("/api/watchlist")
def api_watchlist(request: Request):
    check(request); return JSONResponse(watchlist.STATE)

@app.get("/watchlist")
def watchlist_page(request: Request):
    check(request); return FileResponse(os.path.join(os.path.dirname(__file__), "static", "watchlist.html"))

@app.get("/daytrade")
@app.get("/screener-d")
def removed_page(request: Request):
    """Tabs removed on 2026-12-26: old bookmarks land on Strategy A."""
    check(request); return RedirectResponse("/" + (("?token=" + urllib.parse.quote(TOKEN)) if TOKEN else ""))

@app.get("/trades")
def trades_page(request: Request):
    """Paper trading lives on the tradebot worker's own page (it reads the /data volume); this tab only forwards there."""
    check(request)
    url = os.getenv("TRADEBOT_URL", "").rstrip("/"); tok = os.getenv("TRADEBOT_TOKEN", "")
    if not url: return HTMLResponse("<p style='font:15px system-ui;padding:20px'>Set TRADEBOT_URL (and TRADEBOT_TOKEN) on this service to link the trading monitor.</p>", status_code=503)
    return RedirectResponse(url + "/" + (("?token=" + urllib.parse.quote(tok)) if tok else ""))

@app.get("/")
def index(request: Request):
    check(request); return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))
