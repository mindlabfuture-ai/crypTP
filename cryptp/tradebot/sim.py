"""Candle-by-candle fill simulation for both strategies on CLOSED 15m candles.

Same rules as the backtests: if a candle reaches both the stop and the target the stop is assumed first; a candle that opens through the
stop fills at the open; stops and market exits pay slippage, limit fills (ladder levels, targets) do not; fee on every fill.
"""
from __future__ import annotations

from typing import Callable

import pandas as pd

from .config import Costs
from .model import CANCELLED, CLOSED, LADDER, OPEN, PENDING, SWING, Pos

BAR = pd.Timedelta(minutes=15)


def _iso(t) -> str:
    return pd.Timestamp(t).isoformat()


def _finish(pos: Pos, px: float, qty: float, t_close: pd.Timestamp, reason: str, costs: Costs, market: bool) -> None:
    d = pos.side
    if market:
        px = px * (1 - d * costs.slippage_bps / 10_000)
    fee = qty * px * costs.fee_rate
    pos.fees_usd += fee
    pos.pnl_usd += (px - pos.entry) * qty * d - fee
    risk_usd = qty * abs(pos.entry - (pos.stop0 if pos.stop0 is not None else pos.stop))
    pos.r = pos.pnl_usd / risk_usd if risk_usd > 0 else 0.0
    pos.exit_price, pos.exit_reason, pos.closed_at, pos.status = px, reason, _iso(t_close), CLOSED


def advance(pos: Pos, m15: pd.DataFrame, costs: Costs, sizer: Callable[[Pos, float], float] | None = None) -> list[str]:
    """Process every closed 15m candle after pos.last_ts. Returns event lines. `sizer(pos, fill_price)` gives a swing's quantity (0 = skip)."""
    ev: list[str] = []
    after = pd.Timestamp(pos.last_ts)
    new = m15[pd.DatetimeIndex(m15["ts"]) > after]
    for t, o, h, l, c in zip(new["ts"], new["open"], new["high"], new["low"], new["close"]):
        t, o, h, l, c = pd.Timestamp(t), float(o), float(h), float(l), float(c)
        pos.last_ts = _iso(t)
        t_close = t + BAR
        if pos.strategy == SWING:
            _swing_candle(pos, t, t_close, o, h, l, c, costs, sizer, ev)
        else:
            _ladder_candle(pos, t_close, o, h, l, c, costs, ev)
        if not pos.active:
            break
    return ev


def _swing_candle(pos, t, t_close, o, h, l, c, costs, sizer, ev):
    d = pos.side
    if pos.status == PENDING:
        if t < pd.Timestamp(pos.entry_after):
            return
        px = o * (1 + d * costs.slippage_bps / 10_000)           # market entry at the 4H open, pays slippage
        risk = (px - pos.stop) * d
        qty = sizer(pos, px) if sizer else pos.qty
        if risk <= pos.min_risk_pct / 100 * px or not qty or qty <= 0:
            pos.status, pos.note = CANCELLED, "entry skipped: stop too close or no size allowed"
            ev.append(f"{pos.coin}: swing entry cancelled ({pos.note})")
            return
        pos.status, pos.entry, pos.qty, pos.opened_at = OPEN, px, qty, _iso(t)
        pos.risk_usd = qty * risk
        pos.target = px + d * pos.rr * risk
        pos.fees_usd = qty * px * costs.fee_rate
        pos.pnl_usd = -pos.fees_usd
        ev.append(f"{pos.coin}: swing {'LONG' if d > 0 else 'SHORT'} filled {px:.6g} stop {pos.stop:.6g} target {pos.target:.6g} qty {qty:.6g}")
    stop_hit = l <= pos.stop if d > 0 else h >= pos.stop
    tgt_hit = h >= pos.target if d > 0 else l <= pos.target
    if stop_hit:
        px = min(pos.stop, o) if d > 0 else max(pos.stop, o)
        _finish(pos, px, pos.qty, t_close, "stop", costs, True)
    elif tgt_hit:
        _finish(pos, pos.target, pos.qty, t_close, "target", costs, False)
    elif t_close >= pd.Timestamp(pos.cap_close):
        _finish(pos, c, pos.qty, t_close, "time cap", costs, True)
    if not pos.active:
        ev.append(f"{pos.coin}: swing closed on {pos.exit_reason} {pos.r:+.2f}R")


