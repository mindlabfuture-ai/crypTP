"""Pull a frozen coin list from the Binance archive as one .npz per pair (resumable). usage: python tools/pull_binance_universe.py LIST.txt OUTDIR [PART/PARTS]"""
import os, sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import pull_binance_archive as pba

ses = requests.Session()
ses.mount("https://", HTTPAdapter(pool_maxsize=16, max_retries=Retry(total=8, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503])))


class _R:                                                    # month() keeps its own error handling; only the transport is pooled
    get, RequestException = ses.get, requests.RequestException


def main():
    pba.requests = _R
    rows = [x.split() for x in open(sys.argv[1]) if x.strip() and x[0] != "#"]
    i, n = map(int, (sys.argv[3] if len(sys.argv) > 3 else "0/1").split("/"))
    with ThreadPoolExecutor(10) as ex:
        for s, a, b, _ in rows[i::n]:
            f = f"{sys.argv[2]}/{s}.npz"
            if os.path.exists(f):
                continue
            months, out, miss = [str(m) for m in pd.period_range(a, b, freq="M")][1:], {}, 0
            for tf in ("4h", "15m"):
                got = list(ex.map(lambda m: pba.month(s, tf, m), months))
                miss += sum(g is None for g in got)
                d = pd.concat([g for g in got if g is not None]).drop_duplicates("ts").sort_values("ts")
                out[tf] = d.to_numpy(float) if tf == "4h" else d.to_numpy(float)[:, :5]
            np.savez_compressed(f + ".tmp.npz", **{"h4": out["4h"], "m15": out["15m"]})
            os.replace(f + ".tmp.npz", f)
            print(s, len(out["4h"]), len(out["15m"]), "missing files", miss, flush=True)


if __name__ == "__main__":
    main()
