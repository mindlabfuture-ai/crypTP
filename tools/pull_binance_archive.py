"""Pull Binance spot klines from the public monthly archive. usage: python tools/pull_binance_archive.py OUTDIR 2026-11 BTCUSDT ETHUSDT ..."""
import io, sys, zipfile
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

BASE = "https://data.binance.vision/data/spot/monthly/klines"


def month(sym, tf, m):
    for attempt in range(5):
        try:
            r = requests.get(f"{BASE}/{sym}/{tf}/{sym}-{tf}-{m}.zip", timeout=30)
            if r.status_code == 404:
                return None                                  # before listing
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            d = pd.read_csv(z.open(z.namelist()[0]), header=None, usecols=range(6))
            d = d[pd.to_numeric(d[0], errors="coerce").notna()].astype(float)
            d.columns = ["ts", "open", "high", "low", "close", "volume"]
            d.loc[d["ts"] > 1e14, "ts"] //= 1000             # the archive switched to microseconds in 2025
            return d
        except (requests.RequestException, zipfile.BadZipFile):
            if attempt == 4:
                raise


def main():
    out, last, syms = sys.argv[1], sys.argv[2], sys.argv[3:]
    months = [str(p) for p in pd.period_range("2017-08", last, freq="M")]
    with ThreadPoolExecutor(12) as ex:
        for s in syms:
            for tf in ("4h", "15m"):
                got = list(ex.map(lambda m: month(s, tf, m), months))
                have = [i for i, g in enumerate(got) if g is not None]
                missing = [months[i] for i in range(have[0], len(months)) if got[i] is None]
                parts = [got[i] for i in have[1:]]           # drop the partial listing month
                d = pd.concat(parts).drop_duplicates("ts").sort_values("ts")
                d["ts"] = pd.to_datetime(d["ts"], unit="ms", utc=True)
                d.to_csv(f"{out}/{s}_{tf}.csv", index=False)
                step = pd.Timedelta(tf.replace("m", "min"))
                print(s, tf, len(d), d["ts"].iloc[0], d["ts"].iloc[-1], "gaps", int((d["ts"].diff() > step).sum()), "missing months", missing, flush=True)


if __name__ == "__main__":
    main()
