"""Paper-trading page for the crossboard: open trades and R from the tradebot worker's /api/trades (a separate Railway service).

Env: TRADEBOT_URL (e.g. https://tradebot-production.up.railway.app, no trailing path), TRADEBOT_TOKEN (sent as ?token= if the worker requires it).
Nothing is traded from here; the page only reads."""
import html, json, os, time, urllib.parse, urllib.request

URL = os.getenv("TRADEBOT_URL", "").rstrip("/"); TOKEN = os.getenv("TRADEBOT_TOKEN", "")
_cache = {"at": 0.0, "data": None, "error": None}

def fetch(ttl=30):
    """Last good snapshot, refreshed at most every `ttl` seconds. Returns (data, error); data may be a stale snapshot when the worker is down."""
    if not URL: return None, "TRADEBOT_URL is not set on this service"
    if time.time() - _cache["at"] < ttl: return _cache["data"], _cache["error"]
    try:
        u = URL + "/api/trades" + ("?" + urllib.parse.urlencode({"token": TOKEN}) if TOKEN else "")
        _cache.update(data=json.load(urllib.request.urlopen(u, timeout=10)), error=None)
    except Exception as e:
        _cache["error"] = f"worker unreachable: {type(e).__name__}"
    _cache["at"] = time.time()
    return _cache["data"], _cache["error"]

def _n(v, f="{:,.2f}", none="-"): return none if v is None or v == "" else f.format(float(v))
def _px(v):
    if v is None or v == "": return "-"
    v = float(v); return f"{v:,.5f}" if abs(v) < 1 else f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}"
def _cls(v): return "" if v in (None, "") else ("pos" if float(v) > 0 else "neg" if float(v) < 0 else "")

CSS = """:root{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1a;--mute:#6b6b66;--line:#e4e4df;--pos:#0f7b4a;--neg:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1e1e1c;--ink:#ecece8;--mute:#9a9a93;--line:#2e2e2b;--pos:#5fd49b;--neg:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:22px 0 8px}.sub,.mute{color:var(--mute);font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin:14px 0}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px}
.card b{display:block;font-size:19px;font-variant-numeric:tabular-nums}.wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;background:var(--card);border:1px solid var(--line)}
th,td{padding:6px 10px;text-align:left;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums;white-space:nowrap}th{color:var(--mute);font-weight:500}.pos{color:var(--pos)}.neg{color:var(--neg)}
.warn{background:var(--card);border:1px solid var(--neg);border-radius:12px;padding:8px 14px;margin:10px 0;color:var(--neg)}"""

def render(data, error, nav=""):
    e = html.escape
    body = [f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><meta http-equiv=refresh content=60><title>Paper trading</title><style>{CSS}</style></head><body><main>{nav}<h1>Paper trading</h1>"]
    if error: body.append(f"<div class=warn>{e(error)}{' (showing the last snapshot)' if data else ''}</div>")
    if not data:
        body.append("<p class=sub>No data yet. Start the tradebot worker and set TRADEBOT_URL on this service.</p></main></body></html>"); return "".join(body)
    d = data; a = d["stats"]["all"]
    body.append(f"<div class=sub>Simulated fills only, no orders sent. Mode {e(str(d['mode']))}, {d['symbols']} coins, updated {e(d['updated'])} UTC.</div>")
    if d.get("halt"): body.append(f"<div class=warn>HALTED: {e(d['halt'])}</div>")
    card = lambda t, v, c="": f"<div class=card><span class=mute>{t}</span><b class='{c}'>{v}</b></div>"
    body.append("<div class=cards>" + card("Equity (USDT)", _n(d["equity"])) + card("Today", _n(d["day_pnl"], "{:+,.2f}"), _cls(d["day_pnl"])) +
                card("Total R", _n(d["cum_r"], "{:+.2f}"), _cls(d["cum_r"])) + card("Peak R", _n(d["peak_r"], "{:+.2f}")) +
                card("Closed trades", str(a["trades"])) + card("Win rate", _n(a["win_pct"], "{:.0f}%")) + card("Avg R", _n(a["avg_r"], "{:+.2f}"), _cls(a["avg_r"])) + "</div>")
    body.append("<h2>Open and pending</h2><div class=wrap><table><tr><th>Strategy</th><th>Coin</th><th>Side</th><th>Status</th><th>Entry</th><th>Mark</th><th>Stop</th><th>Target</th><th>R now</th><th>Risk</th></tr>")
    for r in d["open"]:
        st = r["status"] + (f" ({float(r['filled']) * 100:.0f}% filled)" if r.get("filled") is not None and r["status"] == "open" else "")
        body.append(f"<tr><td>{e(r['name'])}</td><td><a href='https://www.tradingview.com/chart/?symbol=MEXC:{e(r['coin'])}USDT.P' target=_blank rel=noopener>{e(r['coin'])}</a></td><td>{r['side']}</td><td>{e(st)}</td>"
                    f"<td>{_px(r['entry'] or r['planned_entry'])}</td><td>{_px(r['mark'])}</td><td>{_px(r['stop'])}</td><td>{_px(r['target'])}</td>"
                    f"<td class='{_cls(r['r_now'])}'>{_n(r['r_now'], '{:+.2f}')}</td><td>{_n(r['risk_pct'], '{:.2f}%')}</td></tr>")
    if not d["open"]: body.append("<tr><td colspan=10 class=mute>Nothing open. Setups are rare: a few per week across the 25 coins.</td></tr>")
    body.append("</table></div><h2>By strategy</h2><div class=wrap><table><tr><th>Strategy</th><th>Trades</th><th>Win</th><th>Avg R</th><th>Total R</th></tr>")
    for k, name in (("swing", "Trend Pullback Swing"), ("ladder", "Sweep Reversal Ladder")):
        s = d["stats"][k]; body.append(f"<tr><td>{name}</td><td>{s['trades']}</td><td>{_n(s['win_pct'], '{:.0f}%')}</td><td class='{_cls(s['avg_r'])}'>{_n(s['avg_r'], '{:+.2f}')}</td><td class='{_cls(s['total_r'])}'>{_n(s['total_r'], '{:+.1f}')}</td></tr>")
    body.append("</table></div><h2>Recent closed trades</h2><div class=wrap><table><tr><th>Closed</th><th>Strategy</th><th>Coin</th><th>Side</th><th>Entry</th><th>Exit</th><th>Why</th><th>PnL</th><th>R</th></tr>")
    for t in d["recent"]:
        body.append(f"<tr><td>{e(str(t['closed_at'])[:16].replace('T', ' '))}</td><td>{e(t['strategy'])}</td><td>{e(t['coin'])}</td><td>{e(t['side'])}</td><td>{_px(t['entry'])}</td><td>{_px(t['exit_price'])}</td><td>{e(t['exit_reason'])}</td>"
                    f"<td class='{_cls(t['pnl_usd'])}'>{_n(t['pnl_usd'], '{:+,.2f}')}</td><td class='{_cls(t['r'])}'>{_n(t['r'], '{:+.2f}')}</td></tr>")
    if not d["recent"]: body.append("<tr><td colspan=9 class=mute>No closed trades yet.</td></tr>")
    body.append("</table></div><p class=sub>Basis: Trend Pullback Swing +0.29R per trade over 4 years; Sweep Reversal Ladder about +0.43R from one year (an upper estimate). Costs here are slightly harsher than the backtests. Not advice.</p></main></body></html>")
    return "".join(body)
