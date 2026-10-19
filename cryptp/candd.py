"""Sweep Reversal Ladder (SRL, candidate D) screener: candidate C (weekly sweep + CHoCH + FVG ladder, 4H 100/200 bias) plus a 4H 200 EMA slope filter.

Closed candles only (15m for the trigger, 4H for the bias and slope). Paper-trade screener, not a signal service: the backtest behind it is
one year of 15m data on 25 MEXC perpetuals (see grade1-strategy/revised-4h-fast-entry-fvg.md in the project files) and is regime dependent.

Rules (long; the short side runs on mirrored prices):
  bias     4H EMA100 above EMA200 (last closed 4H candle). Longs only; below = shorts only.
  slope    the 4H EMA200 must also be rising (longs) / falling (shorts) over the last SLOPE_BARS closed 4H candles. Checked on the CHoCH bar.
  sweep    a 15m low trades below the previous completed UTC week's low.
  CHoCH    the first 15m close after the sweep (within SWEEP_WIN bars) above the last unbroken 5-bar swing high.
  FVG      first 15m bar within FVG_WIN bars after the CHoCH whose gap (low[i] - high[i-2]) is at least GAP_MIN ATR, with a bullish
           displacement candle (body >= DISP_BODY ATR, close above the prior BRK_LOOK-bar high) in the middle.
  ladder   three limits: gap top, halfway, gap middle, sized 1:2:3, valid WAIT bars after the FVG; no more fills once a close is
           beyond the far edge of the gap.
  stop     sweep extreme (lowest low sweep..CHoCH) minus STOP_BUF ATR (ATR of the CHoCH bar).
  target   RR times the distance from the ACTUAL filled average entry to the stop (moves as more levels fill). Time cap CAP bars after the
           first fill. R is measured on the filled size.
"""
from __future__ import annotations

import html
import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd

SYMBOLS = "ETH NEAR BEAT GRASS WLD SUI SEI SOL BTC BNB XRP DOGE AVAX LINK ADA DOT ARB OP INJ APT TRX LTC ATOM TIA HBAR".split()
PIV, SWEEP_WIN, FVG_WIN, WAIT, CAP = 5, 96, 32, 16, 288
DISP_BODY, GAP_MIN, STOP_BUF, RR = 1.0, 0.1, 0.3, 3.0
SLOPE_BARS, BRK_LOOK = 6, 11
MIN_RISK, MAX_RISK = 0.002, 0.05
LADDER = [(0.0, 1.0), (0.5, 2.0), (1.0, 3.0)]           # (share of the way from gap top to gap middle, weight)
NEAR_ATR = 1.5                                            # display only: price within this many 15m ATR of the sweep level

LIMITS = [
    "Backtest (project files, revised-4h-fast-entry-fvg.md): about +0.43R per trade on ~175 trades at 3R, after fees and 0.05% slippage per side, "
    "+0.43R in each half of ONE year of 15m data (MEXC perpetuals), max drawdown about 10R. One year is one market regime.",
    "The slope filter was chosen after a 128-variant grid on that same year, so the figure is an upper estimate. Per-token samples are 1-12 trades; trades across tokens are correlated.",
    "The backtest covers only the 25 coins in SYMBOLS. On the wider auto list (top coins by volume) the rules are untested: smaller and newer coins can behave differently.",
    "Paper trade only. The original 4H rule stays the main paper-trade rule; this is an add-on candidate.",
]


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False).mean()


def _atr(h, l, c, n: int = 14) -> np.ndarray:
    hs, ls, cs = pd.Series(h), pd.Series(l), pd.Series(c)
    tr = pd.concat([hs - ls, (hs - cs.shift()).abs(), (ls - cs.shift()).abs()], axis=1).max(axis=1)
    return ema(tr, n).to_numpy()


def bias_series(h4: pd.DataFrame, index: pd.DatetimeIndex) -> np.ndarray:
    """1 where the last CLOSED 4H candle has EMA100 > EMA200, 0 where below, -1 where unknown, aligned to the 15m index."""
    c = h4["close"].astype(float)
    b = (ema(c, 100) > ema(c, 200)).astype(float)
    b[ema(c, 200).isna()] = np.nan
    b.index = pd.DatetimeIndex(h4["ts"]) + pd.Timedelta(hours=4)       # known only after the 4H candle closes
    return b.reindex(index, method="ffill").fillna(-1).to_numpy()


