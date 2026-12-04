"""Minimal Telegram Bot API client (plain HTTPS requests, no extra library)."""
import html

import requests

from . import config
from .storage import get_state

API = "https://api.telegram.org/bot{token}/{method}"


def enabled():
    return bool(config.TELEGRAM_BOT_TOKEN)


def chat_id():
    return config.TELEGRAM_CHAT_ID or get_state().get("telegram_chat_id", "")


def _call(method, timeout=30, **kwargs):
    url = API.format(token=config.TELEGRAM_BOT_TOKEN, method=method)
    r = requests.post(url, timeout=timeout, **kwargs)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
    return data["result"]


def esc(text):
    return html.escape(str(text or ""))


def send_message(text, to=None, buttons=None):
    """text is HTML (use esc() for user content). buttons: list of rows of (label, callback_data)."""
    to = to or chat_id()
    if not (enabled() and to):
        return False
    payload = {"chat_id": to, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
    _call("sendMessage", json=payload)
    return True


def send_document(path, caption="", to=None):
    to = to or chat_id()
    if not (enabled() and to):
        return False
    with open(path, "rb") as f:
        _call("sendDocument", data={"chat_id": to, "caption": caption[:1000], "parse_mode": "HTML"},
              files={"document": f}, timeout=60)
    return True


def answer_callback(callback_id, text=""):
    try:
        _call("answerCallbackQuery", json={"callback_query_id": callback_id, "text": text})
    except Exception:
        pass


def get_updates(offset, timeout=25):
    return _call("getUpdates", timeout=timeout + 10,
                 json={"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]})


def download_file(file_id):
    info = _call("getFile", json={"file_id": file_id})
    url = f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}/{info['file_path']}"
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    name = info["file_path"].split("/")[-1]
    return name, r.content


_me = {}


def bot_username():
    if "username" not in _me:
        _me.update(_call("getMe", json={}))
    return _me.get("username", "")


def find_start_code(code):
    """Look through pending updates (without confirming them) for '/start <code>'. Returns (chat_id, first_name)."""
    updates = _call("getUpdates", timeout=20, json={"timeout": 0, "allowed_updates": ["message"]})
    for upd in reversed(updates):
        msg = upd.get("message") or {}
        if (msg.get("text") or "").strip() == f"/start {code}":
            return str(msg["chat"]["id"]), msg.get("from", {}).get("first_name", "")
    return None, None
