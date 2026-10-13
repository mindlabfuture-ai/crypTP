"""Financial analyst: capital, exposure, PnL and trading costs from a paper-trade ledger. READ-ONLY: never places or changes orders.

Input is an append-only JSONL ledger (path: env CRYPTP_LEDGER, default paper_ledger.jsonl) that the trading agent writes and this module only reads.
One JSON object per line, ``type`` selects the event (times are ISO-8601 UTC; unknown keys are ignored):

  {"type":"deposit","ts":"2026-10-13T09:00:00Z","amount":1000,"note":"initial"}     # added funds (USDT)
  {"type":"withdrawal","ts":"...","amount":200}                                       # removed funds (USDT, positive number)
  {"type":"mark","ts":"...","symbol":"ETH/USDT:USDT","px":2450.5}                     # latest price, for unrealized PnL (last one wins)
  {"type":"trade","id":"t1","strategy":"trend","symbol":"ETH/USDT:USDT","side":"long","qty":0.5,   # qty in base coin
   "entry_ts":"...","entry_px":2400,"stop_px":2352,                                   # stop defines 1R
   "entry_liquidity":"maker","intended_entry_px":2399.5,                              # optional: slippage is measured against intended_*
   "exit_ts":"...","exit_px":2520,"exit_liquidity":"taker","intended_exit_px":2521,   # omit exit_* while the trade is open
   "fee_entry":0.24,"fee_exit":0.76,"funding_paid":0.3}                               # optional USDT overrides; negative funding = received

Costs not supplied on a trade are estimated from the MEXC fee schedule below and marked ``estimated`` so they are never mistaken for fills.
Fee rates are the standard MEXC USDT-M perpetual tiers (maker 0.02%, taker 0.06%); VERIFY against your account tier before relying on them.
"""
from __future__ import annotations

import html
import json
import math
from datetime import datetime, timezone
from pathlib import Path

DEFAULTS = dict(
    maker_fee=0.0002,          # MEXC USDT-M perp, regular tier (verify: VIP tiers and promotions differ)
    taker_fee=0.0006,
    slip_bps=2.0,              # assumed per-side slippage when no intended price is logged; taker side only (makers fill at their price)
    funding_8h=0.0001,         # assumed 0.01% per 8h when funding is not logged; positive = longs pay, shorts receive
    max_leverage=3.0,          # flag only
    max_open_risk_pct=2.0,     # flag only: summed risk-at-stop of open trades as % of equity
)


