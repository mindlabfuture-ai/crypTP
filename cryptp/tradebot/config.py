"""Agent settings. Defaults are the strategy specs and conservative risk limits; override in tradebot.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

import yaml

from ..candd import SYMBOLS  # noqa: F401  (the 25 coins both strategies were backtested on)


@dataclass
class Risk:
    swing_risk_pct: float = 0.20          # % of equity risked per Trend Pullback Swing trade (spec: 0.1 to 0.25)
    ladder_risk_pct: float = 0.20         # % of equity risked per Sweep Reversal Ladder if every level fills
    ab_risk_pct: float = 0.25             # % of equity risked per Strategy AB trade (doubled by the funding rule when funding < 0)
    max_daily_loss_pct: float = 1.0       # no new entries once realized loss since 00:00 UTC reaches this % of day-start equity
    max_open_positions: int = 6           # open + pending ladders, both strategies together
    max_open_risk_pct: float = 1.5        # sum of risk budgets of everything open or pending
    max_leverage: float = 3.0             # cap on one position's notional / equity (shrinks the size, never the stop)
    max_gross_leverage: float = 4.0       # cap on total notional of open + pending / equity
    max_drawdown_r: float = 15.0          # peak-to-trough of cumulative R: halt new entries (spec: re-evaluate past 15R)
    min_trades_halt_check: int = 1
    max_trades_per_day: int = 0           # 0 = no cap; else at most this many new entries per UTC day (a hard limit)
    fixed_notional_usd: float = 0.0       # 0 = size from risk_pct; else every position is exactly this many USDT of notional (a hard limit)


@dataclass
class Costs:
    fee_rate: float = 0.0003              # per side, fraction of notional (backtests used 0.06% round trip)
    slippage_bps: float = 5.0             # against market and stop exits, bps of price (backtests: 0.05% per side)


@dataclass
class Swing:
    enabled: bool = True
    rr: float = 5.0
    cap_bars: int = 144                   # 4H bars (24 days)
    cross_window: int = 120
    pullback_bars: int = 8
    pullback_tol_atr: float = 0.25
    breakout_bars: int = 3
    stop_bars: int = 5
    stop_buf_atr: float = 0.3
    min_risk_pct: float = 0.2             # skip if the stop is closer than this % of price
    allow_long: bool = True
    allow_short: bool = True


@dataclass
class Ladder:
    enabled: bool = True
    allow_long: bool = True
    allow_short: bool = True
    grace_minutes: int = 10               # a ladder is only placed if the FVG bar closed this recently (no back-filled entries)


@dataclass
class Ab:
    """Strategy AB (cryptp/ab.py): 4H FVG demand zone + structure break, limit at the zone midpoint. Off by default; run it as its own instance (strategy-ab.yaml)."""
    enabled: bool = False
    allow_long: bool = True
    allow_short: bool = True              # the short mirror (backtest: +0.41R per trade, best in down markets)
    nmaj: int = 5
    valid_bars: int = 20                  # 4H bars the limit order stays valid after arming
    cap_bars: int = 100                   # 4H bars a filled trade may stay open
    min_rr: float = 2.5
    buf_atr: float = 0.1
    funding_boost: bool = True            # LONGS only: size x funding_mult when the current funding rate is negative (backtest: this is where the long edge is)
    funding_mult: float = 2.0
    long_risk_mult: float = 1.0           # size dial: scales the risk of LONG orders (0.5 = half size, 0 = no longs); applies on top of the streak step and the funding boost
    short_risk_mult: float = 1.0          # size dial: the same for SHORT orders
    streak_len: int = 2                   # closed AB trades in a row that change the risk
    risk_after_losses_pct: float = 0.0    # risk per trade after streak_len losses in a row (R <= 0); 0 = no change (backtest: 1% under a 2% base is the safer direction)
    risk_after_wins_pct: float = 0.0      # risk per trade after streak_len wins in a row; 0 = no change
    breakeven_r: float = 1.0              # stop to breakeven once +1R in favour, target kept (backtest: drawdown 26R -> 12R, +0.34R -> +0.40R per trade); 0 = off
    grace_minutes: int = 30               # an order is only placed if the arming 4H candle closed this recently


@dataclass
class Live:
    enabled: bool = False                 # switch 1 of 4 (also needs CRYPTP_LIVE=yes, MEXC keys, --live)
    max_order_usd: float = 50.0           # hard cap on the notional of any single order
    leverage: int = 2
    margin_mode: str = "isolated"


@dataclass
class Universe:
    top: int = 150                        # same rule as the crossboard dashboards: top N MEXC USDT perps by 24h turnover
    min_volume_usd: float = 2_000_000
    refresh_minutes: int = 60             # how often the list is rebuilt (open positions are always kept in the scan)
    exclude: list[str] = field(default_factory=lambda: ["XAUT", "PAXG", "NAS100", "SP500", "SPX500", "US500"])     # tokenized gold and indices on top of candd.NONCRYPTO


@dataclass
class Settings:
    symbols: list[str] | str = "auto"     # "auto" = the dashboards' watchlist (universe below); or a fixed list of coins, e.g. the 25 backtested ones
    universe: Universe = field(default_factory=Universe)
    equity: float = 1000.0                # paper starting equity (USDT)
    state_dir: str = "state/tradebot"
    kill_file: str = "KILL"
    ledger_path: str = ""               # analyst ledger; empty = env CRYPTP_LEDGER or paper_ledger.jsonl
    ledger_in_state: bool = False       # keep the ledger inside state_dir (an instance that must share nothing with another)
    scorecard: bool = False             # show the R scorecard (avg R with error range, win rate vs breakeven, drawdown) on the dashboard
    title: str = "Paper trading monitor"  # dashboard heading
    orchestrator_allowed: bool = True   # False: ignore ORCHESTRATOR_ENABLED / --orchestrator (no BRAINER review of this instance's entries)
    risk: Risk = field(default_factory=Risk)
    costs: Costs = field(default_factory=Costs)
    swing: Swing = field(default_factory=Swing)
    ladder: Ladder = field(default_factory=Ladder)
    ab: Ab = field(default_factory=Ab)
    live: Live = field(default_factory=Live)


def ledger_file(s: Settings) -> str:
    if s.ledger_path:
        return s.ledger_path
    if s.ledger_in_state:
        return str(Path(s.state_dir) / "paper_ledger.jsonl")
    return os.getenv("CRYPTP_LEDGER", "paper_ledger.jsonl")


def _fill(obj, data: dict):
    for f in fields(obj):
        if f.name not in data:
            continue
        cur = getattr(obj, f.name)
        if is_dataclass(cur):
            _fill(cur, data[f.name] or {})
        else:
            setattr(obj, f.name, data[f.name])
    unknown = set(data) - {f.name for f in fields(obj)}
    if unknown:
        raise ValueError(f"unknown setting(s) {sorted(unknown)} in {type(obj).__name__}")


def load_settings(path: str | None = None, env_state_dir: bool = True) -> Settings:
    s = Settings()
    p = Path(path or "tradebot.yaml")
    if p.exists():
        _fill(s, yaml.safe_load(p.read_text()) or {})
    elif path:
        raise FileNotFoundError(path)
    if env_state_dir and os.getenv("TRADEBOT_STATE_DIR"):               # a mounted volume on Railway
        s.state_dir = os.environ["TRADEBOT_STATE_DIR"]
    return s
