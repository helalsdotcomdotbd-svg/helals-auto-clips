"""Runs every hour on GitHub.
 1. Read Telegram: button presses (Approve / Cancel / Re-edit) and the teacher's edit instructions.
 2. Approved clips  -> upload to YouTube + Facebook, send the links back on Telegram.
    Cancelled clips -> moved to 4_Rejected.
    Edit requests   -> Gemini turns the instruction into changes, the clip is re-made and sent again.
 3. New class video in Drive 1_Upload_Videos_Here -> Gemini finds every good part -> Short/Long videos
    are made, saved in 2_Clips_For_Approval and sent to Telegram with the three buttons.

python run.py            -> everything
python run.py --check    -> only print whether there is work (used to skip the heavy setup)
"""
import functools, html, os, re, subprocess, sys, time
from pathlib import Path

from common import CFG, WORK, log
import telegram as tg

PENDING, AWAIT_EDIT, EDIT_REQ, APPROVED, POSTED, CANCELLED, ERROR = (
    "pending", "awaiting_edit", "edit_requested", "approved", "posted", "cancelled", "error")


# ---------- helpers ----------
def probe(path: Path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "default=nw=1", str(path)],
                         capture_output=True, text=True, check=True).stdout
    d = dict(line.split("=", 1) for line in out.split() if "=" in line)
    return float(d.get("duration", 0)), int(d.get("width", 0) or 0), int(d.get("height", 0) or 0)


def fmt_len(sec):
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def telegram_copy(path: Path, kind: str) -> Path:
    """Telegram bots can send max 50 MB. Long videos get a smaller preview copy."""
    if path.stat().st_size < 45 * 1024 * 1024:
        return path
    dur, _, _ = probe(path)
    kbps = max(int(44 * 8 * 1024 / max(dur, 1)) - 64, 150)
    out = path.with_name(path.stem + "_preview.mp4")
    scale = "-2:480" if kind == "long" else "480:-2"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
                    "-vf", f"scale={scale}", "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kbps}k",
                    "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-c:a", "aac", "-b:a", "48k",
                    "-movflags", "+faststart", str(out)], check=True)
    return out


def caption(c, note=""):
    s = c["seg"]
    kind = "📱 Short (খাড়া)" if s["kind"] == "short" else "🖥 Long (বড়, আড়াআড়ি)"
    link = f'https://drive.google.com/file/d/{c["file_id"]}/view'
    text = (f"<b>{html.escape(s['seo_title'])}</b>\n"
            f"{kind} · {fmt_len(s['end_s'] - s['start_s'])} · {html.escape(s['language_spoken'])}\n\n"
            f"🎬 {html.escape(s['what_is_said_bn'])}\n\n"
            f"📝 {html.escape(s['description_bn'][:300])}\n"
            f"🏷 {html.escape(', '.join(s['tags'][:8]))}\n"
            f"📂 {html.escape(c['source_name'])} ({s['start']}-{s['end']}) · <a href=\"{link}\">Drive</a>")
    if note:
        text = f"{note}\n\n{text}"
    return text


# ---------- making clips ----------
def render_clip(src: Path, seg: dict, out: Path):
    from render import render_short, render_long
    fn = render_short if seg["kind"] == "short" else render_long
    return fn(src, seg["start_s"], seg["end_s"], seg["overlay_title_bn"], out, seg.get("hook_bn", ""))


def send_for_approval(cid, c, src_local: Path, drive, note=""):
    out = WORK / f"{cid}.mp4"
    render_clip(src_local, c["seg"], out)
    c["file_id"] = drive.upload(out, "drive_clips", "video/mp4")
    prev = telegram_copy(out, c["seg"]["kind"])
    dur, w, h = probe(prev)
    c["msg_id"] = tg.send_video(prev, caption(c, note), tg.buttons(cid), width=w, height=h, duration=int(dur))
    c["status"] = PENDING
    for p in {out, prev}:
        p.unlink(missing_ok=True)


