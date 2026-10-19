"""Telegram notifications for the paper TRADER. Only two kinds are ever sent: an armed setup (a resting entry waiting to fill = the watchlist)
and an entry fill. Exits, halts, errors and cycle chatter stay in the log and on the dashboard. Off unless TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

from .model import AB, LADDER, Pos

NAMES = {"swing": "SWING", AB: "AB", LADDER: "LADDER"}


def telegram_notifier(token: str, chat_id: str, timeout: float = 20.0) -> Callable[[str], None]:
    def send(text: str) -> None:
        body = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=timeout).read()
    return send


def from_env() -> Callable[[str], None] | None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    return telegram_notifier(token, chat) if token and chat else None


def _px(v) -> str:
    return "-" if v is None else f"{v:.4g}" if v < 1 else f"{v:,.2f}" if v >= 100 else f"{v:.4f}"


def armed_text(title: str, p: Pos) -> str:
    levels = ", ".join(_px(x) for x in p.levels) if p.levels else _px(p.ref_price)
    return (f"{title}: WATCH {NAMES[p.strategy]} {'LONG' if p.side > 0 else 'SHORT'} {p.coin}\nArmed, waiting to fill at {levels}\n"
            f"Stop {_px(p.stop)}" + (f", target {_px(p.fixed_target)}" if p.fixed_target else "") + f", risk {p.risk_pct:.2f}%")


def entry_text(title: str, p: Pos) -> str:
    return (f"{title}: ENTRY {NAMES[p.strategy]} {'LONG' if p.side > 0 else 'SHORT'} {p.coin}\nPaper fill at {_px(p.entry)}, stop {_px(p.stop)}, "
            f"qty {p.filled_qty:.6g}, risk {p.risk_pct:.2f}%")
