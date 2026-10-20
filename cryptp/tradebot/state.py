"""Persistent agent state: one JSON file (atomic writes), a closed-trades CSV and an event log. Safe to kill and restart at any time."""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .model import CLOSED, Pos

AB_COLS = ["id", "coin", "side", "opened_at", "closed_at", "entry", "exit_price", "exit_reason", "r", "size_mult", "funding", "pnl_usd", "rr_planned"]
TRADE_COLS = ["id", "strategy", "coin", "side", "opened_at", "closed_at", "entry", "exit_price", "exit_reason", "qty", "pnl_usd", "fees_usd", "r"]


@dataclass
class State:
    dir: Path
    equity: float
    start_equity: float
    day: str = ""
    day_start_equity: float = 0.0
    day_pnl: float = 0.0
    day_entries: int = 0
    cum_r: float = 0.0
    peak_r: float = 0.0
    halt: str = ""
    created: str = ""
    seen: list[str] = field(default_factory=list)
    positions: list[Pos] = field(default_factory=list)
    ab_results: list[bool] = field(default_factory=list)   # last Strategy AB closes in order, True = win (R > 0); drives the streak risk rule

    @classmethod
    def load(cls, dir_: str, equity: float) -> "State":
        d = Path(dir_)
        d.mkdir(parents=True, exist_ok=True)
        f = d / "state.json"
        if not f.exists():
            return cls(d, equity, equity, day_start_equity=equity, created=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        raw = json.loads(f.read_text())
        pos = [Pos.from_dict(p) for p in raw.pop("positions", [])]
        return cls(dir=d, positions=pos, **raw)

    def save(self) -> None:
        raw = {k: v for k, v in self.__dict__.items() if k not in ("dir", "positions")}
        raw["positions"] = [p.to_dict() for p in self.positions if p.active]       # closed trades live in trades.csv
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(raw, indent=1))
        os.replace(tmp, self.dir / "state.json")

    def roll_day(self, now: datetime) -> None:
        today = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.day_start_equity, self.day_pnl, self.day_entries = today, self.equity, 0.0, 0

    def record_close(self, p: Pos) -> None:
        self.equity += p.pnl_usd
        self.day_pnl += p.pnl_usd
        self.cum_r += p.r or 0.0
        self.peak_r = max(self.peak_r, self.cum_r)
        if p.strategy == "ab":
            self.ab_results = (self.ab_results + [(p.r or 0.0) > 0])[-10:]
        f = self.dir / "trades.csv"
        new = not f.exists()
        with f.open("a", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(TRADE_COLS)
            w.writerow([p.id, p.strategy, p.coin, "long" if p.side > 0 else "short", p.opened_at, p.closed_at, p.entry, p.exit_price,
                        p.exit_reason, round(p.filled_qty or p.qty, 8), round(p.pnl_usd, 4), round(p.fees_usd, 4), round(p.r or 0.0, 4)])

        if p.strategy == "ab":                                  # Strategy AB report: R split by the funding rule (read by status.build_status)
            g = self.dir / "ab_trades.csv"
            new = not g.exists()
            with g.open("a", newline="") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(AB_COLS)
                w.writerow([p.id, p.coin, "long" if p.side > 0 else "short", p.opened_at, p.closed_at, p.entry, p.exit_price, p.exit_reason, round(p.r or 0.0, 4), p.size_mult,
                            "" if p.funding is None else p.funding, round(p.pnl_usd, 4), round(p.rr, 2)])

    def log(self, msg: str) -> None:
        line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}Z {msg}"
        print(line, flush=True)
        with (self.dir / "events.log").open("a") as fh:
            fh.write(line + "\n")
