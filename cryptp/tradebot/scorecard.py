"""Scorecard: is this instance's rule working? All numbers are in R (profit per unit of risk) from trades.csv, net of simulated fees and slippage.

The error range is a 95% interval on the mean (1.96 standard errors); below ~100 trades it is as wide as the edge being measured. The optional comparison
reads another tradebot's /api/trades (env COMPARE_URL, COMPARE_TOKEN), e.g. the main TRADER, for its swing statistics since it started."""
from __future__ import annotations

import csv
import json
import math
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings


def compute(s: Settings, state_dir: Path, created: str | None) -> dict:
    f = state_dir / "trades.csv"
    rs: list[float] = []
    if f.exists():
        rs = [float(r["r"]) for r in csv.DictReader(f.open()) if r.get("strategy") == "swing" and r.get("r") not in (None, "")]
    n = len(rs)
    out = dict(trades=n, breakeven_win_pct=round(100 / (1 + s.swing.rr), 1), max_trades_per_day=s.risk.max_trades_per_day, rr=s.swing.rr)
    days = None
    if created:
        try:
            days = max((datetime.now(timezone.utc) - datetime.fromisoformat(created)).total_seconds() / 86400, 1 / 24)
        except ValueError:
            pass
    out["days_running"] = round(days, 1) if days else None
    out["trades_per_day"] = round(n / days, 2) if days else None
    if n:
        mean = sum(rs) / n
        wins = [r for r in rs if r > 0]
        gl = -sum(r for r in rs if r < 0)
        eq = peak = dd = 0.0
        for r in rs:
            eq += r
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        se = math.sqrt(sum((r - mean) ** 2 for r in rs) / (n - 1) / n) if n > 1 else None
        out.update(avg_r=round(mean, 3), ci95=round(1.96 * se, 3) if se is not None else None, win_pct=round(100 * len(wins) / n, 1),
                   profit_factor=round(sum(wins) / gl, 2) if gl > 0 else None, total_r=round(sum(rs), 2), max_dd_r=round(dd, 2))
        if se is not None and n >= 30:
            out["verdict"] = ("edge likely real" if mean - 1.96 * se > 0 else "no edge likely" if mean + 1.96 * se < 0 else "not distinguishable from zero yet")
    out["baseline"] = dict(avg_r=0.245, win_pct=28.4, profit_factor=1.34, max_dd_r=96.5, trades=1483, note="original rule, 25 coins, 2022-09 to 2026-10, 0.06% round trip + 0.05%/side slippage")
    return out


class Compare:
    """Swing statistics of another tradebot, fetched at most every `ttl` seconds; never raises."""

    def __init__(self, ttl: int = 300):
        self.ttl, self._at, self._val = ttl, 0.0, None

    def get(self) -> dict | None:
        url = os.getenv("COMPARE_URL", "").rstrip("/")
        if not url:
            return None
        if self._val is not None and time.time() - self._at < self.ttl:
            return self._val
        try:
            tok = os.getenv("COMPARE_TOKEN", "")
            with urllib.request.urlopen(f"{url}/api/trades" + (f"?token={tok}" if tok else ""), timeout=10) as r:
                d = json.load(r)
            self._val = dict(name=os.getenv("COMPARE_NAME", "TRADER"), error=None, **d["stats"]["swing"])
        except Exception as e:
            self._val = dict(name=os.getenv("COMPARE_NAME", "TRADER"), error=f"{type(e).__name__}: {str(e)[:100]}")
        self._at = time.time()
        return self._val