def requeue(drive, state):
    """Class videos named in config "reprocess" go back to the inbox once (e.g. after an AI improvement)."""
    done = state.setdefault("reprocessed", [])
    names = [n for n in CFG.get("reprocess", []) if n not in done]
    if not names:
        return
    for f in drive.list("drive_processed", video_only=True):
        if f["name"] in names:
            drive.move(f["id"], "drive_inbox")
            log(f"Back to inbox: {f['name']}")
    done.extend(names)


def make_new(drive, state):
    from analyze import find_segments
    requeue(drive, state)
    videos = drive.list("drive_inbox", video_only=True)
    if not videos:
        return
    if time.time() < state.get("gemini_wait_until", 0):
        log("Gemini free limit reached earlier; waiting before the next class.")
        return
    v = videos[0]
    log(f"Processing {v['name']} ({int(v.get('size', 0)) // (1024 * 1024)} MB)")
    src = drive.download(v["id"], WORK / ("source" + Path(v["name"]).suffix))
    dur, _, _ = probe(src)
    try:
        segments = find_segments(src, dur)
    except RuntimeError as e:
        src.unlink(missing_ok=True)
        state["gemini_wait_until"] = time.time() + 3 * 3600  # try this class again in 3 hours
        log(f"{e}; will try again in 3 hours")
        return
    drive.move(v["id"], "drive_processed")
    if not segments:
        tg.send_message(f"ℹ️ <b>{html.escape(v['name'])}</b> ক্লাসে ভালো কোনো অংশ পাওয়া যায়নি।")
    else:
        tg.send_message(f"🎓 <b>{html.escape(v['name'])}</b> থেকে {len(segments)}টি ভিডিও বানানো হয়েছে। "
                        f"প্রতিটা দেখে বাটন চাপুন।\n\nনিজের পছন্দের কোনো অংশ চাইলে নিচের বাটন চাপুন।",
                        markup=tg.more_button(v["id"]))
    state.setdefault("sources", {})[v["id"]] = {"name": v["name"], "more_sent": True}
    stamp = time.strftime("%y%m%d%H%M")
    for i, seg in enumerate(segments, 1):
        cid = f"{stamp}{i:02d}"
        c = {"seg": seg, "source_id": v["id"], "source_name": v["name"], "created": time.strftime("%Y-%m-%d")}
        try:
            send_for_approval(cid, c, src, drive)
        except Exception as e:
            log(f"clip {cid} failed: {e}")
            c["status"] = ERROR
        state["clips"][cid] = c
        save(drive, state)
        read_telegram(drive, state)  # button presses made while this long job runs are handled right away
    src.unlink(missing_ok=True)


def offer_more_buttons(state):
    """One-time: classes processed before the ➕ button existed get the button now."""
    sources = state.setdefault("sources", {})
    for c in state["clips"].values():
        sid = c.get("source_id")
        if sid and sid not in sources:
            sources[sid] = {"name": c.get("source_name", ""), "more_sent": False}
    for sid, src in sources.items():
        if not src.get("more_sent"):
            tg.send_message(f"🎓 <b>{html.escape(src['name'])}</b> ক্লাস থেকে নিজের পছন্দের কোনো অংশ চাইলে "
                            "নিচের বাটন চাপুন।", markup=tg.more_button(sid))
            src["more_sent"] = True


