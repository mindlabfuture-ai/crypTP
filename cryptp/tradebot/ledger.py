"""Paper ledger for the financial analyst (cryptp/analyst.py, PR #14): JSONL with deposit, mark and trade events.

The file is rewritten atomically after every cycle from the agent's own records (closed trades kept in closed_trades.jsonl, open ones from the
state), so a trade is never counted twice when it moves from open to closed. A trade's `id` is the setup id the orchestrator sees.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from .config import Costs
from .model import Pos
from .setups import STRATEGY_NAMES


def trade_event(p: Pos, costs: Costs) -> dict | None:
    """Ledger `trade` event for a position with at least one fill (None while only resting orders exist)."""
    qty = p.qty if p.strategy == "swing" else p.filled_qty
    if p.entry is None or qty <= 0:
        return None
    d = p.side
    ev = dict(type="trade", id=p.id, strategy=STRATEGY_NAMES[p.strategy], symbol=f"{p.coin}/USDT:USDT", side="long" if d > 0 else "short",
              qty=qty, entry_ts=p.opened_at, ts=p.opened_at, entry_px=p.entry, stop_px=p.stop,
              entry_liquidity="taker" if p.strategy == "swing" else "maker")
    if p.strategy == "swing":
        ev["intended_entry_px"] = p.entry / (1 + d * costs.slippage_bps / 10_000)       # the open before slippage
    if p.exit_price is not None:
        fee_exit = qty * p.exit_price * costs.fee_rate
        ev.update(exit_ts=p.closed_at, ts=p.closed_at, exit_px=p.exit_price, exit_liquidity="maker" if p.exit_reason == "target" else "taker",
                  fee_exit=fee_exit, fee_entry=max(0.0, p.fees_usd - fee_exit))
        if p.exit_reason == "stop":
            ev["intended_exit_px"] = p.stop
    return ev


class Ledger:
    def __init__(self, path: str, state_dir: str | Path, costs: Costs):
        self.path, self.dir, self.costs = Path(path), Path(state_dir), costs
        self.closed = self.dir / "closed_trades.jsonl"

    def add_closed(self, p: Pos) -> None:
        ev = trade_event(p, self.costs)
        if ev:
            with self.closed.open("a") as fh:
                fh.write(json.dumps(ev) + "\n")

    def write(self, st, marks: dict[str, float]) -> None:
        lines = [dict(type="deposit", ts=st.created, amount=st.start_equity, note="initial paper equity")]
        if self.closed.exists():
            lines += [json.loads(x) for x in self.closed.read_text().splitlines() if x.strip()]
        now = pd.Timestamp.now(tz="UTC").isoformat()
        for p in st.positions:
            ev = trade_event(p, self.costs) if p.active else None
            if ev:
                lines.append(ev)
                if p.coin in marks:
                    lines.append(dict(type="mark", ts=now, symbol=ev["symbol"], px=marks[p.coin]))
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text("".join(json.dumps(x) + "\n" for x in lines))
        os.replace(tmp, self.path)
