"""Velotrade (DXtrade REST) broker for a prop-firm challenge account. OFF by default, DRY-RUN by default, UNVERIFIED against the real API.

Source of the API facts (Velotrade's own guide, read 2026-11-30, https://velotrade.com/blog/dxtrade-api-algo-trading and /api-access):
  REST base https://dx.velotrade.com/dxsca-web, login POST /login {"username","domain":"default","password"} -> sessionToken, header "Authorization: DXAPI <token>",
  30 min idle timeout (POST /ping keeps it), 1 login/s per IP, 10 read and 10 trading requests/s per session, no API keys, no IP allowlist, no FIX.
  Orders: POST /accounts/{account}/orders (account code URL-encoded, e.g. default%3A123). The documented example is a MARKET order with
  {"orderCode","type","instrument":"BTC/USD","positionEffect":"OPEN","side":"BUY","tif":"GTC",...}.
NOT documented in what we could read, so assumed here and to be checked against a free DXtrade practice account before any real challenge:
  quantity units, STOP/LIMIT field names (stopPrice / limitPrice), how a close order references a position (positionCode), and the response shape of
  /portfolio and /orders. Every such assumption is isolated in this file (`_order`, `_positions`, `_orders`) so it is a one-place fix.

Gates (all fail closed): `--venue velotrade`, env VELOTRADE_USERNAME + VELOTRADE_PASSWORD (the trading account login). Without env VELOTRADE_SEND_ORDERS=yes
the broker only logs the payloads it WOULD send (login and read-only calls still happen), so the first run is a harmless rehearsal.
Velotrade rules this must respect: no HFT/grid/tick scalping; every account needs a trade held >= 60 s every 30 days; simulated fills at KuCoin prices.
The engine keeps deciding on MEXC candles exactly as in paper mode; this broker mirrors each decision as orders.
"""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from .config import Settings
from .live import LiveDisabled
from .model import LADDER, SWING, Pos

BASE = "https://dx.velotrade.com/dxsca-web"