def do_requests(drive, state):
    from analyze import find_segments
    reqs = state.setdefault("requests", {})
    for rid, r in list(reqs.items()):
        if r["status"] != "ready":
            continue
        r["status"] = "working"
        save(drive, state)
        src = None
        try:
            src = drive.download(r["source_id"], WORK / "request_source.mp4")
            dur, _, _ = probe(src)
            segments = find_segments(src, dur, request=r["text"])
            if not segments:
                tg.send_message("🔍 আপনার বলা অংশটা এই ক্লাসে খুঁজে পাইনি। একটু অন্যভাবে লিখে আবার "
                                "➕ বাটন চাপুন।", reply_to=r.get("prompt_id"))
            stamp = time.strftime("%y%m%d%H%M")
            for i, seg in enumerate(segments, 1):
                cid = f"{stamp}r{i}"
                c = {"seg": seg, "source_id": r["source_id"], "source_name": r["source_name"],
                     "created": time.strftime("%Y-%m-%d"), "requested": r["text"]}
                try:
                    send_for_approval(cid, c, src, drive, note="🎯 আপনার চাওয়া অংশ")
                except Exception as e:
                    log(f"requested clip {cid} failed: {e}")
                    c["status"] = ERROR
                state["clips"][cid] = c
            r["status"] = "done"
        except Exception as e:
            log(f"request {rid} failed: {e}")
            r["status"] = "ready" if r.get("tries", 0) < 2 else "failed"
            r["tries"] = r.get("tries", 0) + 1
            if r["status"] == "failed":
                tg.send_message(f"⚠️ অংশটা বানানো যায়নি ({html.escape(str(e))[:150]})। আবার ➕ বাটন চাপুন।")
        finally:
            if src:
                src.unlink(missing_ok=True)
        save(drive, state)


def redo_edits(drive, state):
    from analyze import parse_edit
    todo = [(cid, c) for cid, c in state["clips"].items() if c["status"] == EDIT_REQ]
    if not todo:
        return
    cache = {}
    for cid, c in todo:
        seg = c["seg"]
        try:
            e = parse_edit(seg, c.get("edit_text", ""))
            if e.get("kind") in ("short", "long"):
                seg["kind"] = e["kind"]
            for k in ("overlay_title_bn", "hook_bn", "seo_title", "description_bn"):
                if e.get(k):
                    seg[k] = e[k]
            if e.get("tags"):
                seg["tags"] = e["tags"]
            if c["source_id"] not in cache:
                src = WORK / f"src_{c['source_id']}.mp4"
                cache[c["source_id"]] = drive.download(c["source_id"], src)
            src = cache[c["source_id"]]
            total, _, _ = probe(src)
            seg["start_s"] = round(max(0.0, seg["start_s"] + float(e.get("start_shift_s") or 0)), 2)
            seg["end_s"] = round(min(total, seg["end_s"] + float(e.get("end_shift_s") or 0)), 2)
            if seg["end_s"] - seg["start_s"] < 5:
                raise ValueError("clip became too short")
            seg["start"], seg["end"] = fmt_len(seg["start_s"]), fmt_len(seg["end_s"])
            old = c.get("file_id")
            new_id = f"{cid}e"
            state["clips"].pop(cid)
            state["clips"][new_id] = c
            send_for_approval(new_id, c, src, drive, note=f"✏️ নতুন সংস্করণ: {html.escape(e.get('reply_bn', ''))}")
            if old:
                drive.delete(old)
        except Exception as ex:
            log(f"edit {cid} failed: {ex}")
            c["status"] = PENDING
            tg.send_message(f"⚠️ এডিট করা যায়নি ({html.escape(str(ex))[:200]})। আবার Re-edit চাপুন।",
                            reply_to=c.get("msg_id"))
        save(drive, state)
    for p in cache.values():
        p.unlink(missing_ok=True)



# ---------- daily posting schedule ----------
BD = __import__("datetime").timezone(__import__("datetime").timedelta(hours=6))
BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


def _slots(day):
    import datetime as dt
    out = []
    for t in CFG.get("post_times_bd", ["21:00"]):
        h, m = map(int, t.split(":"))
        out.append(dt.datetime(day.year, day.month, day.day, h, m, tzinfo=BD))
    return sorted(out)


def due_slot(state):
    """The latest posting time that has passed and was not used yet, else None."""
    import datetime as dt
    now = dt.datetime.now(BD)
    last = state.get("last_slot", "")
    passed = [t for t in _slots(now) if t <= now]
    if passed and passed[-1].strftime("%Y-%m-%d %H:%M") > last and now - passed[-1] < dt.timedelta(hours=2):
        return passed[-1]
    return None


def next_slots(state, n):
    """The next n posting times (as text in Bangla) for a queue of n videos."""
    import datetime as dt
    now = dt.datetime.now(BD)
    times, day = [], now
    due = due_slot(state)
    if due:
        times.append(due)
    while len(times) < n:
        times += [t for t in _slots(day) if t > now and t not in times]
        day += dt.timedelta(days=1)
    return times[:n]


