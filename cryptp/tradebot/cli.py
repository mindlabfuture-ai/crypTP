"""python -m cryptp.tradebot  run | once | status | resume   (paper by default)"""
from __future__ import annotations

import argparse
import csv
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import load_settings
from .data import MarketData
from .engine import Engine
from .state import State


def build_engine(a, s) -> Engine:
    st = State.load(s.state_dir, s.equity)
    md = MarketData()
    broker = None
    if a.venue == "mexc":
        from .live import LiveBroker
        broker = LiveBroker(s, armed=True)
    elif a.venue == "bybit-demo":
        from .live import BybitDemoBroker
        broker = BybitDemoBroker(s, armed=True)
    eng = Engine(s, st, md.m15, md.h4, broker=broker)
    if s.orchestrator_allowed and (getattr(a, "orchestrator", False) or os.getenv("ORCHESTRATOR_ENABLED", "").lower() == "yes"):
        from ..fundamentals import FundamentalsService
        from ..orchestrator import Orchestrator, make_reviewer, portfolio_state
        fund = FundamentalsService()
        orch = Orchestrator(log_path=Path(s.state_dir) / "orchestrator.jsonl", kill_file=s.kill_file)    # allow_live stays False: live setups are skipped
        eng.reviewer = make_reviewer(orch, lambda setup: fund.get_context(setup["symbol"]), lambda: portfolio_state(eng.st))
    return eng


def seconds_to_next_bar(now: float | None = None, offset: int = 20) -> float:
    now = now or time.time()
    return (900 - now % 900) + offset                       # a few seconds after each 15m close so the candle is final


def status(s) -> str:
    st = State.load(s.state_dir, s.equity)
    out = [f"equity {st.equity:,.2f} USDT (start {st.start_equity:,.2f})  today {st.day_pnl:+.2f}  cumulative {st.cum_r:+.1f}R  peak {st.peak_r:+.1f}R",
           f"HALTED: {st.halt}" if st.halt else "not halted", f"open/pending: {sum(p.active for p in st.positions)}"]
    for p in st.positions:
        out.append(f"  {p.strategy:<6} {p.coin:<7} {'LONG' if p.side > 0 else 'SHORT':<5} {p.status:<8} stop {p.stop:.6g} entry {p.entry or p.ref_price:.6g}"
                   f" target {p.target or 0:.6g} risk {p.risk_pct:.2f}%")
    f = Path(s.state_dir) / "trades.csv"
    if f.exists():
        rows = list(csv.DictReader(f.open()))
        for name in ("swing", "ladder", None):
            rs = [float(r["r"]) for r in rows if name is None or r["strategy"] == name]
            if rs:
                wins = sum(r > 0 for r in rs)
                out.append(f"{name or 'all':<6} trades {len(rs):>4}  win {wins / len(rs):.0%}  avg {sum(rs) / len(rs):+.2f}R  total {sum(rs):+.1f}R")
    return "\n".join(out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m cryptp.tradebot", description=__doc__)
    ap.add_argument("cmd", choices=["run", "once", "status", "resume"])
    ap.add_argument("--config", default=None, help="settings file (default tradebot.yaml if present)")
    ap.add_argument("--venue", choices=["paper", "bybit-demo", "mexc"], default="paper",
                    help="paper (default, simulated only) | bybit-demo (orders on Bybit Demo Trading, needs BYBIT_DEMO_API_KEY/SECRET) | "
                         "mexc (REAL orders; also needs live.enabled, CRYPTP_LIVE=yes, MEXC_API_KEY/SECRET)")
    ap.add_argument("--live", action="store_true", help="alias for --venue mexc")
    ap.add_argument("--orchestrator", action="store_true",
                    help="have Claude Opus review every setup against the news/calendar before entry (needs ANTHROPIC_API_KEY; or env ORCHESTRATOR_ENABLED=yes)")
    ap.add_argument("--serve", action="store_true", help="also serve /api/trades and /healthz on $PORT (Railway worker); TRADEBOT_TOKEN requires ?token=")
    a = ap.parse_args(argv)
    if a.live:
        a.venue = "mexc"
    s = load_settings(a.config)
    if a.cmd == "status":
        print(status(s))
        return
    if a.cmd == "resume":
        st = State.load(s.state_dir, s.equity)
        st.halt, st.peak_r = "", st.cum_r
        st.save()
        print("halt cleared; drawdown peak reset to the current cumulative R")
        return
    eng = build_engine(a, s)
    mode = {"paper": "paper", "bybit-demo": "BYBIT DEMO", "mexc": "LIVE MEXC"}[a.venue]
    eng.mode = mode.lower()
    if eng.reviewer:
        eng.st.log("orchestrator ON: every setup is reviewed by Claude Opus (skip on any error)")
    if a.serve:
        from .status import serve
        port = int(os.getenv("PORT", "8080"))
        from .dashboard import NewsCache, build_dashboard, render
        news = NewsCache()

        def dash():
            d = build_dashboard(s, news)
            return render(d), d
        serve(Path(s.state_dir) / "status.json", port, os.getenv("TRADEBOT_TOKEN", ""), dash)
        eng.st.log(f"serving the dashboard (/) and /api/trades on port {port}" + (" (token required)" if os.getenv("TRADEBOT_TOKEN") else ""))
    eng.st.log(f"tradebot {mode}: {"auto watchlist" if s.symbols == "auto" else str(len(s.symbols)) + " coins"}, swing {s.swing.enabled}, ladder {s.ladder.enabled}, equity {eng.st.equity:,.2f}")
    while True:
        stats = eng.cycle(datetime.now(timezone.utc))
        eng.st.log(f"cycle done {stats}")
        if a.cmd == "once":
            return
        time.sleep(seconds_to_next_bar())


if __name__ == "__main__":
    main()
