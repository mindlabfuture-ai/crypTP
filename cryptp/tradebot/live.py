"""LIVE order placement on MEXC perpetuals via ccxt. OFF by default and UNTESTED against the real exchange: this repo's tests use a fake exchange.

It can only be constructed when ALL of these are true (each missing gate is named in the error):
  1. the CLI got --live                      2. tradebot.yaml has live.enabled: true
  3. env CRYPTP_LIVE=yes                     4. env MEXC_API_KEY and MEXC_API_SECRET are set (trade-only key, no withdrawal, IP whitelist)

The engine keeps deciding exactly as in paper mode; this broker mirrors each decision as orders. Safety rules, all fail closed:
  - every entry order carries an exchange-side stop (stopLossPrice); a swing entry is verified and flattened + KILL written if no stop is seen
  - no single order above live.max_order_usd notional; isolated margin and fixed leverage set before the first order
  - exchange positions the engine does not know about halt the agent (reconcile), a failed order raises instead of retrying blindly
"""
from __future__ import annotations

import os
from pathlib import Path

from .config import Settings
from .model import LADDER, SWING, Pos


class LiveDisabled(RuntimeError):
    pass


class LiveBroker:
    live = True

    def __init__(self, s: Settings, armed: bool = False, exchange=None, env=None):
        env = os.environ if env is None else env
        missing = []
        if not armed:
            missing.append("--live flag")
        if not s.live.enabled:
            missing.append("live.enabled: true in tradebot.yaml")
        if str(env.get("CRYPTP_LIVE", "")).lower() != "yes":
            missing.append("env CRYPTP_LIVE=yes")
        if not (env.get("MEXC_API_KEY") and env.get("MEXC_API_SECRET")):
            missing.append("env MEXC_API_KEY and MEXC_API_SECRET")
        if missing:
            raise LiveDisabled("live trading is off. Missing: " + "; ".join(missing))
        self.s = s
        self.kill = Path(s.kill_file)
        if exchange is None:
            import ccxt
            exchange = ccxt.mexc({"apiKey": env["MEXC_API_KEY"], "secret": env["MEXC_API_SECRET"], "enableRateLimit": True,
                                  "options": {"defaultType": "swap"}})
        self.ex = exchange
        self.ex.load_markets()
        self.orders: dict[str, list[str]] = {}            # position id -> resting order ids (entries, take profit)
        self.tp: dict[str, str] = {}

    # ---- helpers ----
    @staticmethod
    def sym(coin: str) -> str:
        return f"{coin}/USDT:USDT"

    def _amount(self, coin: str, qty: float, price: float) -> float:
        """Coin quantity -> exchange contracts, rounded to precision, capped by max_order_usd. Raises if nothing tradable is left."""
        m = self.ex.market(self.sym(coin))
        qty = min(qty, self.s.live.max_order_usd / price)
        amt = float(self.ex.amount_to_precision(self.sym(coin), qty / float(m.get("contractSize") or 1)))
        if amt <= 0:
            raise RuntimeError(f"{coin}: order size rounds to zero under the max_order_usd cap")
        return amt

    def _prepare(self, coin: str) -> None:
        sym = self.sym(coin)
        self.ex.set_margin_mode(self.s.live.margin_mode, sym, params={"leverage": self.s.live.leverage})
        self.ex.set_leverage(self.s.live.leverage, sym)

    def _stop_seen(self, coin: str, stop: float) -> bool:
        for o in self.ex.fetch_open_orders(self.sym(coin)):
            px = o.get("stopLossPrice") or o.get("triggerPrice") or o.get("stopPrice")
            if px and abs(float(px) - stop) <= abs(stop) * 1e-4:
                return True
        return False

    def _flatten(self, coin: str) -> None:
        sym = self.sym(coin)
        try:
            self.ex.cancel_all_orders(sym)
        finally:
            for p in self.ex.fetch_positions([sym]):
                n = float(p.get("contracts") or 0)
                if n > 0:
                    self.ex.create_order(sym, "market", "buy" if str(p.get("side")).lower() == "short" else "sell", n, params={"reduceOnly": True})

    # ---- broker hooks called by the engine ----
    def on_new(self, pos: Pos) -> None:
        if self.kill.exists():
            raise RuntimeError("kill file present: no new orders")
        sym, entry_side, stop = self.sym(pos.coin), "buy" if pos.side > 0 else "sell", float(self.ex.price_to_precision(self.sym(pos.coin), pos.stop))
        self._prepare(pos.coin)
        ids = []
        if pos.strategy == SWING:
            o = self.ex.create_order(sym, "market", entry_side, self._amount(pos.coin, pos.qty, pos.ref_price), params={"stopLossPrice": stop})
            ids.append(str(o.get("id")))
            if not self._stop_seen(pos.coin, stop):
                self._flatten(pos.coin)
                self.kill.write_text(f"{pos.coin}: stop not confirmed on exchange; flattened automatically\n")
                raise RuntimeError(f"{pos.coin}: exchange stop not confirmed; position flattened and KILL written")
        else:
            for lvl, w in zip(pos.levels, pos.weights):
                o = self.ex.create_order(sym, "limit", entry_side, self._amount(pos.coin, pos.qty * w, lvl),
                                         float(self.ex.price_to_precision(sym, lvl)), params={"stopLossPrice": stop})
                ids.append(str(o.get("id")))
        self.orders[pos.id] = ids

    def on_update(self, pos: Pos) -> None:
        """After a fill the target follows the filled average: replace the reduce-only take-profit for the filled size."""
        if not pos.target or pos.filled_qty <= 0:
            return
        sym = self.sym(pos.coin)
        if pos.id in self.tp:
            self.ex.cancel_order(self.tp.pop(pos.id), sym)
        o = self.ex.create_order(sym, "limit", "sell" if pos.side > 0 else "buy", self._amount(pos.coin, pos.filled_qty, pos.target),
                                 float(self.ex.price_to_precision(sym, pos.target)), params={"reduceOnly": True})
        self.tp[pos.id] = str(o.get("id"))
        if pos.strategy == LADDER and not self._stop_seen(pos.coin, pos.stop):
            self._flatten(pos.coin)
            self.kill.write_text(f"{pos.coin}: ladder filled without a confirmed exchange stop; flattened automatically\n")
            raise RuntimeError(f"{pos.coin}: ladder fill has no exchange stop; flattened and KILL written")

    def on_close(self, pos: Pos) -> None:
        """Engine says the trade is over (stop, target, time cap, expiry): remove resting orders and flatten anything left."""
        self.orders.pop(pos.id, None)
        self.tp.pop(pos.id, None)
        self._flatten(pos.coin)

    def reconcile(self, active: list[Pos]) -> str | None:
        """Exchange exposure the engine does not manage => halt. (An engine position already closed on the exchange is fine.)"""
        known = {self.sym(p.coin) for p in active}
        for p in self.ex.fetch_positions():
            if float(p.get("contracts") or 0) > 0 and p.get("symbol") not in known:
                return f"unmanaged exchange position {p.get('symbol')}"
        return None