def bn_time(t):
    import datetime as dt
    today = dt.datetime.now(BD).date()
    day = "আজ" if t.date() == today else "কাল" if t.date() == today + dt.timedelta(days=1) else t.strftime("%d/%m")
    h = t.hour % 12 or 12
    part = "দুপুর" if 12 <= t.hour < 16 else "বিকেল" if 16 <= t.hour < 18 else "সন্ধ্যা" if 18 <= t.hour < 20 \
        else "রাত" if t.hour >= 20 or t.hour < 5 else "সকাল"
    return f"{day} {part} {h}টা{'' if t.minute == 0 else ':' + str(t.minute).zfill(2)}".translate(BN_DIGITS)


def queue(state):
    return sorted([(cid, c) for cid, c in state["clips"].items() if c["status"] == APPROVED],
                  key=lambda x: x[1].get("approved_at", 0))


def pick_for_slot(state, slot):
    q = queue(state)
    if not q:
        return []
    want = "short" if slot.hour < 18 else "long"
    pref = [x for x in q if x[1]["seg"]["kind"] == want]
    return [(pref or q)[0]]


# ---------- publishing ----------
def publish_approved(drive, state):
    import publish as pub
    pub.FB_STATE = state
    slot = due_slot(state)
    if not slot:
        return
    todo = pick_for_slot(state, slot)
    if not todo:
        return
    state["last_slot"] = slot.strftime("%Y-%m-%d %H:%M")
    for cid, c in todo:
        s = c["seg"]
        tags = list(dict.fromkeys(s["tags"] + CFG["base_tags"]))
        while tags and len(",".join(tags)) > 480:
            tags.pop()
        hashtags = " ".join(dict.fromkeys([h if h.startswith("#") else "#" + h for h in s["hashtags"]]
                                          + CFG["base_hashtags"]))
        desc = f"{s['description_bn']}\n\n{CFG['description_footer']}\n\n{hashtags}"
        local = drive.download(c["file_id"], WORK / f"pub_{cid}.mp4")
        links = c.setdefault("links", {})
        errors = []
        targets = [("YouTube", CFG["upload_to_youtube"], pub.youtube)]
        for n, pid in enumerate(pub.page_ids()):
            targets.append((f"Facebook{'' if n == 0 else ' ' + str(n + 1)}", CFG["upload_to_facebook"],
                            functools.partial(pub.facebook, page=pid)))
        for name, enabled, fn in targets:
            if not enabled or links.get(name):
                continue
            try:
                links[name] = fn(local, s["kind"], s["seo_title"], desc, tags)
                log(f"{cid} {name} OK {links[name]}")
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                errors.append(f"{name}: {e} {body[:200]}")
        local.unlink(missing_ok=True)
        done = "\n".join(f"{k}: {v}" for k, v in links.items())
        if errors:
            c["status"] = ERROR
            tg.edit_caption(c["msg_id"], caption(c, "⚠️ আপলোডে সমস্যা হয়েছে। আবার চেষ্টা করতে Approve চাপুন।"),
                            tg.buttons(cid))
            tg.send_message("⚠️ " + html.escape("\n".join(errors))[:1500] + ("\n\n" + done if done else ""),
                            reply_to=c["msg_id"])
        else:
            c["status"] = POSTED
            drive.move(c["file_id"], "drive_posted")
            tg.edit_caption(c["msg_id"], caption(c, "✅ আপলোড হয়েছে"))
            tg.send_message("✅ আপলোড হয়েছে\n" + html.escape(done), reply_to=c["msg_id"])
        save(drive, state)