def _ladder_candle(pos, t_close, o, h, l, c, costs, ev):
    d = pos.side
    can_fill = t_close <= pd.Timestamp(pos.valid_until)
    # Ladder: the close has not gone beyond the far edge of the gap. AB: one resting limit in front of that edge, so price reaches it first and it is filled
    # whatever the close does afterwards (cancelling it here used the close to undo an earlier fill and hid losing trades).
    inside = pos.strategy != LADDER or (c >= pos.far_edge if d > 0 else c <= pos.far_edge)
    newly = []
    if can_fill and inside:
        for k, p in enumerate(pos.levels):
            if not pos.filled[k] and (l <= p if d > 0 else h >= p):
                pos.filled[k] = True
                newly.append(k)
    elif can_fill and not any(pos.filled):
        pos.status, pos.note = CANCELLED, "closed beyond the gap before any fill"
        ev.append(f"{pos.coin}: {pos.strategy} cancelled ({pos.note})")
        return
    if not any(pos.filled):
        if not can_fill:
            pos.status, pos.note = CANCELLED, "ladder expired unfilled"
            ev.append(f"{pos.coin}: {pos.strategy} cancelled ({pos.note})")
        return
    if newly:
        for k in newly:
            q = pos.qty * pos.weights[k]
            fee = q * pos.levels[k] * costs.fee_rate
            pos.fees_usd += fee
            pos.pnl_usd -= fee
        if pos.status == PENDING:
            pos.status, pos.first_fill, pos.opened_at = OPEN, _iso(t_close - BAR), _iso(t_close - BAR)
        wf = sum(w for w, f in zip(pos.weights, pos.filled) if f)
        pos.entry = sum(p * w for p, w, f in zip(pos.levels, pos.weights, pos.filled) if f) / wf
        risk = (pos.entry - pos.stop) * d
        pos.target = pos.fixed_target if pos.fixed_target else pos.entry + d * pos.rr * risk
        ev.append(f"{pos.coin}: {pos.strategy} levels filled {[pos.levels[k] for k in newly]} avg {pos.entry:.6g} target {pos.target:.6g}")
    qty = pos.filled_qty
    stop_hit = l <= pos.stop if d > 0 else h >= pos.stop
    tgt_hit = h >= pos.target if d > 0 else l <= pos.target
    first = pd.Timestamp(pos.first_fill)
    if stop_hit:
        px = min(pos.stop, o) if d > 0 else max(pos.stop, o)
        _finish(pos, px, qty, t_close, "stop", costs, True)
    elif tgt_hit:
        _finish(pos, pos.target, qty, t_close, "target", costs, False)
    elif (t_close - BAR - first) / BAR >= pos.cap_bars - 1:
        _finish(pos, c, qty, t_close, "time cap", costs, True)
    elif pos.be_r > 0 and not newly and pos.stop0 is None:           # breakeven applies from the candle after the fill, never on the fill candle
        risk0 = (pos.entry - pos.stop) * d
        if risk0 > 0 and ((h - pos.entry) if d > 0 else (pos.entry - l)) >= pos.be_r * risk0:
            pos.stop0, pos.stop = pos.stop, pos.entry
            ev.append(f"{pos.coin}: {pos.strategy} stop moved to breakeven {pos.entry:.6g} (+{pos.be_r:g}R reached)")
    if not pos.active:
        ev.append(f"{pos.coin}: {pos.strategy} closed on {pos.exit_reason} {pos.r:+.2f}R")
