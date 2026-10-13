# crossboard

Dashboard for the 4H "100/200 EMA cross, then pull back to the 20 EMA" rule on MEXC USDT perpetuals. Screening and paper-trading aid only; it places no orders.

Tabs: **Signals** (rule met on the last closed 4H candle), **Armed** (cross within 20 days and price at the 20 EMA, waiting for the 3-candle breakout), **About to cross** (100 EMA within 1% of the 200 and closing), **Just crossed** (last 20 days), **All**. Closed 4H candles only. Stock and commodity perps are skipped. Signals whose 5R target would be below zero are skipped.

## Run locally
```
cd crossboard
pip install -r requirements.txt
uvicorn app:app --port 8000
```
The first scan takes about a minute, then it refreshes every 15 minutes.

## Deploy on Railway
1. In Railway: New Project, Deploy from GitHub repo, pick `mindlabfuture-ai/cryptp`.
2. Open the new service, Settings, set **Root Directory** to `crossboard`. Railway finds `requirements.txt` and the `Procfile` (`uvicorn app:app --host 0.0.0.0 --port $PORT`).
3. Settings, Networking, **Generate Domain**.
4. Variables (optional): `DASHBOARD_TOKEN` (then open the page with `?token=...`), `TOP` (default 150 perps), `MINVOL` (default 2000000 USDT 24h volume), `REFRESH_MIN` (default 15), `INCLUDE_NONCRYPTO=1`.
5. Open the generated URL. Health check path: `/healthz`.

Note: MEXC public data is read without keys. If Railway's region is blocked by MEXC, the page shows the error in the header line; redeploy in another region.

Basis: backtest +0.29R per trade over 4 years on 25 tokens, fees included; weak years exist. Not advice.