def _ts(s) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def load_ledger(path: str | Path) -> tuple[list[dict], list[str]]:
    """Read events. Bad lines are reported, not fatal: a half-written last line must not blank the report."""
    events, problems = [], []
    p = Path(path)
    if not p.exists():
        return events, [f"ledger not found: {p}"]
    for n, line in enumerate(p.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
            if not isinstance(ev, dict) or "type" not in ev:
                raise ValueError("no type")
            events.append(ev)
        except ValueError as e:
            problems.append(f"line {n}: {e}")
    return events, problems


def _side(t: dict) -> int:
    return 1 if str(t.get("side", "long")).lower() in ("long", "buy") else -1


def _slip_cost(t: dict, leg: str, cfg: dict) -> tuple[float, bool]:
    """Slippage in USDT for one leg. Measured vs the intended price when logged; assumed (taker legs only) otherwise."""
    qty = float(t["qty"])
    px, want = t.get(f"{leg}_px"), t.get(f"intended_{leg}_px")
    sgn = _side(t) * (1 if leg == "entry" else -1)              # +1 when a higher fill price hurts
    if px is not None and want is not None:
        return sgn * (float(px) - float(want)) * qty, False
    if px is not None and t.get(f"{leg}_liquidity", "taker") == "taker":
        return float(px) * qty * cfg["slip_bps"] / 10_000, True
    return 0.0, True


def analyse_trade(t: dict, cfg: dict, mark: float | None, now: datetime) -> dict:
    qty, entry = float(t["qty"]), float(t["entry_px"])
    stop = t.get("stop_px")
    risk = abs(entry - float(stop)) * qty if stop is not None else None
    closed = t.get("exit_px") is not None
    ref = float(t["exit_px"]) if closed else mark
    gross = _side(t) * (ref - entry) * qty if ref is not None else None
    est = []
    fee_in, fee_out = t.get("fee_entry"), t.get("fee_exit")
    if fee_in is None:
        fee_in = entry * qty * cfg["maker_fee" if t.get("entry_liquidity") == "maker" else "taker_fee"]
        est.append("fee_entry")
    if closed and fee_out is None:
        fee_out = float(t["exit_px"]) * qty * cfg["maker_fee" if t.get("exit_liquidity") == "maker" else "taker_fee"]
        est.append("fee_exit")
    fee_in, fee_out = float(fee_in), float(fee_out or 0.0)
    slip_in, e1 = _slip_cost(t, "entry", cfg)
    slip_out, e2 = _slip_cost(t, "exit", cfg) if closed else (0.0, False)
    if e1 and entry:
        est.append("slip_entry")
    if closed and e2:
        est.append("slip_exit")
    # Slippage is already inside the recorded fill prices, so it is NOT subtracted from PnL again; it is reported as a cost component.
    funding = t.get("funding_paid")
    t0, t1 = _ts(t.get("entry_ts")), _ts(t.get("exit_ts")) or now
    if funding is None:
        hours = max(0.0, (t1 - t0).total_seconds() / 3600) if t0 else 0.0
        funding = _side(t) * entry * qty * cfg["funding_8h"] * hours / 8
        est.append("funding")
    funding = float(funding)
    net = None if gross is None else gross - fee_in - fee_out - funding
    return dict(id=t.get("id"), strategy=t.get("strategy", "unknown"), symbol=t.get("symbol"), side="long" if _side(t) == 1 else "short",
                status="closed" if closed else "open", qty=qty, entry_px=entry, stop_px=stop, ref_px=ref, entry_ts=t.get("entry_ts"),
                exit_ts=t.get("exit_ts"), notional=entry * qty, risk=risk, gross=gross, fees=fee_in + fee_out, slippage=slip_in + slip_out,
                funding=funding, net=net, r_net=(net / risk) if net is not None and risk else None,
                r_gross=(gross / risk) if gross is not None and risk else None,
                cost_r=((fee_in + fee_out + funding) / risk) if risk else None, estimated=est)


def _group(trades: list[dict]) -> dict:
    cl = [x for x in trades if x["status"] == "closed"]
    rs = [x["r_net"] for x in cl if x["r_net"] is not None]
    return dict(closed=len(cl), open=len(trades) - len(cl), net=sum(x["net"] for x in cl), gross=sum(x["gross"] for x in cl),
                fees=sum(x["fees"] for x in cl), slippage=sum(x["slippage"] for x in cl), funding=sum(x["funding"] for x in cl),
                total_r=sum(rs), avg_r=(sum(rs) / len(rs)) if rs else None,
                win_pct=(100 * sum(r > 0 for r in rs) / len(rs)) if rs else None)


def build_report(events: list[dict], cfg: dict | None = None, marks: dict | None = None, now: datetime | None = None) -> dict:
    cfg = {**DEFAULTS, **(cfg or {})}
    now = now or datetime.now(timezone.utc)
    px = {}
    flows, raw_trades, warnings = [], [], []
    for ev in sorted(events, key=lambda e: str(e.get("ts") or e.get("entry_ts") or "")):
        k = ev["type"]
        try:
            if k in ("deposit", "withdrawal"):
                amt = float(ev["amount"])
                if amt < 0:
                    raise ValueError("amount must be positive")
                flows.append(dict(ts=ev.get("ts"), type=k, amount=amt if k == "deposit" else -amt, note=ev.get("note", "")))
            elif k == "mark":
                px[ev["symbol"]] = float(ev["px"])
            elif k == "trade":
                float(ev["qty"]), float(ev["entry_px"])
                raw_trades.append(ev)
        except (KeyError, ValueError, TypeError) as e:
            warnings.append(f"skipped bad {k} event ({type(e).__name__}: {e})")
    px.update(marks or {})
    trades = [analyse_trade(t, cfg, px.get(t.get("symbol")), now) for t in raw_trades]
    for t in trades:
        if t["status"] == "open" and t["ref_px"] is None:
            warnings.append(f"no mark price for open trade {t['id']} ({t['symbol']}): excluded from unrealized PnL")
        if t["risk"] is None:
            warnings.append(f"trade {t['id']} has no stop_px: R metrics unavailable")
    closed = [t for t in trades if t["status"] == "closed"]
    opened = [t for t in trades if t["status"] == "open"]
    funds = sum(f["amount"] for f in flows)
    realized = sum(t["net"] for t in closed)
    # Funding on open trades is already accrued in the account balance on the exchange; fees paid on entry are too.
    unrealized = sum(t["net"] for t in opened if t["net"] is not None)
    balance = funds + realized
    equity = balance + unrealized
    exposure = sum(t["notional"] for t in opened)
    open_risk = sum(t["risk"] or 0.0 for t in opened)
    lev = exposure / equity if equity > 0 else None
    risk_pct = 100 * open_risk / equity if equity > 0 else None
    if not flows:
        warnings.append("no deposit events: balance and equity are PnL-only")
    if equity <= 0 and (closed or opened):
        warnings.append("equity is zero or negative")
    if lev is not None and lev > cfg["max_leverage"]:
        warnings.append(f"open exposure is {lev:.2f}x equity (limit {cfg['max_leverage']:.1f}x)")
    if risk_pct is not None and risk_pct > cfg["max_open_risk_pct"]:
        warnings.append(f"open risk at stops is {risk_pct:.2f}% of equity (limit {cfg['max_open_risk_pct']:.1f}%)")
    by = {}
    for t in trades:
        by.setdefault(t["strategy"], []).append(t)
    gross = sum(t["gross"] for t in closed)
    costs = sum(t["fees"] + t["funding"] for t in closed)
    return dict(
        generated_at=now.strftime("%Y-%m-%d %H:%M UTC"), mode="paper (read-only)",
        capital=dict(deposited=sum(f["amount"] for f in flows if f["type"] == "deposit"),
                     withdrawn=-sum(f["amount"] for f in flows if f["type"] == "withdrawal"), net_funds=funds,
                     balance=balance, equity=equity, free_equity=equity - exposure / max(cfg["max_leverage"], 1e-9)),
        pnl=dict(realized=realized, unrealized=unrealized, total=realized + unrealized,
                 realized_r=sum(t["r_net"] for t in closed if t["r_net"] is not None),
                 unrealized_r=sum(t["r_net"] for t in opened if t["r_net"] is not None),
                 return_on_funds_pct=(100 * (realized + unrealized) / funds) if funds > 0 else None),
        exposure=dict(notional=exposure, leverage=lev, open_risk=open_risk, open_risk_pct=risk_pct, positions=len(opened)),
        costs=dict(fees=sum(t["fees"] for t in closed), funding=sum(t["funding"] for t in closed),
                   slippage=sum(t["slippage"] for t in closed), fees_open=sum(t["fees"] for t in opened),
                   cost_pct_of_gross=(100 * costs / gross) if gross > 0 else None,
                   avg_cost_r=(sum(t["cost_r"] for t in closed if t["cost_r"] is not None) /
                               max(1, sum(t["cost_r"] is not None for t in closed))) if closed else None,
                   note="slippage is already inside fill prices; fees and funding are deducted from PnL"),
        by_strategy={k: _group(v) for k, v in sorted(by.items())}, open_positions=opened, closed_trades=closed[-200:],
        flows=flows, warnings=warnings, assumptions=dict(cfg),
        estimated_trades=sum(bool(t["estimated"]) for t in trades))


def orchestrator_summary(path: str | Path | None) -> dict | None:
    """Count the orchestrator's decisions (state/orchestrator.jsonl: setup_id, action allow|size_down|skip, size_multiplier). Tolerant of format drift."""
    if not path or not Path(path).exists():
        return None
    by, mult = {}, []
    for line in Path(path).read_text().splitlines():
        try:
            d = json.loads(line)
            a = str(d.get("action", "")).lower()
            if a:
                by[a] = by.get(a, 0) + 1
                if a == "size_down" and d.get("size_multiplier") is not None:
                    mult.append(float(d["size_multiplier"]))
        except (ValueError, TypeError, AttributeError):
            continue
    return dict(decisions=by, avg_size_multiplier=(sum(mult) / len(mult)) if mult else None)


def report_from_file(path: str | Path, cfg: dict | None = None, marks: dict | None = None, orch_path: str | Path | None = None) -> dict:
    events, problems = load_ledger(path)
    rep = build_report(events, cfg, marks)
    rep["warnings"] = problems + rep["warnings"]
    rep["ledger"] = str(path)
    rep["orchestrator"] = orchestrator_summary(orch_path)
    return rep


def _m(v, f="{:,.2f}", none="-"):
    return none if v is None or (isinstance(v, float) and math.isnan(v)) else f.format(v)


def render_text(rep: dict) -> str:
    c, p, x, k = rep["capital"], rep["pnl"], rep["exposure"], rep["costs"]
    out = [f"Financial analyst ({rep['mode']}) {rep['generated_at']}",
           f"Funds in {_m(c['deposited'])}  out {_m(c['withdrawn'])}  balance {_m(c['balance'])}  equity {_m(c['equity'])} USDT",
           f"PnL realized {_m(p['realized'], '{:+,.2f}')} ({_m(p['realized_r'], '{:+.2f}')}R)  unrealized {_m(p['unrealized'], '{:+,.2f}')} "
           f"({_m(p['unrealized_r'], '{:+.2f}')}R)",
           f"Exposure {_m(x['notional'])} USDT, {_m(x['leverage'], '{:.2f}')}x, {x['positions']} open, risk at stops {_m(x['open_risk_pct'], '{:.2f}')}% of equity",
           f"Costs fees {_m(k['fees'])}  funding {_m(k['funding'])}  slippage {_m(k['slippage'])}  avg cost/trade {_m(k['avg_cost_r'], '{:.2f}')}R"]
    out += [f"  {s}: {g['closed']} closed, net {_m(g['net'], '{:+,.2f}')}, {_m(g['total_r'], '{:+.2f}')}R" for s, g in rep["by_strategy"].items()]
    out += [f"WARNING {w}" for w in rep["warnings"]]
    return "\n".join(out)


def render_html(rep: dict) -> str:
    e = html.escape
    c, p, x, k = rep["capital"], rep["pnl"], rep["exposure"], rep["costs"]
    css = ("body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f7f7f5;color:#1c1c1a}main{max-width:1100px;margin:0 auto;padding:20px 16px}"
           "@media (prefers-color-scheme:dark){body{background:#141413;color:#ecece8}.card,table{background:#1e1e1c!important}td,th{border-color:#2e2e2b!important}}"
           "h1{font-size:20px;margin:0}h2{font-size:16px;margin:22px 0 6px}.sub{color:#6b6b66;font-size:13px}.card{background:#fff;border:1px solid #e4e4df;"
           "border-radius:12px;padding:12px 16px;margin:10px 0}table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}"
           "td,th{border-bottom:1px solid #e4e4df;padding:6px 8px;text-align:right}td:first-child,th:first-child{text-align:left}.wrap{overflow-x:auto}.warn{color:#b3261e}")
    strat = "".join(f"<tr><td>{e(s)}</td><td>{g['closed']}</td><td>{g['open']}</td><td>{_m(g['gross'], '{:+,.2f}')}</td><td>{_m(g['fees'])}</td>"
                    f"<td>{_m(g['funding'])}</td><td>{_m(g['slippage'])}</td><td>{_m(g['net'], '{:+,.2f}')}</td><td>{_m(g['total_r'], '{:+.2f}')}</td>"
                    f"<td>{_m(g['win_pct'], '{:.0f}%')}</td></tr>" for s, g in rep["by_strategy"].items())
    pos = "".join(f"<tr><td>{e(str(t['strategy']))}</td><td>{e(str(t['symbol']))}</td><td>{t['side']}</td><td>{_m(t['entry_px'], '{:.5g}')}</td>"
                  f"<td>{_m(t['ref_px'], '{:.5g}')}</td><td>{_m(t['notional'])}</td><td>{_m(t['risk'])}</td><td>{_m(t['net'], '{:+,.2f}')}</td>"
                  f"<td>{_m(t['r_net'], '{:+.2f}')}</td><td>{e(', '.join(t['estimated']) or '-')}</td></tr>" for t in rep["open_positions"])
    closed = "".join(f"<tr><td>{e(str(t['exit_ts'] or ''))}</td><td>{e(str(t['strategy']))}</td><td>{e(str(t['symbol']))}</td><td>{t['side']}</td>"
                     f"<td>{_m(t['gross'], '{:+,.2f}')}</td><td>{_m(t['fees'])}</td><td>{_m(t['funding'])}</td><td>{_m(t['slippage'])}</td>"
                     f"<td>{_m(t['net'], '{:+,.2f}')}</td><td>{_m(t['r_net'], '{:+.2f}')}</td><td>{e(', '.join(t['estimated']) or '-')}</td></tr>"
                     for t in reversed(rep["closed_trades"][-50:]))
    warn = "".join(f'<p class="warn">{e(w)}</p>' for w in rep["warnings"])
    a = rep["assumptions"]
    o = rep.get("orchestrator")
    orch = "" if not o else ('<div class="card">Orchestrator decisions: ' + e(", ".join(f"{k} {v}" for k, v in sorted(o["decisions"].items())) or "none")
                             + (f"; avg size-down multiplier {o['avg_size_multiplier']:.2f}" if o["avg_size_multiplier"] else "") + '</div>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="300"><title>Financial Analyst</title><style>{css}</style></head><body><main>'
            f'<h1>Financial analyst</h1><div class="sub">Paper ledger, read-only. USDT, R = risk at the stop. Updated {e(rep["generated_at"])}</div>{warn}'
            f'<div class="card">Balance <b>${_m(c["balance"])}</b> &nbsp; Equity <b>${_m(c["equity"])}</b> &nbsp; Funds in ${_m(c["deposited"])} / out '
            f'${_m(c["withdrawn"])} &nbsp; Return on funds {_m(p["return_on_funds_pct"], "{:+.1f}%")}</div>'
            f'<div class="card">Realized <b>{_m(p["realized"], "{:+,.2f}")}</b> ({_m(p["realized_r"], "{:+.2f}")} R) &nbsp; Unrealized '
            f'<b>{_m(p["unrealized"], "{:+,.2f}")}</b> ({_m(p["unrealized_r"], "{:+.2f}")} R)</div>'
            f'<div class="card">Open exposure ${_m(x["notional"])} ({_m(x["leverage"], "{:.2f}")}x equity, {x["positions"]} positions) &nbsp; '
            f'Risk at stops {_m(x["open_risk_pct"], "{:.2f}%")} of equity</div>'
            f'<div class="card">Costs on closed trades: fees <b>${_m(k["fees"])}</b>, funding <b>${_m(k["funding"])}</b>, slippage ${_m(k["slippage"])} '
            f'(already inside fills). Fees+funding eat {_m(k["cost_pct_of_gross"], "{:.0f}%")} of gross profit; avg {_m(k["avg_cost_r"], "{:.2f}")} R per trade.</div>'
            f'{orch}<h2>By strategy (closed)</h2><div class="wrap"><table><tr><th>strategy</th><th>closed</th><th>open</th><th>gross</th><th>fees</th><th>funding</th>'
            f'<th>slippage</th><th>net</th><th>R</th><th>win</th></tr>{strat}</table></div>'
            f'<h2>Open positions</h2><div class="wrap"><table><tr><th>strategy</th><th>symbol</th><th>side</th><th>entry</th><th>mark</th><th>notional</th>'
            f'<th>risk (1R)</th><th>uPnL</th><th>R</th><th>estimated</th></tr>{pos}</table></div>'
            f'<h2>Recent closed trades</h2><div class="wrap"><table><tr><th>exit</th><th>strategy</th><th>symbol</th><th>side</th><th>gross</th><th>fees</th>'
            f'<th>funding</th><th>slippage</th><th>net</th><th>R</th><th>estimated</th></tr>{closed}</table></div>'
            f'<p class="sub">Assumed where the ledger lacks actuals: maker {a["maker_fee"]*100:.3f}% / taker {a["taker_fee"]*100:.3f}% (MEXC USDT-M, verify your tier), '
            f'taker slippage {a["slip_bps"]:g} bps/side, funding {a["funding_8h"]*100:.3f}% per 8h. {rep["estimated_trades"]} trade(s) use at least one estimate.</p>'
            f'</main></body></html>')