# ---------- reading Telegram ----------
def read_telegram(drive, state):
    updates = tg.get_updates(state.get("tg_offset", 0))
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        log(f"Update {u['update_id']}: {[k for k in u if k != 'update_id']} chat={m.get('chat', {}).get('type')} "
            f"text={(m.get('text') or '')[:12]!r}")
        if not tg.CHAT_ID and m.get("chat", {}).get("type") == "private":
            # first person to write to the bot in private becomes the owner; nobody else is ever accepted
            tg.CHAT_ID = state["chat_id"] = str(m["chat"]["id"])
            tg.send_message("✅ HELAL Clips বট চালু হয়েছে। নতুন ভিডিও তৈরি হলে এখানে অনুমোদনের জন্য আসবে।")
            continue
        if not tg.CHAT_ID:
            continue
        allowed = str(tg.CHAT_ID)
        cb = u.get("callback_query")
        msg = u.get("message")
        if cb:
            if str(cb["message"]["chat"]["id"]) != allowed:
                continue
            action, _, cid = cb.get("data", "").partition(":")
            if action == "mo":
                src = state.setdefault("sources", {}).get(cid) or {}
                tg.answer(cb["id"])
                pid = tg.send_message(
                    f"✍️ <b>{html.escape(src.get('name', 'এই ক্লাস'))}</b> থেকে কোন অংশটা চান? "
                    "এই মেসেজের <b>Reply</b> দিয়ে নিজের ভাষায় লিখুন।\n"
                    "যেমন: \"যে মহিলার সাথে ইংরেজিতে কথা বললাম, তার সবচেয়ে সুন্দর অংশ\" বা "
                    "\"শেষের দিকে যে ছাত্র হাসতে হাসতে উত্তর দিল, সেটা Short বানাও\"",
                    markup={"force_reply": True})
                state.setdefault("requests", {})[str(pid)] = {"source_id": cid, "source_name": src.get("name", ""),
                                                              "status": "await", "prompt_id": pid}
                continue
            c = state["clips"].get(cid)
            if not c or c["status"] in (POSTED, CANCELLED):
                tg.answer(cb["id"], "এই ভিডিওর কাজ আগেই শেষ হয়েছে")
                continue
            if action == "ap":
                c["status"] = APPROVED
                c["approved_at"] = time.time()
                pos = len(queue(state))
                when = bn_time(next_slots(state, pos)[-1])
                tg.answer(cb["id"], f"লাইনে রাখা হলো, পোস্ট হবে {when}")
                tg.edit_caption(c["msg_id"], caption(c, f"✅ Approve হয়েছে · লাইনে {pos} নম্বর · "
                                                        f"পোস্ট হবে আনুমানিক {when}".translate(BN_DIGITS)))
            elif action == "cx":
                c["status"] = CANCELLED
                tg.answer(cb["id"], "বাদ দেওয়া হলো")
                try:
                    drive.move(c["file_id"], "drive_rejected")
                except Exception as e:
                    log(f"move rejected failed: {e}")
                tg.edit_caption(c["msg_id"], caption(c, "❌ Cancel করা হয়েছে"))
            elif action == "re":
                c["status"] = AWAIT_EDIT
                tg.answer(cb["id"])
                c["prompt_id"] = tg.send_message(
                    "✏️ কী বদলাতে চান, এই মেসেজের <b>Reply</b> দিয়ে লিখে পাঠান।\n"
                    "যেমন: \"শিরোনাম হবে ...\", \"৫ সেকেন্ড আগে থেকে শুরু করো\", \"শেষটা আরেকটু পরে\", "
                    "\"এটা বড় ভিডিও বানাও\"",
                    markup={"force_reply": True}, reply_to=c["msg_id"])
        elif msg and str(msg["chat"]["id"]) == allowed and msg.get("text"):
            text = msg["text"].strip()
            if text.startswith("/"):
                if text.startswith("/status"):
                    counts = {}
                    for c in state["clips"].values():
                        counts[c["status"]] = counts.get(c["status"], 0) + 1
                    q = queue(state)
                    lines = [f"{i + 1}. {bn_time(t)} · {html.escape(c['seg']['seo_title'][:60])}"
                             for i, ((_, c), t) in enumerate(zip(q, next_slots(state, len(q))))]
                    tg.send_message("📊 " + (", ".join(f"{k}: {v}" for k, v in counts.items()) or "কিছু নেই")
                                    + ("\n\n🗓 পোস্টের লাইন:\n" + "\n".join(lines) if lines else ""))
                continue
            reply_to = (msg.get("reply_to_message") or {}).get("message_id")
            reqs = state.setdefault("requests", {})
            req = reqs.get(str(reply_to)) if reply_to else None
            if not req and not any(c["status"] == AWAIT_EDIT for c in state["clips"].values()):
                waiting = [r for r in reqs.values() if r["status"] == "await"]
                req = waiting[-1] if waiting else None
            if req and req["status"] == "await":
                req["text"], req["status"] = text, "ready"
                tg.send_message("👍 পেয়েছি। অংশটা খুঁজে এডিট করে কিছুক্ষণের মধ্যে পাঠাচ্ছি।", reply_to=msg["message_id"])
                continue
            target = None
            for cid, c in state["clips"].items():
                if c["status"] == AWAIT_EDIT and reply_to in (c.get("prompt_id"), c.get("msg_id")):
                    target = c
            if not target:  # no reply used: take the latest clip waiting for an edit
                waiting = [c for c in state["clips"].values() if c["status"] == AWAIT_EDIT]
                target = waiting[-1] if waiting else None
            if target:
                target["edit_text"] = text
                target["status"] = EDIT_REQ
                tg.send_message("👍 পেয়েছি, নতুন করে বানিয়ে পাঠাচ্ছি।", reply_to=msg["message_id"])
    save(drive, state)


