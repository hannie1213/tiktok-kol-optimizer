"""
Instant operator alerts through a Telegram bot (optional).

  TELEGRAM_BOT_TOKEN   from @BotFather
  TELEGRAM_CHAT_ID     your chat with the bot (see docs/DEPLOY-RENDER.md)

Both unset → nothing is sent. Failures are logged and never reach the caller,
so a Telegram outage can't break a payment submission.
"""
import json
import logging
import os
import urllib.request

from backend.service_config import get_config

log = logging.getLogger("notify")

TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()


def enabled() -> bool:
    return bool(get_config('telegram') or TOKEN and CHAT_ID)


def send_bot(cfg, text):
    req = urllib.request.Request(
        "https://api.telegram.org/bot" + cfg['bot_token'] + "/sendMessage",
        data=json.dumps({"chat_id": cfg['chat_id'], "text": text[:4000], "disable_web_page_preview": True}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        if not json.load(resp).get("ok"):
            raise ValueError("Telegram rejected the message")


def _post(method: str, body: dict) -> None:
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def telegram(text: str) -> bool:
    if not enabled():
        return False
    try:
        cfg = get_config("telegram")
        if cfg:
            send_bot(cfg, text)
            return True
        _post("sendMessage", {"chat_id": CHAT_ID, "text": text[:4000], "disable_web_page_preview": True})
        return True
    except Exception:          # noqa: BLE001 — an alert must never break the request
        log.warning("telegram alert failed")
        return False


def order_submitted(order: dict, base_url: str = "", has_proof: bool = False) -> bool:
    item = (f"{order['video_points']} AI video credits" if order['plan'] == "video_pack"
            else f"{order['plan']} × {order['months']} mo")
    lines = [
        "💳 Lumio: payment to check",
        f"Order {order['order_no']} · {item}",
        f"Method {order.get('payment_method') or 'Legacy QR'}",
        f"Amount {order['currency']} {order['amount']:.2f}",
        f"Account {order.get('email') or '-'}",
        f"Reference {order.get('reference') or '-'}" + (" · screenshot attached in admin" if has_proof else ""),
    ]
    if base_url:
        lines.append(f"{base_url.rstrip('/')}/admin.html")
    return telegram("\n".join(lines))