def slope_series(h4: pd.DataFrame, index: pd.DatetimeIndex) -> np.ndarray:
    """+1 where the 4H EMA200 rose over the last SLOPE_BARS closed 4H candles, -1 where it fell, 0 where unknown or flat, aligned to the 15m index."""
    e = ema(h4["close"].astype(float), 200)
    d = np.sign(e - e.shift(SLOPE_BARS))
    d[e.shift(SLOPE_BARS).isna()] = np.nan
    d.index = pd.DatetimeIndex(h4["ts"]) + pd.Timedelta(hours=4)
    return d.reindex(index, method="ffill").fillna(0).to_numpy()


def _prep_side(m15: pd.DataFrame, flip: bool) -> dict:
    ts = pd.DatetimeIndex(m15["ts"])
    o, h, l, c = (m15[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    if flip:
        o, h, l, c = -o, -l, -h, -c
    n = len(c)
    wk = ts.tz_localize(None).to_period("W")
    wl = pd.Series(l, ts).groupby(wk).min().shift(1)
    pwl = pd.Series(wk, index=ts).map(wl).to_numpy(float).copy()
    first_full = np.argmax(ts.dayofweek == 0) if (ts.dayofweek == 0).any() else n   # data before the first Monday has a partial week
    pwl[: first_full + 672] = np.nan                         # the first full week has no complete previous week
    a = _atr(h, l, c)
    last_h, broken = np.nan, True
    choch = np.zeros(n, bool)
    open_swing = np.full(n, np.nan)                          # the unbroken swing high a close must beat, known at each bar
    for i in range(2 * PIV + 1, n):
        p = i - PIV
        if h[p] >= h[p - PIV:p + PIV + 1].max() and h[p] > h[p - PIV:p].max():
            last_h, broken = h[p], False
        if not broken and c[i] > last_h:
            choch[i], broken = True, True
        open_swing[i] = np.nan if broken else last_h
    return dict(ts=ts, o=o, h=h, l=l, c=c, a=a, n=n, pwl=pwl, choch=choch, open_swing=open_swing, sign=-1.0 if flip else 1.0)


def _setups(P: dict, bias_ok: np.ndarray) -> list[tuple[int, int, float]]:
    """(choch_bar, sweep_bar, sweep_low) chronologically, with the sweep->CHoCH pairing used in the backtest."""
    l, ch, n = P["l"], P["choch"], P["n"]
    chk = np.where(ch)[0]
    sw = np.where(l < P["pwl"])[0]
    out, last = [], -1
    for j in sw:
        if j <= last:
            continue
        pos = np.searchsorted(chk, j + 1)
        if pos >= len(chk):
            break
        k = chk[pos]
        if k - j > SWEEP_WIN:
            continue
        last = k
        if bias_ok[k]:
            out.append((int(k), int(j), float(l[j:k + 1].min())))
    return out


def _ladder_trade(P: dict, k: int, swl: float) -> dict:
    """Walk one setup forward on closed candles. Returns state: ARMED | LADDER | OPEN | CLOSED | NONE (+ prices in the mirrored space)."""
    o, h, l, c, a, n = P["o"], P["h"], P["l"], P["c"], P["a"], P["n"]
    for i in range(k + 1, min(k + FVG_WIN + 1, n)):
        if not (l[i] > h[i - 2] and l[i] - h[i - 2] >= GAP_MIN * a[i] and c[i - 1] > o[i - 1] and c[i - 1] - o[i - 1] >= DISP_BODY * a[i] and c[i - 1] > h[max(0, i - 1 - BRK_LOOK):i - 1].max() and i - 1 >= k):
            continue
        top, bot = l[i], h[i - 2]
        mid = (top + bot) / 2
        wsum = sum(w for _, w in LADDER)
        lv = [(top - f * (top - mid), w / wsum) for f, w in LADDER]
        avg = sum(p * w for p, w in lv)
        stop = swl - STOP_BUF * a[k]
        risk = avg - stop
        if not (MIN_RISK * abs(avg) < risk < MAX_RISK * abs(avg)):
            return dict(state="NONE", note="first FVG failed the stop-distance check", fvg_bar=i)
        tgt = avg + RR * risk
        filled, first = [False] * len(lv), None
        info = dict(fvg_bar=i, levels=[p for p, _ in lv], weights=[w for _, w in lv], avg=avg, stop=stop, target=tgt, bot=bot, risk=risk)
        for j in range(i + 1, n):
            if j <= i + WAIT and c[j] >= bot:
                for q, (p, _) in enumerate(lv):
                    if not filled[q] and l[j] <= p:
                        filled[q] = True
                        first = j if first is None else first
            elif j <= i + WAIT and c[j] < bot and first is None:
                return dict(state="NONE", note="closed beyond the gap before any fill", **info)
            if first is None:
                if j >= i + WAIT:
                    return dict(state="NONE", note="ladder expired unfilled", **info)
                continue
            fw = sum(w for (_, w), f in zip(lv, filled) if f)
            avg_f = sum(p * w for (p, w), f in zip(lv, filled) if f) / fw         # actual filled average, not the planned one
            risk_f = avg_f - stop
            tgt_f = avg_f + RR * risk_f
            def pnl(x):
                return (x - avg_f) / risk_f                                         # R on the filled size
            if l[j] <= stop:
                return dict(state="CLOSED", exit="stop", r=pnl(stop), fill_bar=first, exit_bar=j, filled=fw, **info)
            if h[j] >= tgt_f:
                return dict(state="CLOSED", exit="target", r=pnl(tgt_f), fill_bar=first, exit_bar=j, filled=fw, **info)
            if j - first >= CAP - 1:
                return dict(state="CLOSED", exit="time cap", r=pnl(c[j]), fill_bar=first, exit_bar=j, filled=fw, **info)
        if first is None:
            return dict(state="LADDER", bars_left=max(0, i + WAIT - (n - 1)), **info)
        fw = sum(w for (_, w), f in zip(lv, filled) if f)
        avg_f = sum(p * w for (p, w), f in zip(lv, filled) if f) / fw
        risk_f = avg_f - stop
        return dict(state="OPEN", fill_bar=first, filled=fw, avg_filled=avg_f, target_filled=avg_f + RR * risk_f, risk_filled=risk_f,
                    r_now=(c[n - 1] - avg_f) / risk_f, filling=(n - 1) < i + WAIT, **info)
    if n - 1 < k + FVG_WIN:
        return dict(state="ARMED", bars_left=k + FVG_WIN - (n - 1))
    return dict(state="NONE", note="no displacement FVG within the window")


def evaluate(m15: pd.DataFrame, h4: pd.DataFrame, coin: str) -> dict:
    """Screener row for one coin from CLOSED 15m and 4H candles (columns ts, open, high, low, close; ts = candle open, UTC)."""
    out = dict(coin=coin, state="IDLE", bias=None, close=None, as_of=None)
    if len(m15) < 1500 or len(h4) < 260:
        return {**out, "state": "INSUFFICIENT_HISTORY"}
    c4 = h4["close"].astype(float)
    bias_long = bool(ema(c4, 100).iloc[-1] > ema(c4, 200).iloc[-1])
    flip = not bias_long
    P = _prep_side(m15, flip)
    b15 = bias_series(h4, P["ts"])
    sl15 = slope_series(h4, P["ts"])
    slope_ok_series = sl15 == (1 if bias_long else -1)
    ok = (b15 == (1 if bias_long else 0)) & slope_ok_series
    sg, n = P["sign"], P["n"]
    real = lambda x: float(sg * x)                           # back to real prices
    close = real(P["c"][-1])
    pw = real(P["pwl"][-1]) if not np.isnan(P["pwl"][-1]) else None
    out.update(bias="LONG" if bias_long else "SHORT", close=close, as_of=str(P["ts"][-1] + pd.Timedelta(minutes=15)),
               level=pw, level_name="previous week low" if bias_long else "previous week high",
               dist_pct=None if pw is None else (close / pw - 1) * 100 * sg,
               dist_atr=None if pw is None else float(abs(P["c"][-1] - P["pwl"][-1]) / P["a"][-1]),
               slope_ok=bool(slope_ok_series[-1]))
    setups = _setups(P, ok)
    history, live, nxt = [], None, -1
    for k, j, swl in setups:
        if k <= nxt:
            continue
        t = _ladder_trade(P, k, swl)
        if t["state"] == "CLOSED":
            nxt = t["exit_bar"]
            history.append(dict(time=str(P["ts"][t["fill_bar"]]), r=round(t["r"], 2), exit=t["exit"]))
        elif t["state"] in ("ARMED", "LADDER", "OPEN"):
            live = dict(t, choch_bar=k, sweep_bar=j, swl=swl)
            nxt = n                                          # a live setup blocks any later one
        else:
            nxt = max(nxt, t.get("fvg_bar", k))
    out["history_n"], out["history_avg_r"] = len(history), (round(float(np.mean([x["r"] for x in history])), 3) if history else None)
    out["history"] = history[-5:]
    if live is not None:
        out["state"] = live["state"]
        out["choch_time"] = str(P["ts"][live["choch_bar"]] + pd.Timedelta(minutes=15))
        out["sweep_extreme"] = real(live["swl"])
        if live["state"] == "ARMED":
            out["bars_left"] = live["bars_left"]
        else:
            out.update(levels=[real(x) for x in live["levels"]], weights=[round(w, 3) for w in live["weights"]], avg_entry=real(live["avg"]),
                       stop=real(live["stop"]), target=real(live["target"]), risk_pct=live["risk"] / abs(live["avg"]) * 100,
                       far_edge=real(live["bot"]), fvg_time=str(P["ts"][live["fvg_bar"]] + pd.Timedelta(minutes=15)))
            if live["state"] == "OPEN":
                out.update(avg_filled=real(live["avg_filled"]), target_filled=real(live["target_filled"]))
            if live["state"] == "LADDER":
                out["bars_left"] = live["bars_left"]
            else:
                out.update(filled=round(live["filled"], 2), r_now=round(live["r_now"], 2), still_filling=bool(live["filling"]))
        return out
    # no live setup: swept and waiting for CHoCH?
    sw = np.where(P["l"] < P["pwl"])[0]
    if len(sw) and ok[-1]:
        j = int(sw[-1])
        later_choch = P["choch"][j + 1:].any() if j + 1 < n else False
        if not later_choch and n - 1 - j <= SWEEP_WIN:
            trig = P["open_swing"][-1]
            out.update(state="SWEPT", bars_left=SWEEP_WIN - (n - 1 - j), sweep_extreme=real(P["l"][j:].min()),
                       choch_level=None if np.isnan(trig) else real(trig))
            return out
    if not out["slope_ok"]:
        out["state"] = "NO_SLOPE"                                  # 4H bias is set but the 200 EMA is not sloping with it: no new setups
    elif out["dist_atr"] is not None and out["dist_atr"] <= NEAR_ATR:
        out["state"] = "NEAR"
    return out


# ---- data (MEXC public contract klines, closed candles only) ----
_URL = "https://contract.mexc.com/api/v1/contract/kline/{coin}_USDT?interval={iv}&start={s}&end={e}"


_RATE_LOCK, _NEXT_OK, MIN_GAP = threading.Lock(), [0.0], 0.2      # one shared pace for every scan thread: about 5 requests a second


def _throttle() -> None:
    with _RATE_LOCK:
        now = time.time()
        wait = _NEXT_OK[0] - now
        _NEXT_OK[0] = max(now, _NEXT_OK[0]) + MIN_GAP
    if wait > 0:
        time.sleep(wait)


_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept": "application/json"}


def _get_json(url: str, tries: int = 4):
    """Paced GET + parse. Retries dropped connections and MEXC's 'too frequent' replies (a JSON body without `data`), then raises with MEXC's own message."""
    last = None
    for attempt in range(tries):
        _throttle()
        try:
            j = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=30))
            if isinstance(j, dict) and j.get("data") is not None:
                return j
            last = RuntimeError(f"MEXC replied without data: code {j.get('code')}, {str(j.get('message', ''))[:80]}" if isinstance(j, dict) else "MEXC reply was not an object")
        except urllib.error.HTTPError as e:
            last = RuntimeError(f"HTTP {e.code} from {e.headers.get('Server', '?')}: {e.read(160).decode('utf8', 'replace')!r}")
        except Exception as e:
            last = e
        if attempt < tries - 1:
            time.sleep(1.0 * (attempt + 1))
    raise last


