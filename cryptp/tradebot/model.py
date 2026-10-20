"""Position record shared by the simulator, state file and brokers. All times are UTC ISO strings so the state file is plain JSON."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

SWING, LADDER, AB = "swing", "ladder", "ab"
PENDING, OPEN, CLOSED, CANCELLED = "pending", "open", "closed", "cancelled"


@dataclass
class Pos:
    id: str
    strategy: str                     # swing | ladder | ab
    coin: str
    side: int                         # +1 long, -1 short
    status: str
    created: str
    stop: float
    rr: float
    risk_usd: float                   # budget if fully filled (swing: fixed at fill); counted against the open-risk limit
    last_ts: str                      # open time of the last 15m candle already processed
    qty: float = 0.0                  # swing: filled size; ladder: planned size if every level fills
    risk_pct: float = 0.0             # % of equity this trade was sized to (after any orchestrator size-down)
    ref_price: float = 0.0            # swing: close of the signal candle; ladder: planned average entry
    # swing
    entry_after: str | None = None    # entry candle open (= close of the signal 4H candle)
    cap_close: str | None = None      # close the trade at this time at the latest
    min_risk_pct: float = 0.0
    # ladder
    levels: list[float] = field(default_factory=list)
    weights: list[float] = field(default_factory=list)
    filled: list[bool] = field(default_factory=list)
    far_edge: float | None = None
    valid_until: str | None = None    # last candle close at which levels may still fill
    first_fill: str | None = None
    cap_bars: int = 288
    # strategy AB (a one-level ladder with a fixed target)
    fixed_target: float | None = None
    size_mult: float = 1.0            # 2.0 when funding was negative at entry
    funding: float | None = None      # funding rate seen at entry (None = unknown)
    be_r: float = 0.0                 # move the stop to the entry once price is +be_r R in favour (0 = off)
    stop0: float | None = None        # the original stop, kept once the stop has moved to breakeven (R is measured against it)
    # result
    entry: float | None = None        # swing fill / ladder filled average
    opened_at: str | None = None
    target: float | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    closed_at: str | None = None
    pnl_usd: float = 0.0
    fees_usd: float = 0.0
    r: float | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Pos":
        return cls(**{k: v for k, v in d.items() if k in {f.name for f in fields(cls)}})

    @property
    def active(self) -> bool:
        return self.status in (PENDING, OPEN)

    @property
    def filled_qty(self) -> float:
        if self.strategy == SWING:
            return self.qty if self.status == OPEN else 0.0
        return sum(self.qty * w for w, f in zip(self.weights, self.filled) if f)
