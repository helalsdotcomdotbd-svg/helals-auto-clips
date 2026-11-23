"""Tiny Telegram Bot API client for the approval chat."""
import json, os
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def _call(method, files=None, http_timeout=60, **params):
    url = API.format(token=os.environ["TELEGRAM_BOT_TOKEN"], method=method)
    data = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
            for k, v in params.items() if v is not None}
    r = requests.post(url, data=data, files=files, timeout=http_timeout)
    body = r.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description')}")
    return body["result"]


CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")


def chat_id():
    if not CHAT_ID:
        raise RuntimeError("Telegram chat not linked yet: send /start to the bot")
    return CHAT_ID


def buttons(cid):
    return {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": f"ap:{cid}"},
        {"text": "❌ Cancel", "callback_data": f"cx:{cid}"},
        {"text": "✏️ Re-edit", "callback_data": f"re:{cid}"},
    ]]}


def more_button(source_id):
    return {"inline_keyboard": [[{"text": "➕ এই ক্লাস থেকে আরেকটা অংশ চাই", "callback_data": f"mo:{source_id}"}]]}


def get_updates(offset):
    return _call("getUpdates", offset=offset, timeout=0,
                 allowed_updates=["message", "callback_query"])


def send_video(path: Path, caption: str, markup=None, width=None, height=None, duration=None):
    with open(path, "rb") as f:
        return _call("sendVideo", files={"video": (path.name, f, "video/mp4")}, http_timeout=900,
                     chat_id=chat_id(), caption=caption[:1024], parse_mode="HTML",
                     supports_streaming="true", reply_markup=markup,
                     width=width, height=height, duration=duration)["message_id"]


def send_message(text, markup=None, reply_to=None):
    return _call("sendMessage", chat_id=chat_id(), text=text[:4000], parse_mode="HTML",
                 reply_markup=markup, reply_to_message_id=reply_to,
                 disable_web_page_preview="true")["message_id"]


def edit_caption(msg_id, caption, markup=None):
    try:
        _call("editMessageCaption", chat_id=chat_id(), message_id=msg_id, caption=caption[:1024],
              parse_mode="HTML", reply_markup=markup or {"inline_keyboard": []})
    except Exception as e:
        print("edit caption failed:", e)


def answer(callback_id, text=""):
    try:
        _call("answerCallbackQuery", callback_query_id=callback_id, text=text)
    except Exception:
        pass  # too old to answer; harmless