class VelotradeBroker:
    live = True

    def __init__(self, s: Settings, armed: bool = False, session=None, env=None):
        env = os.environ if env is None else env
        missing = []
        if not armed:
            missing.append("--venue velotrade")
        if not (env.get("VELOTRADE_USERNAME") and env.get("VELOTRADE_PASSWORD")):
            missing.append("env VELOTRADE_USERNAME and VELOTRADE_PASSWORD")
        if missing:
            raise LiveDisabled("Velotrade is off. Missing: " + "; ".join(missing))
        self.s, self.kill = s, Path(s.kill_file)
        self.base = env.get("VELOTRADE_BASE_URL", BASE).rstrip("/")
        self.user, self.pw = env["VELOTRADE_USERNAME"], env["VELOTRADE_PASSWORD"]
        self.account = env.get("VELOTRADE_ACCOUNT", "")           # full code like default:123456; looked up from /users when empty
        self.send = str(env.get("VELOTRADE_SEND_ORDERS", "")).lower() == "yes"
        self.qty_per_coin = float(env.get("VELOTRADE_QTY_PER_COIN", "1"))      # order quantity = coins * this (unit is unverified)
        self.qty_step = float(env.get("VELOTRADE_QTY_STEP", "0.001"))
        self.symbols = dict(kv.split("=", 1) for kv in env.get("VELOTRADE_SYMBOLS", "").split(",") if "=" in kv)    # COIN=INSTRUMENT overrides
        self.universe: set[str] = set()                            # instruments the account lists; empty = unknown, then everything is tried
        if session is None:
            import requests
            session = requests.Session()
        self.http, self.token, self.token_at, self.last_trade = session, "", 0.0, 0.0
        self.orders: dict[str, list[str]] = {}
        self.tp: dict[str, str] = {}
        self.sent: list[dict] = []                                 # every payload (sent or only logged), for the event log and tests
        self._login()
        self._load_universe()

    # ---- HTTP ----
    def _call(self, method: str, path: str, body: dict | None = None, trade: bool = False):
        if self.token and time.time() - self.token_at > 20 * 60:
            self._call("POST", "/ping")
        if trade:                                                   # stay far below 10 trading requests/s
            time.sleep(max(0.0, 0.2 - (time.time() - self.last_trade)))
            self.last_trade = time.time()
        for attempt in range(3):
            r = self.http.request(method, self.base + path, json=body, headers={"Authorization": f"DXAPI {self.token}"} if self.token else {}, timeout=20)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 401 and path != "/login" and attempt == 0:
                self._login()
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Velotrade {method} {path} -> HTTP {r.status_code}: {r.text[:200]}")
            self.token_at = time.time()
            return r.json() if r.content else {}
        raise RuntimeError(f"Velotrade {method} {path}: rate limited")

    def _login(self) -> None:
        self.token = ""
        d = self._call("POST", "/login", {"username": self.user, "domain": "default", "password": self.pw})
        self.token = d.get("sessionToken", "")
        if not self.token:
            raise LiveDisabled("Velotrade login returned no sessionToken")
        self.token_at = time.time()
        if not self.account:
            u = self._call("GET", "/users")
            accs = (u.get("accounts") or []) if isinstance(u, dict) else []
            if not accs:
                raise LiveDisabled("no trading account found for this login; set VELOTRADE_ACCOUNT")
            self.account = accs[0].get("accountCode") or accs[0].get("account") or ""

    def _acct(self) -> str:
        return quote(self.account, safe="")

    def _load_universe(self) -> None:
        try:
            d = self._call("GET", f"/accounts/{self._acct()}/instruments/query")
            items = d.get("instruments", d) if isinstance(d, dict) else d
            self.universe = {i if isinstance(i, str) else (i.get("symbol") or i.get("instrument") or "") for i in items} - {""}
        except Exception:
            self.universe = set()                                   # unknown: supports() then trusts the naming rule

    # ---- helpers ----
    def sym(self, coin: str) -> str:
        return self.symbols.get(coin, f"{coin}/USD")

    def supports(self, coin: str) -> bool:
        return not self.universe or self.sym(coin) in self.universe

    def _qty(self, coin_qty: float, price: float) -> float:
        coin_qty = min(coin_qty, self.s.live.max_order_usd / price)
        q = int(coin_qty * self.qty_per_coin / self.qty_step) * self.qty_step
        if q <= 0:
            raise RuntimeError("order size rounds to zero under the max_order_usd cap")
        return round(q, 8)

    def _order(self, body: dict) -> str:
        """The one place that talks to /orders. Returns the order code. Logs only (no request) unless VELOTRADE_SEND_ORDERS=yes."""
        body = {"orderCode": uuid.uuid4().hex[:24], "tif": "GTC", **body}
        self.sent.append(body)
        if not self.send:
            return "dry-" + body["orderCode"]
        self._call("POST", f"/accounts/{self._acct()}/orders", body, trade=True)
        return body["orderCode"]

    def _cancel(self, order_code: str) -> None:
        if self.send and not order_code.startswith("dry-"):
            self._call("DELETE", f"/accounts/{self._acct()}/orders/{quote(order_code, safe='')}", trade=True)

    def _positions(self) -> list[dict]:
        d = self._call("GET", f"/accounts/{self._acct()}/portfolio")
        return (d.get("positions") or []) if isinstance(d, dict) else []

    def _open_orders(self) -> list[dict]:
        d = self._call("GET", f"/accounts/{self._acct()}/orders")
        return (d.get("orders") or []) if isinstance(d, dict) else []

    def _stop_seen(self, coin: str, stop: float) -> bool:
        if not self.send:
            return True                                              # rehearsal: nothing was placed, nothing to verify
        for o in self._open_orders():
            px = o.get("stopPrice") or o.get("limitPrice") or o.get("price")
            if o.get("instrument") == self.sym(coin) and px and abs(float(px) - stop) <= abs(stop) * 1e-4:
                return True
        return False

    def _close_side(self, pos: Pos) -> str:
        return "SELL" if pos.side > 0 else "BUY"

    def _protect(self, pos: Pos, qty_coins: float) -> None:
        """(Re)place the protective stop and the take-profit as CLOSE orders for the filled size; flatten + KILL if the stop cannot be confirmed."""
        coin, sym = pos.coin, self.sym(pos.coin)
        for oid in self.orders.pop(pos.id + ":stop", []):
            self._cancel(oid)
        stop = self._order({"type": "STOP", "instrument": sym, "positionEffect": "CLOSE", "side": self._close_side(pos),
                            "quantity": self._qty(qty_coins, pos.stop), "stopPrice": pos.stop})
        self.orders[pos.id + ":stop"] = [stop]
        if not self._stop_seen(coin, pos.stop):
            self._flatten(pos)
            self.kill.write_text(f"{coin}: Velotrade stop not confirmed; flattened automatically\n")
            raise RuntimeError(f"{coin}: exchange stop not confirmed; position flattened and KILL written")
        if pos.target:
            if pos.id in self.tp:
                self._cancel(self.tp.pop(pos.id))
            self.tp[pos.id] = self._order({"type": "LIMIT", "instrument": sym, "positionEffect": "CLOSE", "side": self._close_side(pos),
                                           "quantity": self._qty(qty_coins, pos.target), "limitPrice": pos.target})

    def _flatten(self, pos: Pos) -> None:
        for key in (pos.id, pos.id + ":stop"):
            for oid in self.orders.pop(key, []):
                self._cancel(oid)
        if pos.id in self.tp:
            self._cancel(self.tp.pop(pos.id))
        if not self.send:
            return
        for p in self._positions():
            if p.get("instrument") == self.sym(pos.coin) and float(p.get("quantity") or 0) != 0:
                side = "SELL" if str(p.get("side", "")).upper() == "BUY" else "BUY"
                self._order({"type": "MARKET", "instrument": p["instrument"], "positionEffect": "CLOSE", "side": side,
                             "quantity": abs(float(p["quantity"])), "positionCode": p.get("positionCode")})

    # ---- broker hooks called by the engine (same contract as LiveBroker) ----
    def on_new(self, pos: Pos) -> None:
        if self.kill.exists():
            raise RuntimeError("kill file present: no new orders")
        sym, side = self.sym(pos.coin), "BUY" if pos.side > 0 else "SELL"
        if pos.strategy == SWING:
            q = self._qty(pos.qty, pos.ref_price)
            self.orders[pos.id] = [self._order({"type": "MARKET", "instrument": sym, "positionEffect": "OPEN", "side": side, "quantity": q})]
            self._protect(pos, q / self.qty_per_coin)
        else:                                                        # ladder / AB: resting limits; the stop goes on after a fill (on_update)
            self.orders[pos.id] = [self._order({"type": "LIMIT", "instrument": sym, "positionEffect": "OPEN", "side": side,
                                                "quantity": self._qty(pos.qty * w, lvl), "limitPrice": lvl})
                                   for lvl, w in zip(pos.levels, pos.weights)]

    def on_update(self, pos: Pos) -> None:
        if pos.filled_qty > 0 and pos.strategy != SWING:
            self._protect(pos, pos.filled_qty)

    def on_close(self, pos: Pos) -> None:
        self._flatten(pos)

    def reconcile(self, active: list[Pos]) -> str | None:
        known = {self.sym(p.coin) for p in active}
        for p in self._positions():
            if float(p.get("quantity") or 0) != 0 and p.get("instrument") not in known:
                return f"unmanaged Velotrade position {p.get('instrument')}"
        return None
