"""Tiny Telegram Bot API client for the approval chat."""
import json, os
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def fit(text, limit=1024):
    """Shorten an HTML caption without breaking a tag or an &entity; (Telegram refuses broken HTML)."""
    import re
    if len(text) <= limit:
        return text
    t = text[:limit - 20]
    if t.rfind("<") > t.rfind(">"):
        t = t[:t.rfind("<")]
    if t.rfind("&") > t.rfind(";"):
        t = t[:t.rfind("&")]
    opened = []
    for close, name in re.findall(r"<(/?)(\w+)[^>]*>", t):
        if close and opened and opened[-1] == name:
            opened.pop()
        elif not close:
            opened.append(name)
    return t.rstrip() + "…" + "".join(f"</{n}>" for n in reversed(opened))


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
    ], now_row(cid)]}


def now_row(cid):
    """Approve = the posting line; this one = posted everywhere within minutes (the teacher, 2026-12-23)."""
    return [{"text": "🚀 এখনই পোস্ট করো", "callback_data": f"nw:{cid}"}]


def queued_buttons(cid):
    """Under an approved clip that waits in the line: it can still be sent out at once."""
    return {"inline_keyboard": [now_row(cid)]}


def more_button(source_id):
    return {"inline_keyboard": [[{"text": "➕ এই ক্লাস থেকে আরেকটা অংশ চাই", "callback_data": f"mo:{source_id}"}]]}


def relay_key():
    """Shared key with the Cloudflare relay, derived from the bot token (same formula as the worker)."""
    import hashlib, hmac
    return hmac.new(os.environ["TELEGRAM_BOT_TOKEN"].encode(), b"helal-relay", hashlib.sha256).hexdigest()[:40]


def relay_url():
    from common import CFG
    return (CFG.get("relay_url") or "").rstrip("/")


def ensure_webhook(state):
    """Point Telegram at the relay once (or remove the webhook if the relay is switched off)."""
    url = relay_url()
    want = url + "/tg" if url else ""
    if state.get("webhook") == want:
        return
    if want:
        _call("setWebhook", url=want, secret_token=relay_key(),
              allowed_updates=["message", "callback_query"])
    else:
        _call("deleteWebhook")
    state["webhook"] = want


def get_updates(offset):
    url = relay_url()
    if not url:
        return _call("getUpdates", offset=offset, timeout=0,
                     allowed_updates=["message", "callback_query"])
    out = {}
    try:
        r = requests.get(f"{url}/updates", params={"offset": offset},
                         headers={"X-Key": relay_key()}, timeout=60)
        for u in r.json().get("result", []):
            out[u["update_id"]] = u
    except Exception as e:
        print(f"relay read failed: {e}", flush=True)
    try:  # the update that started this run (in case the relay list is slow to show it)
        u = json.loads(os.environ.get("UPDATE_JSON") or "null")
        if u and u.get("update_id", -1) >= offset:
            out.setdefault(u["update_id"], u)
    except ValueError:
        pass
    return [out[k] for k in sorted(out)]


def send_video(path: Path, caption: str, markup=None, width=None, height=None, duration=None):
    with open(path, "rb") as f:
        return _call("sendVideo", files={"video": (path.name, f, "video/mp4")}, http_timeout=900,
                     chat_id=chat_id(), caption=fit(caption), parse_mode="HTML",
                     supports_streaming="true", reply_markup=markup,
                     width=width, height=height, duration=duration)["message_id"]


def send_photo(path: Path, caption: str = "", reply_to=None):
    with open(path, "rb") as f:
        return _call("sendPhoto", files={"photo": (path.name, f, "image/jpeg")}, http_timeout=120,
                     chat_id=chat_id(), caption=fit(caption), parse_mode="HTML",
                     reply_to_message_id=reply_to)["message_id"]


def delete_message(message_id):
    return _call("deleteMessage", chat_id=chat_id(), message_id=message_id)


def send_message(text, markup=None, reply_to=None):
    return _call("sendMessage", chat_id=chat_id(), text=text[:4000], parse_mode="HTML",
                 reply_markup=markup, reply_to_message_id=reply_to,
                 disable_web_page_preview="true")["message_id"]


def edit_caption(msg_id, caption, markup=None):
    try:
        _call("editMessageCaption", chat_id=chat_id(), message_id=msg_id, caption=fit(caption),
              parse_mode="HTML", reply_markup=markup or {"inline_keyboard": []})
    except Exception as e:
        print("edit caption failed:", e)


def answer(callback_id, text=""):
    try:
        _call("answerCallbackQuery", callback_query_id=callback_id, text=text)
    except Exception:
        pass  # too old to answer; harmless