def fetch_mexc(coin: str, interval: str, bars: int, now: float | None = None) -> pd.DataFrame:
    step = {"Min15": 900, "Hour4": 14400}[interval]
    now = int(now or time.time())
    end, rows = now, []
    while sum(len(r) for r in rows) < bars:
        d = _get_json(_URL.format(coin=coin, iv=interval, s=end - step * 1900, e=end))["data"]
        if not d or not d["time"]:
            break
        rows.append(pd.DataFrame({"t": d["time"], "open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"]}))
        end = min(d["time"]) - step
    df = pd.concat(rows).drop_duplicates("t").sort_values("t")
    df = df[df.t + step <= now]                               # closed candles only
    df = df.tail(bars).reset_index(drop=True)
    df["ts"] = pd.to_datetime(df.t, unit="s", utc=True)
    return df[["ts", "open", "high", "low", "close"]]


NONCRYPTO = {"USOIL", "UKOIL", "BR", "COPPER", "SILVER", "GOLD", "XAU", "XAG", "PLATINUM", "PALLADIUM", "NATGAS", "EWY", "KORU", "SOXL", "SOXS", "TQQQ", "SQQQ", "SPY", "QQQ", "DRAM", "US", "US30"}


def fetch_universe(top: int = 150, min_vol: float = 2_000_000, nocrypto=NONCRYPTO) -> list[str]:
    """Top `top` MEXC USDT perpetuals by 24h turnover (>= min_vol USDT), stock/commodity perps skipped. Same rule as the crossboard."""
    tk = _get_json("https://contract.mexc.com/api/v1/contract/ticker")["data"]
    tk = [x for x in tk if str(x.get("symbol", "")).endswith("_USDT") and float(x.get("amount24") or 0) >= min_vol]
    coins = [(x["symbol"][:-5], float(x["amount24"])) for x in tk]
    coins = [(c, v) for c, v in coins if c and not c.endswith("STOCK") and c not in nocrypto]
    coins.sort(key=lambda cv: -cv[1])
    return [c for c, _ in coins[:top]]


