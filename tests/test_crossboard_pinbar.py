import sys
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "crossboard"))
import pinbar  # noqa: E402


def _series():
    """Up-move, a 30-point impulse down, a retrace into the 50-61.8% zone ending in a bearish pin bar, then a fall to the 3R target."""
    c = list(np.linspace(90, 130, 30)) + [130.0] * 40 + list(np.linspace(130, 100, 25)) + list(np.linspace(100, 112, 13))
    o = [x + 0.2 for x in c]; h = [x + 0.5 for x in c]; l = [x - 0.5 for x in c]
    o.append(112.2); c.append(111.8); h.append(117.0); l.append(111.6)       # pin bar: long upper wick, new high, closes near the low
    for k in range(10):
        p = 111.8 - 2.0 * (k + 1); o.append(p + 2.0); c.append(p); h.append(p + 2.2); l.append(p - 0.3)
    n = len(c); return pd.DataFrame({"t": np.arange(n) * pinbar.STEP, "o": o, "h": h, "l": l, "c": c})


def test_pin_bar_in_retrace_zone_is_a_short_signal_and_settles_at_3r():
    raw = _series(); d = pinbar.compute(raw); i = 108
    assert d["pin"][i] and d["zone"][i] and d["gold"][i]
    o = pinbar.settle(d, i)
    assert o["status"] == "closed" and o["stop"] > d["h"][i] and o["target"] < d["c"][i]
    assert o["r"] > 2.5, o


def test_no_signal_on_a_plain_candle_or_against_the_trend():
    raw = _series(); d = pinbar.compute(raw)
    assert not d["gold"][:108].any()
    up = raw.copy(); up[["o", "h", "l", "c"]] = 300 - raw[["o", "l", "h", "c"]].values
    assert not pinbar.compute(up)["trend"][-1] or not pinbar.compute(up)["gold"].any()


def test_analyze_returns_row_and_recent_trade():
    raw = _series().iloc[:109]; row, recent = pinbar.analyze("TEST_USDT", raw)
    assert row["signal"] == "short" and row["stop"] > row["price"] > row["target"]
    assert recent and recent[0]["status"] in ("open", "closed")
