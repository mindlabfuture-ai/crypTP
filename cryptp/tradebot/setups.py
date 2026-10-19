"""Setup dicts in the plain format the orchestrator agent expects (docs/ORCHESTRATOR.md on the orchestrator branch):
{id, strategy, symbol, side, entry, stop, targets[], risk_pct, size_usd, mode, rationale, ts}. Extra keys (levels, weights, ...) are allowed."""
from __future__ import annotations

from datetime import datetime, timezone

STRATEGY_NAMES = {"swing": "trend_pullback_swing", "ladder": "sweep_reversal_ladder", "ab": "strategy_ab"}


def make_setup(pos_id: str, strategy: str, coin: str, side: int, entry: float, stop: float, targets: list[float], risk_pct: float,
               size_usd: float, rationale: str, **extra) -> dict:
    return dict(id=pos_id, strategy=STRATEGY_NAMES[strategy], symbol=f"{coin}/USDT:USDT", side="long" if side > 0 else "short",
                entry=entry, stop=stop, targets=targets, risk_pct=risk_pct, size_usd=size_usd, mode="paper", rationale=rationale,
                ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), **extra)
