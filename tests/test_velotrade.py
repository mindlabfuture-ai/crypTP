"""Velotrade (DXtrade) broker against a fake HTTP session. Nothing here touches the network; payload field names are the unverified assumptions."""
import pytest

from cryptp.tradebot.config import Settings
from cryptp.tradebot.live import LiveDisabled
from cryptp.tradebot.velotrade import VelotradeBroker
from tests.test_tradebot import ladder, swing

ENV = {"VELOTRADE_USERNAME": "u", "VELOTRADE_PASSWORD": "p", "VELOTRADE_ACCOUNT": "default:123"}


class Resp:
    def __init__(self, data, code=200):
        self.status_code, self._d, self.content, self.text = code, data, b"x", str(data)

    def json(self):
        return self._d


class FakeHttp:
    def __init__(self, stop_visible=True):
        self.calls, self.orders, self.positions, self.stop_visible = [], [], [], stop_visible

    def request(self, method, url, json=None, headers=None, timeout=None):
        path = url.split("/dxsca-web")[1]
        self.calls.append((method, path, json))
        if path == "/login":
            return Resp({"sessionToken": "tok"})
        if path.endswith("/instruments/query"):
            return Resp({"instruments": [{"symbol": "X/USD"}]})
        if method == "POST" and path.endswith("/orders"):
            self.orders.append(json)
            return Resp({})
        if method == "GET" and path.endswith("/orders"):
            return Resp({"orders": [{"instrument": "X/USD", "stopPrice": o["stopPrice"]} for o in self.orders if "stopPrice" in o] if self.stop_visible else []})
        if path.endswith("/portfolio"):
            return Resp({"positions": self.positions})
        return Resp({})


def settings(tmp_path):
    s = Settings(kill_file=str(tmp_path / "KILL"))
    s.live.max_order_usd = 50.0
    return s


def broker(tmp_path, http=None, send=True, **env):
    e = {**ENV, **({"VELOTRADE_SEND_ORDERS": "yes"} if send else {}), **env}
    return VelotradeBroker(settings(tmp_path), armed=True, session=http or FakeHttp(), env=e)


@pytest.mark.parametrize("armed,env", [(False, ENV), (True, {"VELOTRADE_USERNAME": "u"}), (True, {})])
def test_velotrade_needs_every_gate(tmp_path, armed, env):
    with pytest.raises(LiveDisabled):
        VelotradeBroker(settings(tmp_path), armed=armed, session=FakeHttp(), env=env)


def test_dry_run_by_default_sends_no_orders(tmp_path):
    http = FakeHttp()
    b = broker(tmp_path, http, send=False)
    p = swing()
    p.qty, p.ref_price = 5.0, 100.0
    b.on_new(p)
    assert http.orders == [] and len(b.sent) == 2                      # market entry + stop were built and only logged


def test_swing_entry_is_a_market_order_with_a_close_stop_and_the_cap(tmp_path):
    http = FakeHttp()
    b = broker(tmp_path, http)
    p = swing()
    p.qty, p.ref_price = 5.0, 100.0                                    # 500 USDT wanted, cap is 50
    b.on_new(p)
    entry, stop = http.orders[0], http.orders[1]
    assert (entry["type"], entry["side"], entry["positionEffect"], entry["instrument"]) == ("MARKET", "BUY", "OPEN", "X/USD")
    assert entry["quantity"] == pytest.approx(0.5)
    assert (stop["type"], stop["side"], stop["positionEffect"], stop["stopPrice"]) == ("STOP", "SELL", "CLOSE", 98.0)
    assert len(http.orders) == 2                                       # the take-profit follows the fill (engine sets the target then)


def test_flattens_and_writes_kill_when_the_stop_is_not_confirmed(tmp_path):
    http = FakeHttp(stop_visible=False)
    http.positions = [{"instrument": "X/USD", "quantity": 0.5, "side": "BUY", "positionCode": "p1"}]
    b = broker(tmp_path, http)
    p = swing()
    p.qty, p.ref_price = 5.0, 100.0
    with pytest.raises(RuntimeError, match="stop not confirmed"):
        b.on_new(p)
    assert (tmp_path / "KILL").exists() and http.orders[-1]["positionEffect"] == "CLOSE" and http.orders[-1]["side"] == "SELL"


def test_ladder_places_limits_and_protects_only_after_a_fill(tmp_path):
    http = FakeHttp()
    b = broker(tmp_path, http)
    p = ladder()
    p.ref_price = 103.5
    b.on_new(p)
    assert [o["type"] for o in http.orders] == ["LIMIT"] * 3 and all(o["positionEffect"] == "OPEN" for o in http.orders)
    p.filled = [True, False, False]
    p.target = 110.0
    b.on_update(p)
    assert [o["type"] for o in http.orders[3:]] == ["STOP", "LIMIT"]


def test_reconcile_flags_unmanaged_positions_and_supports_follows_the_instrument_list(tmp_path):
    http = FakeHttp()
    http.positions = [{"instrument": "ZZZ/USD", "quantity": 1}]
    b = broker(tmp_path, http)
    assert "ZZZ/USD" in b.reconcile([swing()])
    assert b.supports("X") and not b.supports("NOPE")
