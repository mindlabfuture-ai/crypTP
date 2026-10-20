"""The agent loop: one `cycle()` per closed 15m candle. Decisions are deterministic; the simulator is the source of truth in paper mode.

Per coin and cycle: (1) advance any open/pending position through the new closed candles, (2) if the coin is free, look for a Trend Pullback
Swing signal on the last closed 4H candle, then for a live Sweep Reversal Ladder, (3) size through the risk manager, optionally pass the
setup to a reviewer (e.g. the orchestrator: returns the setup with a smaller risk_pct, or None to skip), then register it.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Callable

import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from ..candd import CAP, RR as LADDER_RR, NONCRYPTO, SYMBOLS, WAIT, fetch_universe
from .config import Settings, ledger_file
from ..ab import AbParams, ab_orders
from .model import AB, CANCELLED, CLOSED, LADDER, OPEN, PENDING, SWING, Pos
from .ledger import Ledger
from .notify import armed_text, entry_text
from .risk import RiskManager
from .setups import make_setup
from .signals import ladder_setup, swing_signal
from .sim import BAR, advance
from .state import State
from .status import build_status, write_status

Fetch = Callable[[str], pd.DataFrame]
Reviewer = Callable[[dict], "dict | None"]


class NullBroker:
    """Paper mode: the simulator already did everything, nothing is sent anywhere."""
    live = False

    def on_new(self, pos: Pos) -> None: ...
    def on_update(self, pos: Pos) -> None: ...
    def on_close(self, pos: Pos) -> None: ...
    def reconcile(self, positions: list[Pos]) -> str | None: return None
    def supports(self, coin: str) -> bool: return True


class Engine:
    def __init__(self, s: Settings, state: State, fetch15: Fetch, fetch4h: Fetch, broker=None, reviewer: Reviewer | None = None,
                 universe: Callable[[], list[str]] | None = None, workers: int = 4, funding: Callable[[str], "float | None"] | None = None,
                 notify: Callable[[str], None] | None = None):
        self.s, self.st, self.fetch15, self.fetch4h = s, state, fetch15, fetch4h
        self.funding = funding
        self.notify = notify
        self._universe_fn = universe or (lambda: fetch_universe(s.universe.top, s.universe.min_volume_usd, NONCRYPTO | set(s.universe.exclude)))
        self._universe: list[str] = []
        self._universe_at = 0.0
        self.workers = workers
        self.coins_scanned = 0
        self.risk, self.broker, self.reviewer = RiskManager(s), broker or NullBroker(), reviewer
        self.ledger = Ledger(ledger_file(s), state.dir, s.costs)
        self.marks: dict[str, float] = {}
        self.mode = "paper"

    # ---- helpers ----
    def _say(self, msg: str) -> None:
        self.st.log(msg)

    def _tell(self, text: str) -> None:
        """Telegram, best effort: a failed send never affects trading."""
        if self.notify:
            try:
                self.notify(text)
            except Exception as e:
                self._say(f"telegram send failed: {type(e).__name__}")

    def _announce_new(self, pos: Pos) -> None:
        """After a setup is registered and the first candles are processed: a resting entry is a watchlist alert, an instant fill is an entry."""
        if pos.status == PENDING:
            self._tell(armed_text(self.s.title, pos))
        elif pos.status == OPEN:
            self._tell(entry_text(self.s.title, pos))

    def _free(self, coin: str) -> bool:
        return not any(p.coin == coin and p.active for p in self.st.positions)

    def _sizer(self, pos: Pos, px: float) -> float:
        qty, why = self.risk.approve(self.st, pos.coin, pos.risk_pct, px, pos.stop, ignore=pos)
        if qty <= 0:
            self._say(f"{pos.coin}: swing entry blocked at fill ({why})")
        return qty

    def _day_cap(self, coin: str, what: str) -> bool:
        if self.risk.day_cap_hit(self.st):
            self._say(f"{coin}: {what} blocked (daily trade cap {self.s.risk.max_trades_per_day} reached)")
            return True
        return False

    def _fixed_risk_pct(self, risk_pct: float, qty: float, entry: float, stop: float) -> float:
        """With a fixed notional the risk is whatever the stop distance makes it, as a % of equity (used for the position's risk budget and display)."""
        if self.s.risk.fixed_notional_usd > 0 and self.st.equity > 0:
            return qty * abs(entry - stop) / self.st.equity * 100
        return risk_pct

    def _review(self, setup: dict) -> dict | None:
        if not self.reviewer:
            return setup
        out = self.reviewer(setup)
        if out is None:
            self._say(f"{setup['symbol']}: {setup['strategy']} skipped by reviewer")
        return out

    def coins(self) -> list[str]:
        """Coins to scan this cycle: the fixed list, or the auto watchlist (rebuilt hourly; the last good list is kept if MEXC's ticker fails,
        falling back to the 25 backtested coins on a cold start), plus every coin with an open or pending trade so it is always managed."""
        if self.s.symbols == "auto":
            if time.time() - self._universe_at > self.s.universe.refresh_minutes * 60 or not self._universe:
                try:
                    self._universe, self._universe_at = self._universe_fn(), time.time()
                    self._say(f"watchlist: {len(self._universe)} coins by 24h volume")
                except Exception as e:
                    self._say(f"watchlist refresh failed ({type(e).__name__}); using the {'last' if self._universe else 'backtested 25'} list")
                    self._universe = self._universe or list(SYMBOLS)
                    self._universe_at = time.time() - (self.s.universe.refresh_minutes * 60 - 300)      # retry in 5 minutes
            base = list(self._universe)
        else:
            base = list(self.s.symbols)
        extra = [p.coin for p in self.st.positions if p.active and p.coin not in base]
        return base + extra

    # ---- one pass ----
    def cycle(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        self.st.roll_day(now)
        bad = self.broker.reconcile([p for p in self.st.positions if p.active])
        if bad:
            self.st.halt = f"reconcile: {bad}"
            self._say(f"HALT {self.st.halt}")
        stats = dict(coins=0, errors=0, opened=0, closed=0)
        coins = self.coins()

        def load(coin: str):
            try:
                return self.fetch15(coin), self.fetch4h(coin)
            except Exception as e:                              # one bad symbol must not stop the loop
                return e
        with ThreadPoolExecutor(self.workers) as ex:            # network in parallel (the fetcher paces itself), decisions in order
            loaded = ex.map(load, coins)
            self._process(coins, loaded, now, stats)
        self.coins_scanned = len(coins)
        halted = self.risk.check_drawdown(self.st)
        if halted:
            self._say(f"HALT {halted}")
        self.st.save()
        self.ledger.write(self.st, self.marks)
        write_status(self.st.dir / "status.json", build_status(self.st, self.marks, self.mode, coins))
        return stats

    def _process(self, coins, loaded, now, stats) -> None:
        for coin, got in zip(coins, loaded):
            if isinstance(got, Exception):
                stats["errors"] += 1
                self._say(f"{coin}: data error {type(got).__name__}: {str(got)[:100]}")
                continue
            m15, h4 = got
            stats["coins"] += 1
            self.marks[coin] = float(m15["close"].iloc[-1])
            self._manage(coin, m15, stats)
            if self._free(coin) and self.broker.supports(coin):
                self._look_for_entry(coin, m15, h4, now, stats)

    def _manage(self, coin: str, m15: pd.DataFrame, stats: dict) -> None:
        for pos in [p for p in self.st.positions if p.coin == coin and p.active]:
            was = pos.status
            lines = advance(pos, m15, self.s.costs, self._sizer)
            for line in lines:
                self._say(line)
            if was == PENDING and pos.status == OPEN:
                stats["opened"] += 1
                self._tell(entry_text(self.s.title, pos))
            if lines and pos.status == OPEN:                    # a fill (swing entry or more ladder levels): live brokers re-arm stop and target
                self.broker.on_update(pos)
            if not pos.active:
                if pos.status == CLOSED:
                    self.st.record_close(pos)
                    self.ledger.add_closed(pos)
                    stats["closed"] += 1
                self.broker.on_close(pos)
        self.st.positions = [p for p in self.st.positions if p.active]

    def _look_for_entry(self, coin: str, m15: pd.DataFrame, h4: pd.DataFrame, now: datetime, stats: dict) -> None:
        if self.s.swing.enabled and self._try_swing(coin, m15, h4, now):
            return
        if self.s.ladder.enabled and self._try_ladder(coin, m15, h4, now):
            return
        if self.s.ab.enabled:
            self._try_ab(coin, m15, h4, now)

    def _try_swing(self, coin: str, m15: pd.DataFrame, h4: pd.DataFrame, now: datetime) -> bool:
        sig = swing_signal(h4, coin, self.s.swing)
        if not sig:
            return False
        key = f"swing:{coin}:{sig.bar_close.isoformat()}"
        if key in self.st.seen:
            return False
        self.st.seen.append(key)
        self.st.seen = self.st.seen[-2000:]
        if now - sig.bar_close.to_pydatetime() > timedelta(minutes=30):
            self._say(f"{coin}: swing signal on the {sig.bar_close:%m-%d %H:%M} candle is stale, not entered")
            return False
        if self._day_cap(coin, "swing signal"):
            return False
        risk_pct = self.s.risk.swing_risk_pct
        qty, why = self.risk.approve(self.st, coin, risk_pct, sig.ref_price, sig.stop)
        if qty <= 0:
            self._say(f"{coin}: swing signal blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, sig.ref_price, sig.stop)
        setup = make_setup(key, SWING, coin, sig.side, sig.ref_price, sig.stop, [sig.ref_price + sig.side * self.s.swing.rr * abs(sig.ref_price - sig.stop)],
                           risk_pct, qty * sig.ref_price, "4H 100/200 cross within 20 days, pullback to the 20 EMA, 3-candle breakout; entry next 4H open")
        setup = self._review(setup)
        if setup is None:
            return False
        risk_pct = float(setup["risk_pct"])
        qty, why = self.risk.approve(self.st, coin, risk_pct, sig.ref_price, sig.stop)
        if qty <= 0:
            self._say(f"{coin}: swing signal blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, sig.ref_price, sig.stop)
        pos = Pos(id=key, strategy=SWING, coin=coin, side=sig.side, status=PENDING, created=now.isoformat(timespec="seconds"), stop=sig.stop,
                  rr=self.s.swing.rr, risk_usd=self.st.equity * risk_pct / 100, qty=qty, risk_pct=risk_pct, ref_price=sig.ref_price,
                  entry_after=sig.bar_close.isoformat(), cap_close=(sig.bar_close + pd.Timedelta(hours=4 * self.s.swing.cap_bars)).isoformat(),
                  min_risk_pct=self.s.swing.min_risk_pct, last_ts=(sig.bar_close - BAR).isoformat())
        self.st.positions.append(pos)
        self.st.day_entries += 1
        self._say(f"{coin}: SWING {'LONG' if sig.side > 0 else 'SHORT'} signal, entry at the {sig.bar_close:%m-%d %H:%M} open, stop {sig.stop:.6g} "
                  f"(ref {sig.ref_price:.6g}), target {setup['targets'][0]:.6g}, risk {risk_pct:.2f}%")
        self.broker.on_new(pos)
        for line in advance(pos, m15, self.s.costs, self._sizer):       # fills at once if the entry candle has already closed
            self._say(line)
        if pos.status == OPEN:
            self.broker.on_update(pos)
        self._announce_new(pos)
        return True

    def _try_ladder(self, coin: str, m15: pd.DataFrame, h4: pd.DataFrame, now: datetime) -> bool:
        setup, row = ladder_setup(m15, h4, coin)
        if not setup or (setup.side > 0 and not self.s.ladder.allow_long) or (setup.side < 0 and not self.s.ladder.allow_short):
            return False
        key = f"ladder:{setup.key}"
        if key in self.st.seen:
            return False
        self.st.seen.append(key)
        self.st.seen = self.st.seen[-2000:]
        if now - setup.fvg_close.to_pydatetime() > timedelta(minutes=self.s.ladder.grace_minutes):
            self._say(f"{coin}: ladder FVG closed at {setup.fvg_close:%m-%d %H:%M}, too long ago to place resting orders, skipped")
            return False
        wsum = sum(setup.weights)
        weights = [w / wsum for w in setup.weights]
        avg = sum(p * w for p, w in zip(setup.levels, weights))
        if self._day_cap(coin, "ladder setup"):
            return False
        risk_pct = self.s.risk.ladder_risk_pct
        qty, why = self.risk.approve(self.st, coin, risk_pct, avg, setup.stop)
        if qty <= 0:
            self._say(f"{coin}: ladder setup blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, avg, setup.stop)
        target = avg + setup.side * LADDER_RR * abs(avg - setup.stop)
        review = self._review(make_setup(key, LADDER, coin, setup.side, avg, setup.stop, [target], risk_pct, qty * avg,
                                         "weekly sweep + CHoCH + 15m FVG; 4H 100/200 bias and 200 EMA slope aligned; 3-level ladder 1:2:3",
                                         levels=setup.levels, weights=weights))
        if review is None:
            return False
        risk_pct = float(review["risk_pct"])
        qty, why = self.risk.approve(self.st, coin, risk_pct, avg, setup.stop)
        if qty <= 0:
            self._say(f"{coin}: ladder setup blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, avg, setup.stop)
        pos = Pos(id=key, strategy=LADDER, coin=coin, side=setup.side, status=PENDING, created=now.isoformat(timespec="seconds"), stop=setup.stop,
                  rr=LADDER_RR, risk_usd=self.st.equity * risk_pct / 100, qty=qty, risk_pct=risk_pct, ref_price=avg, levels=list(setup.levels),
                  weights=weights, filled=[False] * len(weights), far_edge=setup.far_edge,
                  valid_until=(setup.fvg_close + WAIT * BAR).isoformat(), cap_bars=CAP, last_ts=(setup.fvg_close - BAR).isoformat())
        self.st.positions.append(pos)
        self.st.day_entries += 1
        self._say(f"{coin}: LADDER {'LONG' if setup.side > 0 else 'SHORT'} placed levels {[round(x, 6) for x in setup.levels]} stop {setup.stop:.6g} "
                  f"planned target {target:.6g} qty {qty:.6g} risk {risk_pct:.2f}%")
        self.broker.on_new(pos)
        for line in advance(pos, m15, self.s.costs):
            self._say(line)
        if pos.status == OPEN:
            self.broker.on_update(pos)
        self._announce_new(pos)
        return True

    def _try_ab(self, coin: str, m15: pd.DataFrame, h4: pd.DataFrame, now: datetime) -> bool:
        """Strategy AB: a live limit order at the zone midpoint (demand zone long, supply zone short), placed once when the arming 4H candle has just closed.
        Longs are sized up when funding is negative (a long-only rule)."""
        a = self.s.ab
        params = AbParams(nmaj=a.nmaj, valid=a.valid_bars, min_rr=a.min_rr, buf_atr=a.buf_atr)
        for side in (1, -1):
            if (side > 0 and not a.allow_long) or (side < 0 and not a.allow_short):
                continue
            for z in ab_orders(h4, params, side):
                if self._place_ab(coin, m15, z, now):
                    return True
        return False

    def _ab_base_risk(self) -> tuple[float, str]:
        """Base risk % for the next AB order: the configured base, lowered/raised after `streak_len` losses/wins in a row among the last closed AB trades."""
        a, base = self.s.ab, self.s.risk.ab_risk_pct
        last = self.st.ab_results[-a.streak_len:]
        if a.streak_len > 0 and len(last) == a.streak_len:
            if not any(last) and a.risk_after_losses_pct > 0:
                return a.risk_after_losses_pct, f", {a.streak_len} losses in a row -> {a.risk_after_losses_pct:g}% base"
            if all(last) and a.risk_after_wins_pct > 0:
                return a.risk_after_wins_pct, f", {a.streak_len} wins in a row -> {a.risk_after_wins_pct:g}% base"
        return base, ""

    def _place_ab(self, coin: str, m15: pd.DataFrame, z, now: datetime) -> bool:
        a, side = self.s.ab, z.side
        word = "LONG" if side > 0 else "SHORT"
        key = f"ab:{coin}:{z.key}" if side > 0 else f"ab:{coin}:S{z.key}"
        if key in self.st.seen:
            return False
        self.st.seen.append(key)
        self.st.seen = self.st.seen[-2000:]
        if now - z.arm_close.to_pydatetime() > timedelta(minutes=a.grace_minutes):
            self._say(f"{coin}: AB {word} zone armed at {z.arm_close:%m-%d %H:%M}, too long ago to place a resting order, skipped")
            return False
        if self._day_cap(coin, "AB setup"):
            return False
        f = None
        if side > 0 and a.funding_boost and self.funding:
            try:
                f = self.funding(coin)
            except Exception:
                f = None
        mult = a.funding_mult if f is not None and f < 0 else 1.0
        base, snote = self._ab_base_risk()
        dial = a.long_risk_mult if side > 0 else a.short_risk_mult
        if dial != 1.0:
            base *= dial
            snote += f", {'longs' if side > 0 else 'shorts'} x{dial:g}"
        risk_pct = base * mult
        qty, why = self.risk.approve(self.st, coin, risk_pct, z.limit, z.stop)
        if qty <= 0:
            self._say(f"{coin}: AB setup blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, z.limit, z.stop)
        fnote = "short: no funding rule" if side < 0 else "funding unknown" if f is None else f"funding {f * 100:+.4f}% -> {mult:g}x"
        fnote += snote
        review = self._review(make_setup(key, AB, coin, side, z.limit, z.stop, [z.target], risk_pct, qty * z.limit,
                                         f"4H FVG {'demand' if side > 0 else 'supply'} zone, structure break, limit at the zone midpoint; " + fnote,
                                         levels=[z.limit], funding=f))
        if review is None:
            return False
        risk_pct = float(review["risk_pct"])
        qty, why = self.risk.approve(self.st, coin, risk_pct, z.limit, z.stop)
        if qty <= 0:
            self._say(f"{coin}: AB setup blocked ({why})")
            return False
        risk_pct = self._fixed_risk_pct(risk_pct, qty, z.limit, z.stop)
        far = z.zone_lo if side > 0 else z.zone_hi
        pos = Pos(id=key, strategy=AB, coin=coin, side=side, status=PENDING, created=now.isoformat(timespec="seconds"), stop=z.stop, rr=z.rr,
                  risk_usd=self.st.equity * risk_pct / 100, qty=qty, risk_pct=risk_pct, ref_price=z.limit, levels=[z.limit], weights=[1.0], filled=[False],
                  far_edge=far, valid_until=z.expires.isoformat(), cap_bars=a.cap_bars * 16, last_ts=(z.arm_close - BAR).isoformat(),
                  fixed_target=z.target, size_mult=mult, funding=f, be_r=a.breakeven_r, note=fnote)
        self.st.positions.append(pos)
        self.st.day_entries += 1
        self._say(f"{coin}: AB {word} placed limit {z.limit:.6g} stop {z.stop:.6g} target {z.target:.6g} (R:R {z.rr:.1f}) qty {qty:.6g} risk {risk_pct:.2f}% ({fnote}), valid until {z.expires:%m-%d %H:%M}")
        self.broker.on_new(pos)
        for line in advance(pos, m15, self.s.costs):
            self._say(line)
        if pos.status == OPEN:
            self.broker.on_update(pos)
        self._announce_new(pos)
        return True