# ---------- state ----------
_STATE_ID = None


def save(drive, state):
    global _STATE_ID
    _STATE_ID = drive.write_state(_STATE_ID, state, WORK / "state.json")


def main():
    global _STATE_ID
    from drive import Drive
    drive = Drive()
    _STATE_ID, state = drive.read_state()
    state.setdefault("clips", {})
    state.setdefault("tg_offset", 0)
    if not tg.CHAT_ID and state.get("chat_id"):
        tg.CHAT_ID = state["chat_id"]

    if "--check" in sys.argv:
        try:
            had = state.get("webhook")
            tg.ensure_webhook(state)
            if state.get("webhook") != had:
                save(drive, state)
                log(f"Telegram webhook: {state['webhook'] or 'off'}")
        except Exception as e:
            log(f"Webhook setup failed: {e}")
        try:
            me = tg._call("getMe")
            log(f"Bot: @{me.get('username')}, linked chat: {'yes' if tg.CHAT_ID else 'no'}")
        except Exception as e:
            log(f"Bot check failed: {e}")
        pending_updates = tg.get_updates(state["tg_offset"])
        log(f"Telegram updates waiting: {len(pending_updates)}")
        busy = bool(pending_updates
                    or (tg.CHAT_ID and time.time() >= state.get("gemini_wait_until", 0)
                        and drive.list("drive_inbox", video_only=True))
                    or any(c["status"] == EDIT_REQ for c in state["clips"].values())
                    or any(r["status"] == "ready" for r in state.get("requests", {}).values())
                    or any(c.get("source_id") not in state.get("sources", {}) for c in state["clips"].values())
                    or any(n not in state.get("reprocessed", []) for n in CFG.get("reprocess", []))
                    or (due_slot(state) and queue(state)))
        print(f"work={'true' if busy else 'false'}")
        with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
            f.write(f"work={'true' if busy else 'false'}\n")
        return

    import analyze

    def tick(last=[0.0]):
        if time.time() - last[0] < 15:
            return
        last[0] = time.time()
        before = state.get("tg_offset")
        read_telegram(drive, state)
        if state.get("tg_offset") != before:
            save(drive, state)
    analyze.TICK = tick

    read_telegram(drive, state)
    if not tg.CHAT_ID:
        log("Waiting for the teacher to press Start in the Telegram bot.")
        return
    offer_more_buttons(state)
    save(drive, state)
    publish_approved(drive, state)
    redo_edits(drive, state)
    do_requests(drive, state)
    make_new(drive, state)
    # anything pressed during the long work above
    read_telegram(drive, state)
    publish_approved(drive, state)
    redo_edits(drive, state)
    do_requests(drive, state)


if __name__ == "__main__":
    main()
