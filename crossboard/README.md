# crossboard

Dashboard for **Strategy A** (`/`), **Strategy AB** (`/ab`) and a **quantum watchlist** (`/watchlist`) on MEXC USDT perpetuals. The 1H day trade and Sweep Reversal Ladder tabs were removed on 2026-12-26 (their old links redirect to `/`; the ladder still has its own page in the main `cryptp` service). Screening and paper-trading aid only; it places no orders.

**Strategy AB** (`/ab`, JSON `/api/ab`), screens the same top-by-volume list (`AB_TOP`, default 150, `AB_MINVOL`) on 4H candles for the Strategy AB rule, long and short: a demand zone (confirmed 5/5 swing low plus a bullish FVG) armed by a close above the prior swing high, traded as a limit buy at the zone midpoint (stop below the zone, target the earlier swing high, at least 2.5R); shorts are the mirror (supply zone, close below the last swing low, limit sell). Order rows show the live limit order with the current funding rate and a 2x size hint for longs when funding is negative; Waiting rows are zones not yet armed. Retest with honest limit fills: -0.14R per trade over 2,321 trades, so the paper bot has it paused. Logic in `abcore.py`, a vendored copy of `cryptp/ab.py` (a test fails if they differ).


**Quantum watchlist** (`/watchlist`, JSON `/api/watchlist`): 17 coins with quantum protection live or planned, with 7/30/90-day changes and the current Strategy A and AB state of each. The coins and readiness notes are hand-written in `watchlist.py` (`COINS`, `CHECKED`) and do not update by themselves. It scans its coins whatever their volume, sends no Telegram message, and does not feed the paper bot.

**Strategy A** is the Trend Pullback Swing (candidate A). Tabs: **Signals** (rule met on the last closed 4H candle), **Armed** (cross within 20 days and price at the 20 EMA, waiting for the 3-candle breakout), **About to cross** (100 EMA within 1% of the 200 and closing), **Just crossed** (last 20 days), **All**. Closed 4H candles only. Stock and commodity perps are skipped. Signals whose 5R target would be below zero are skipped.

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

Basis: in the retest Strategy A made about +0.30R per trade on its 25 documented coins and about 0R on others since Sept 2022 (`docs/STRATEGY_A_RETEST_PREREG.md`). Not advice.

## Telegram alerts (BotFather)
1. In Telegram open **@BotFather**, send `/newbot`, pick a name and a username ending in `bot`. Copy the **bot token** it gives you.
2. Open your new bot and press **Start** (send it any message). For a group, add the bot to the group and send a message there.
3. Get your **chat id**: open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and read `message.chat.id` (a group id starts with `-`). Or message **@userinfobot**.
4. In Railway, open the crossboard service, Variables, and add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (do not paste the token anywhere else). Watchlist messages (tokens within `WATCH_HOURS`, default 24, of a cross, or that crossed in the last day) are on by default; set `ALERT_WATCH=0` to turn them off.
5. After Railway redeploys, open `/api/telegram-test` on the dashboard URL (add `?token=...` if you set `DASHBOARD_TOKEN`). You should get a test message.

Alerts: the watchlist message is the only crossboard alert; signals, armed setups and AB orders are not sent (the tradebot sends armed setups and entry fills). The first scan after each restart only records what exists and sends nothing, so restarts don't spam you.

## Trading monitor link
`/trades` just redirects to the tradebot worker's live monitor page (`TRADEBOT_URL`, `TRADEBOT_TOKEN`); crossboard only screens the watchlist. Trades, Brainer decisions, news state and risk limits are all on the worker page (`docs/TRADEBOT.md`).
