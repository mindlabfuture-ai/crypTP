"""Deterministic risk controls. Never delegated to a model. Every new entry (swing fill, ladder placement) goes through `RiskManager.approve`."""
from __future__ import annotations

from pathlib import Path

from .config import Settings
from .model import Pos


class RiskManager:
    def __init__(self, s: Settings):
        self.s, self.kill = s, Path(s.kill_file)

    def halted(self, st: "State") -> str | None:
        if self.kill.exists():
            return f"kill file {self.kill} present"
        return st.halt or None

    def day_cap_hit(self, st: "State") -> bool:
        cap = self.s.risk.max_trades_per_day
        return cap > 0 and st.day_entries >= cap

    def approve(self, st: "State", coin: str, risk_pct: float, entry: float, stop: float, ignore: Pos | None = None) -> tuple[float, str]:
        """Returns (quantity, why). Quantity 0 means the entry is refused and `why` says which limit blocked it.
        Not checked here: the per-day trade cap, which counts a signal once when it is registered (see Engine.day_cap_hit), not again at its fill."""
        r = self.s.risk
        why = self.halted(st)
        if why:
            return 0.0, why
        eq = st.equity
        if st.day_pnl <= -r.max_daily_loss_pct / 100 * st.day_start_equity:
            return 0.0, f"daily loss limit hit ({st.day_pnl:+.2f} USDT)"
        active = [p for p in st.positions if p.active and p is not ignore]
        if any(p.coin == coin for p in active):
            return 0.0, "coin already has a position or pending ladder"
        if len(active) >= r.max_open_positions:
            return 0.0, f"max open positions ({r.max_open_positions})"
        per_unit = abs(entry - stop)
        if per_unit <= 0 or entry <= 0:
            return 0.0, "invalid stop distance"
        fixed = r.fixed_notional_usd
        risk_usd = fixed / entry * per_unit if fixed > 0 else eq * risk_pct / 100
        if sum(p.risk_usd for p in active) + risk_usd > eq * r.max_open_risk_pct / 100 + 1e-9:
            return 0.0, f"open risk limit ({r.max_open_risk_pct}% of equity)"
        qty = fixed / entry if fixed > 0 else risk_usd / per_unit
        qty = min(qty, eq * r.max_leverage / entry)                     # per-position leverage cap shrinks the size, never the stop
        gross = sum(p.qty * (p.entry or p.ref_price) for p in active)
        room = eq * r.max_gross_leverage - gross
        if room <= 0:
            return 0.0, f"gross leverage limit ({r.max_gross_leverage}x)"
        qty = min(qty, room / entry)
        return qty, "ok"

    def check_drawdown(self, st: "State") -> str | None:
        """Halt new entries when cumulative R falls max_drawdown_r below its peak. Clear with `tradebot resume`."""
        dd = st.peak_r - st.cum_r
        if dd >= self.s.risk.max_drawdown_r and not st.halt:
            st.halt = f"drawdown {dd:.1f}R from peak (limit {self.s.risk.max_drawdown_r}R): re-evaluate before resuming"
            return st.halt
        return None
