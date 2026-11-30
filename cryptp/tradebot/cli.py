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


def build_engine(a, s, md: MarketData | None = None, venue: str | None = None) -> Engine:
    st = State.load(s.state_dir, s.equity)
    md = md or MarketData()
    venue = venue or a.venue
    broker = None
    if venue == "mexc":
        from .live import LiveBroker
        broker = LiveBroker(s, armed=True)
    elif venue == "bybit-demo":
        from .live import BybitDemoBroker
        broker = BybitDemoBroker(s, armed=True)
    elif venue == "velotrade":
        from .velotrade import VelotradeBroker
        broker = VelotradeBroker(s, armed=True)
    from .notify import from_env
    eng = Engine(s, st, md.m15, md.h4, broker=broker, funding=md.funding, notify=from_env())
    if s.orchestrator_allowed and (getattr(a, "orchestrator", False) or os.getenv("ORCHESTRATOR_ENABLED", "").lower() == "yes"):
        from ..fundamentals import FundamentalsService
        from ..orchestrator import Orchestrator, make_reviewer, portfolio_state
        fund = FundamentalsService()
        orch = Orchestrator(log_path=Path(s.state_dir) / "orchestrator.jsonl", kill_file=s.kill_file)    # allow_live stays False: live setups are skipped
        eng.reviewer = make_reviewer(orch, lambda setup: fund.get_context(setup["symbol"]), lambda: portfolio_state(eng.st))
    return eng


def companions(a, s, md: MarketData) -> list[tuple[str, Engine]]:
    """Extra paper-only instances run in this process (--also FILE, repeatable, or env TRADEBOT_ALSO=a.yaml,b.yaml). Each has its own settings, state directory
    (a sibling of the main one, named after the file), equity, ledger and dashboard, and shares only this process's market data. Never live, never a broker."""
    paths = list(getattr(a, "also", None) or []) + [x.strip() for x in os.getenv("TRADEBOT_ALSO", "").split(",") if x.strip()]
    out = []
    for p in paths:
        s2 = load_settings(p, env_state_dir=False)
        s2.state_dir = str(Path(s.state_dir).parent / Path(p).stem)
        s2.live.enabled = False
        out.append((Path(p).stem, build_engine(a, s2, md=md, venue="paper")))
    return out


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
        for name in ("swing", "ladder", "ab", None):
            rs = [float(r["r"]) for r in rows if name is None or r["strategy"] == name]
            if rs:
                wins = sum(r > 0 for r in rs)
                out.append(f"{name or 'all':<6} trades {len(rs):>4}  win {wins / len(rs):.0%}  avg {sum(rs) / len(rs):+.2f}R  total {sum(rs):+.1f}R")
    return "\n".join(out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m cryptp.tradebot", description=__doc__)
    ap.add_argument("cmd", choices=["run", "once", "status", "resume"])
    ap.add_argument("--config", default=None, help="settings file (default tradebot.yaml if present)")
    ap.add_argument("--venue", choices=["paper", "bybit-demo", "velotrade", "mexc"], default="paper",
                    help="paper (default, simulated only) | velotrade (prop-firm DXtrade account; DRY-RUN unless VELOTRADE_SEND_ORDERS=yes; needs VELOTRADE_USERNAME/PASSWORD) | bybit-demo (orders on Bybit Demo Trading, needs BYBIT_DEMO_API_KEY/SECRET) | "
                         "mexc (REAL orders; also needs live.enabled, CRYPTP_LIVE=yes, MEXC_API_KEY/SECRET)")
    ap.add_argument("--live", action="store_true", help="alias for --venue mexc")
    ap.add_argument("--orchestrator", action="store_true",
                    help="have Claude Opus review every setup against the news/calendar before entry (needs ANTHROPIC_API_KEY; or env ORCHESTRATOR_ENABLED=yes)")
    ap.add_argument("--also", action="append", default=[], metavar="FILE",
                    help="also run this settings file as a separate paper-only instance in this process (own state, equity and dashboard under /<file name>/)")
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
    md = MarketData()
    eng = build_engine(a, s, md=md)
    extra = companions(a, s, md) if a.cmd != "status" else []
    mode = {"paper": "paper", "bybit-demo": "BYBIT DEMO", "velotrade": "VELOTRADE", "mexc": "LIVE MEXC"}[a.venue]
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
        def companion_dash(s2):
            def f():
                d = build_dashboard(s2, news)
                return render(d), d
            return f
        extras = {name: (Path(e.s.state_dir) / "status.json", companion_dash(e.s)) for name, e in extra}
        serve(Path(s.state_dir) / "status.json", port, os.getenv("TRADEBOT_TOKEN", ""), dash, extras)
        eng.st.log(f"serving the dashboard (/) and /api/trades on port {port}" + (" (token required)" if os.getenv("TRADEBOT_TOKEN") else ""))
    eng.st.log(f"tradebot {mode}: {"auto watchlist" if s.symbols == "auto" else str(len(s.symbols)) + " coins"}, swing {s.swing.enabled}, ladder {s.ladder.enabled}, ab {s.ab.enabled}, equity {eng.st.equity:,.2f}")
    for name, e in extra:
        e.mode = "paper"
        e.st.log(f"companion instance '{name}' (paper): {'auto watchlist' if e.s.symbols == 'auto' else str(len(e.s.symbols)) + ' coins'}, equity {e.st.equity:,.2f}")
    while True:
        stats = eng.cycle(datetime.now(timezone.utc))
        eng.st.log(f"cycle done {stats}")
        for name, e in extra:                                   # a failure in a companion must never stop the main agent
            try:
                e.st.log(f"[{name}] cycle done {e.cycle(datetime.now(timezone.utc))}")
            except Exception as ex:
                e.st.log(f"[{name}] cycle failed: {type(ex).__name__}: {str(ex)[:160]}")
        if a.cmd == "once":
            return
        time.sleep(seconds_to_next_bar())


if __name__ == "__main__":
    main()