class ScreenerDService:
    """`symbols` is a fixed list or a callable returning the coin list (re-evaluated on every refresh).

    The first call waits for a full scan. After that a stale cache is served at once and refreshed in the background, so the page never
    blocks for the length of a 150-coin scan."""

    def __init__(self, fetch15, fetch4h, symbols=None, cache_seconds: int = 120, workers: int = 4):
        self.fetch15, self.fetch4h = fetch15, fetch4h
        self._symbols = symbols if callable(symbols) else list(symbols or SYMBOLS)
        self.cache_seconds, self.workers = cache_seconds, workers
        self._cache, self._at, self._lock, self._refreshing = None, 0.0, threading.Lock(), False
        self._first = threading.Lock()                        # only one caller runs the very first scan; the others wait for it
        self.progress = (0, 0)                                # (coins evaluated, coins in the running scan)

    def _scan(self) -> dict:
        symbols = list(self._symbols() if callable(self._symbols) else self._symbols)

        done = [0]
        self.progress = (0, len(symbols))

        def one(coin: str) -> dict:
            try:
                return evaluate(self.fetch15(coin), self.fetch4h(coin), coin)
            except Exception as e:                            # one bad symbol must not blank the page
                return dict(coin=coin, state="ERROR", error=f"{type(e).__name__}: {str(e)[:120]}", bias=None, close=None)
            finally:
                done[0] += 1
                self.progress = (done[0], len(symbols))
        with ThreadPoolExecutor(self.workers) as ex:
            rows = list(ex.map(one, symbols))
        return build_report(rows)

    def _refresh(self) -> None:
        try:
            rep = self._scan()
            with self._lock:
                self._cache, self._at = rep, time.time()
        except Exception:                                     # e.g. the ticker list failed: keep serving the last good report
            pass
        finally:
            self._refreshing = False

    def get(self, block: bool = True):
        """The report. With block=False and nothing cached yet, start the first scan in the background and return None."""
        with self._lock:
            cache, age = self._cache, time.time() - self._at
            if cache is not None and age < self.cache_seconds:
                return cache
            if cache is not None:                             # stale: serve it now, refresh in the background
                if not self._refreshing:
                    self._refreshing = True
                    threading.Thread(target=self._refresh, daemon=True).start()
                return cache
            if not block:
                if not self._refreshing:
                    self._refreshing = True
                    threading.Thread(target=self._refresh, daemon=True).start()
                return None
            self._refreshing = True                           # the scan below counts as the running refresh
        try:
            with self._first:
                with self._lock:
                    if self._cache is not None:               # another caller finished the first scan while we waited
                        return self._cache
                rep = self._scan()                            # nothing to serve yet: wait for the first scan
                with self._lock:
                    self._cache, self._at = rep, time.time()
                return rep
        finally:
            self._refreshing = False


