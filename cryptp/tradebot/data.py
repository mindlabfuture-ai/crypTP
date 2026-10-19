"""MEXC public candles (no keys), closed candles only, with a small cache so a 25-coin cycle every 15 minutes stays light."""
from __future__ import annotations

import time

import pandas as pd

from ..candd import _get_json, fetch_mexc


class MarketData:
    def __init__(self, bars15: int = 4000, bars4h: int = 1500, fetch=fetch_mexc):
        self.bars15, self.bars4h, self._fetch = bars15, bars4h, fetch
        self._c4: dict[str, tuple[float, pd.DataFrame]] = {}
        self._c15: dict[str, tuple[float, pd.DataFrame]] = {}
        self._fund: dict[str, tuple[float, float | None]] = {}

    def m15(self, coin: str) -> pd.DataFrame:
        """Cached until the next 15m candle can have closed, so engines sharing this object (the main agent and a companion instance) fetch once per bar."""
        now = time.time()
        hit = self._c15.get(coin)
        if hit and now < hit[0]:
            return hit[1]
        df = self._fetch(coin, "Min15", self.bars15)
        self._c15[coin] = ((int(now // 900) + 1) * 900 + 5, df)
        return df

    def h4(self, coin: str) -> pd.DataFrame:
        """Cached until the next 4H candle can have closed."""
        now = time.time()
        hit = self._c4.get(coin)
        if hit and now < hit[0]:
            return hit[1]
        df = self._fetch(coin, "Hour4", self.bars4h)
        nxt = (int(now // 14400) + 1) * 14400 + 5
        self._c4[coin] = (nxt, df)
        return df

    def funding(self, coin: str) -> float | None:
        """Current MEXC funding rate (fraction per period), cached 30 minutes; None when it cannot be read."""
        now = time.time()
        hit = self._fund.get(coin)
        if hit and now < hit[0]:
            return hit[1]
        try:
            v: float | None = float(_get_json(f"https://contract.mexc.com/api/v1/contract/funding_rate/{coin}_USDT")["data"]["fundingRate"])
        except Exception:
            v = None
        self._fund[coin] = (now + 1800, v)
        return v