ACTIONABLE = {"OPEN", "LADDER", "ARMED", "SWEPT", "NEAR"}
ORDER = {"OPEN": 0, "LADDER": 1, "ARMED": 2, "SWEPT": 3, "NEAR": 4, "IDLE": 5, "NO_SLOPE": 6, "INSUFFICIENT_HISTORY": 7, "ERROR": 8}


def build_report(rows: list[dict]) -> dict:
    rows = sorted(rows, key=lambda r: (ORDER.get(r["state"], 9), r["coin"]))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return dict(generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), rows=rows, counts=counts, limits=LIMITS)


# ---- rendering ----
def _px(v) -> str:
    if v is None:
        return "-"
    return f"{v:,.5f}" if abs(v) < 1 else f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}"


def _pct(v) -> str:
    return "" if v is None else f"{v:+.1f}%"


def render_text(rep: dict) -> str:
    lines = [f"Sweep Reversal Ladder screener (closed 15m / 4H candles)  {rep['generated_at']}",
             "  ".join(f"{k} {v}" for k, v in rep["counts"].items()), ""]
    for r in rep["rows"]:
        base = f"{r['coin']:<6}{(r.get('bias') or '-'):<6}{r['state']:<9}{_px(r.get('close')):>12}"
        if r["state"] in ("LADDER", "OPEN"):
            base += f"  levels {' / '.join(_px(x) for x in r['levels'])}  avg {_px(r['avg_entry'])}  stop {_px(r['stop'])}  target {_px(r['target'])}"
        elif r["state"] == "SWEPT":
            base += f"  needs a close {'above' if r['bias'] == 'LONG' else 'below'} {_px(r.get('choch_level'))}  bars left {r['bars_left']}"
        elif r["state"] == "ARMED":
            base += f"  FVG window bars left {r['bars_left']}"
        elif r.get("dist_pct") is not None:
            base += f"  {r['level_name']} {_px(r['level'])} ({r['dist_pct']:+.1f}%)"
        lines.append(base)
    return "\n".join(lines + [""] + ["- " + t for t in rep["limits"]])


_CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1a;--mute:#6b6b66;--line:#e4e4df;--long:#0f7b4a;--longbg:#e3f4ea;--short:#b3261e;--shortbg:#fbe4e2;--flat:#8a5a00;--flatbg:#fbf0d9}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1e1e1c;--ink:#ecece8;--mute:#9a9a93;--line:#2e2e2b;--long:#5fd49b;--longbg:#15301f;--short:#ff8a80;--shortbg:#3a1a18;--flat:#e8b64c;--flatbg:#33290f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mute);font-size:13px;margin-bottom:16px}
.counts{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}.pill{background:var(--card);border:1px solid var(--line);border-radius:99px;padding:3px 12px;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:8px}.coin{font-weight:650;font-size:17px}.chip{font-size:12px;font-weight:650;padding:2px 10px;border-radius:99px;background:var(--line);color:var(--mute)}
.LONG{background:var(--longbg);color:var(--long)}.SHORT{background:var(--shortbg);color:var(--short)}.OPEN,.LADDER{background:var(--flatbg);color:var(--flat)}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:8px 0 0;font-size:13px}dt{color:var(--mute)}dd{margin:0;text-align:right;font-variant-numeric:tabular-nums}
.limits{margin-top:24px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;font-size:13px;color:var(--mute)}h2{font-size:16px;margin:24px 0 8px}.tablewrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;background:var(--card);border:1px solid var(--line);border-radius:12px}th,td{padding:6px 10px;text-align:left;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}th{color:var(--mute);font-weight:500}footer{margin-top:16px;color:var(--mute);font-size:12px}
"""


def render_scanning(progress: tuple[int, int], nav: str = "") -> str:
    done, total = progress
    msg = f"Scanning the coins: {done} of {total} evaluated." if total else "Starting the first scan."
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="10"><title>Sweep Reversal Ladder Screener</title><style>{_CSS}</style></head><body><main>{nav}'
            f'<h1>Sweep Reversal Ladder screener</h1><div class="sub">{html.escape(msg)} The first scan after a restart takes a couple of minutes; '
            f'this page reloads itself every 10 seconds.</div></main></body></html>')


def render_html(rep: dict, nav: str = "") -> str:
    """`nav` is trusted HTML placed above the title (used by the crossboard to link its tabs)."""
    e = html.escape

    def card(r: dict) -> str:
        rows: list[tuple[str, str]] = []
        if r["state"] in ("LADDER", "OPEN"):
            rows += [("Ladder (top / half / middle)", " / ".join(_px(x) for x in r["levels"])), ("Average entry", _px(r["avg_entry"])),
                     ("Stop", _px(r["stop"])), ("Target (3R, full ladder)", _px(r["target"])), ("Stop distance", f"{r['risk_pct']:.2f}%")]
            rows += [("Orders valid for", f"{r['bars_left']} bars")] if r["state"] == "LADDER" else \
                    [("Filled", f"{r['filled'] * 100:.0f}% of the ladder"), ("Filled average", _px(r["avg_filled"])), ("Target from filled average", _px(r["target_filled"])), ("Open R now", f"{r['r_now']:+.2f}")]
        elif r["state"] == "ARMED":
            rows += [("CHoCH after sweep", r["choch_time"]), ("Sweep extreme", _px(r["sweep_extreme"])), ("FVG window left", f"{r['bars_left']} bars")]
        elif r["state"] == "SWEPT":
            rows += [("Sweep extreme", _px(r["sweep_extreme"])), ("Needs a close " + ("above" if r["bias"] == "LONG" else "below"), _px(r.get("choch_level"))), ("CHoCH window left", f"{r['bars_left']} bars")]
        if r["state"] == "NO_SLOPE":
            rows += [("4H 200 EMA slope", f"not {'rising' if r['bias'] == 'LONG' else 'falling'} over {SLOPE_BARS} bars")]
        if r.get("level") is not None:
            rows += [(r["level_name"].capitalize(), f"{_px(r['level'])} ({r['dist_pct']:+.1f}%)")]
        if r.get("history_n"):
            rows += [("Past setups in window", f"{r['history_n']}, avg {r['history_avg_r']:+.2f}R")]
        if r["state"] == "ERROR":
            rows += [("Error", r.get("error", ""))]
        bias = r.get("bias") or "-"
        return (f'<section class="card"><div class="top"><span class="coin">{e(r["coin"])}</span>'
                f'<span><span class="chip {e(bias)}">{e(bias)}</span> <span class="chip {e(r["state"])}">{e(r["state"].replace("_", " "))}</span></span></div>'
                f'<div class="sub" style="margin:4px 0 0">last 15m close {e(_px(r.get("close")))}</div>'
                f'<dl>{"".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in rows)}</dl></section>')
    pills = "".join(f'<span class="pill">{e(k)} {v}</span>' for k, v in rep["counts"].items())
    live = [r for r in rep["rows"] if r["state"] in ACTIONABLE]
    rest = [r for r in rep["rows"] if r["state"] not in ACTIONABLE]
    table = ""
    if rest:
        trs = "".join(f'<tr><td>{e(r["coin"])}</td><td>{e(r.get("bias") or "-")}</td><td>{e(r["state"].replace("_", " "))}</td><td>{e(_px(r.get("close")))}</td>'
                      f'<td>{e(_pct(r.get("dist_pct")))}</td><td>{e(r.get("error", ""))}</td></tr>' for r in rest)
        table = (f'<h2>Nothing to do ({len(rest)})</h2><div class="tablewrap"><table><thead><tr><th>Coin</th><th>Bias</th><th>State</th><th>Last close</th>'
                 f'<th>To week level</th><th>Note</th></tr></thead><tbody>{trs}</tbody></table></div>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="120"><title>Sweep Reversal Ladder Screener</title><style>{_CSS}</style></head><body><main>{nav}'
            f'<h1>Sweep Reversal Ladder screener</h1><div class="sub">Weekly sweep + CHoCH + FVG ladder, in the 4H 100/200 bias direction, with the 4H 200 EMA sloping the same way. Closed 15m and 4H candles only. Built {e(rep["generated_at"])}</div>'
            f'<div class="counts">{pills}</div><div class="grid">{"".join(card(r) for r in live)}</div>{table}'
            f'<div class="limits"><b>Read this first</b><ul>{"".join(f"<li>{e(t)}</li>" for t in rep["limits"])}</ul></div>'
            f'<footer>Not financial advice. JSON: /api/screener-d</footer></main></body></html>')
