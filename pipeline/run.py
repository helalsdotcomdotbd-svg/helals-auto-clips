"""Runs every hour on GitHub.
 1. Read Telegram: button presses (Approve / Cancel / Re-edit) and the teacher's edit instructions.
 2. Approved clips  -> upload to YouTube + Facebook, send the links back on Telegram.
    Cancelled clips -> moved to 4_Rejected.
    Edit requests   -> Gemini turns the instruction into changes, the clip is re-made and sent again.
 3. New class video in Drive "01 ক্লাসের ভিডিও" -> Gemini finds every good part -> Short/Long videos
    are made, saved in 2_Clips_For_Approval and sent to Telegram with the three buttons.

python run.py            -> everything
python run.py --check    -> only print whether there is work (used to skip the heavy setup)
"""
import functools, html, json, os, re, subprocess, sys, time
from pathlib import Path

from common import CFG, WORK, log, fix_brand_seg, foreign_letters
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
    kind = s.get("label_bn") or kind
    link = f'https://drive.google.com/file/d/{c["file_id"]}/view'
    text = (("⭐ <b>ছাত্রের প্রশংসা</b>\n" if s.get("is_testimonial") else "") +
            f"<b>{html.escape(s['seo_title'])}</b>\n"
            f"{kind} · {fmt_len(clip_len(s))}{' · ✂️ ' + str(len(s['cuts'])) + 'টি দুর্বল অংশ কাটা' if s.get('cuts') else ''} · {html.escape(s['language_spoken'])}\n\n"
            f"🎬 {html.escape(s['what_is_said_bn'])}\n\n"
            f"📝 {html.escape(s['description_bn'][:300])}\n"
            f"🏷 {html.escape(', '.join(s['tags'][:8]))}\n"
            f"📂 {html.escape(c['source_name'])}{' (' + s['start'] + '-' + s['end'] + ')' if s.get('start') else ''}"
            f" · <a href=\"{link}\">Drive</a>")
    if note:
        text = f"{note}\n\n{text}"
    return text


# ---------- alerts ----------
STATE = {}


def alert(key, text, every_h=6):
    """Tell the teacher about a problem on Telegram right away (the same problem at most once per every_h)."""
    sent = STATE.setdefault("alerts", {})
    if time.time() - sent.get(key, 0) < every_h * 3600:
        return
    try:
        tg.send_message("⚠️ " + text)
        sent[key] = time.time()
    except Exception as e:
        log(f"alert failed: {e}")


def explain_error(name, err):
    """A short Bangla explanation of an upload error, with what to do."""
    e = err.lower()
    if "invalid_grant" in e or ("google" in e and "token" in e):
        return "Google-এর লগইন চাবির মেয়াদ শেষ হয়ে গেছে। Claude-কে বলুন, নতুন চাবি বানিয়ে দেবে।"
    if name.startswith("Facebook") and ("token" in e or "oauth" in e or "session" in e or "190" in e):
        return "Facebook-এর চাবির (token) মেয়াদ শেষ হয়ে গেছে। Claude-কে বলুন, নতুন চাবি বানিয়ে দেবে।"
    if "quota" in e or "exceeded" in e:
        return f"{name}-এর আজকের সীমা শেষ। কাল আবার চেষ্টা হবে, Approve চাপলেই হবে।"
    return ""


# ---------- making clips ----------
def render_clip(src: Path, seg: dict, out: Path):
    from render import render_short, render_long
    fn = render_short if seg["kind"] == "short" else render_long
    return fn(src, seg["start_s"], seg["end_s"], seg["overlay_title_bn"], out, seg.get("hook_bn", ""),
              seg.get("cuts"), "praise" if seg.get("is_testimonial") else "class")


def make_thumb(clip: Path, seg: dict) -> Path:
    from render import make_thumbnail
    text = seg.get("thumb_text_bn") or seg.get("hook_bn") or seg["overlay_title_bn"]
    tag = "ছাত্রের প্রশংসা" if seg.get("is_testimonial") else "লাইভ ক্লাস"
    return make_thumbnail(clip, text, clip.with_name(clip.stem + "_thumb.jpg"), tag,
                          "praise" if seg.get("is_testimonial") else "class")


def clip_len(seg):
    from render import keep_ranges
    return sum(b - a for a, b in keep_ranges(seg["start_s"], seg["end_s"], seg.get("cuts")))


EDIT_MARGIN = 30  # seconds kept before and after a clip, so a re-edit can still move its start/end


def make_edit_copy(drive, c, src_local: Path):
    """A small copy of just this clip's part of the class (plus a margin). With it a clip can be re-edited
    after the big class video has been deleted from Drive, so class videos can go much sooner."""
    seg = c["seg"]
    a = max(0.0, seg["start_s"] - EDIT_MARGIN)
    b = seg["end_s"] + EDIT_MARGIN
    out = WORK / "edit_copy.mp4"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.2f}", "-to", f"{b:.2f}",
                    "-i", str(src_local), "-vf", "scale='min(1920,iw)':-2", "-c:v", "libx264", "-preset",
                    "veryfast", "-crf", "24", "-c:a", "aac", "-b:a", "128k", str(out)], check=True)
    c["raw_id"] = drive.upload(out, "drive_edit_copies", "video/mp4")
    c["raw_off"] = round(a, 2)
    out.unlink(missing_ok=True)


def final_review(c, src_local: Path, out: Path, rounds=2):
    """Gemini watches the FINISHED clip like a senior editor: what is it for, will viewers like it, and is
    anything still ugly (stuck, fillers, noise, Bangla slips in English talk...). Ugly bits are cut and the clip
    is made again, then checked again. Returns a note for the teacher, or "drop" if it is not worth sending."""
    from analyze import review_clip, review_cuts
    seg = c["seg"]
    keep_anyway = seg.get("is_testimonial") or c.get("requested")
    extra_cuts, r = 0, None
    for n in range(rounds):
        try:
            r = review_clip(out, seg)
        except Exception as e:
            log(f"  final review failed: {e}")
            r = None
        if r is None:
            return "⚠️ শেষ যাচাই করা যায়নি (Gemini ব্যস্ত বা সীমা শেষ)। দেখে Approve করুন।" + (
                f"\n✂️ শেষ যাচাইয়ে আরও {extra_cuts}টি অসুন্দর অংশ কাটা হয়েছে" if extra_cuts else "")
        log(f"  final review: {r['verdict']} {r['interest_score']}/10, {len(r.get('cut') or [])} bits to cut")
        seg["review"] = {"interest_score": r.get("interest_score"), "purpose_bn": r.get("purpose_bn", "")[:200]}
        if r["verdict"] == "drop" and not keep_anyway and r["interest_score"] <= 4:
            log("  dropped by the final review")
            return "drop"
        if not r.get("cut"):
            break
        new = review_cuts(seg, r)
        if new is None:  # too much is bad
            if keep_anyway:
                break
            log("  dropped: too much would have to be cut")
            return "drop"
        if new == (seg.get("cuts") or []):
            break
        extra_cuts += len(r["cut"])
        seg["cuts"] = new
        render_clip(src_local, seg, out)
    note = (f"🔎 শেষ যাচাই: {html.escape(r['purpose_bn'])}\n"
            f"👥 দর্শকের প্রতিক্রিয়া: {html.escape(r['audience_reaction_bn'])} (আগ্রহ {r['interest_score']}/10)")
    if extra_cuts:
        note += f"\n✂️ শেষ যাচাইয়ে আরও {extra_cuts}টি অসুন্দর অংশ কেটে নতুন করে বানানো হয়েছে"
    return note.translate(BN_DIGITS)


def send_for_approval(cid, c, src_local: Path, drive, note=""):
    from analyze import proofread
    try:
        fixed = proofread(c["seg"])
    except Exception as e:
        fixed = ""
        log(f"proofread failed: {e}")
    check = ("✅ বানান ও ব্যাকরণ চেক করা হয়েছে" + (f" (ঠিক করা হয়েছে: {html.escape(fixed[:200])})" if fixed else "")
             if c["seg"].get("proofread") else "")
    note = "\n".join(x for x in (note, check) if x)
    fix_brand_seg(c["seg"])  # the centre's name always spelled exactly right (video text, captions, tags)
    out = WORK / f"{cid}.mp4"
    if c["seg"].get("progress"):  # before / after video: built from the two kept moments
        from progress import render_from_moments
        render_from_moments(drive, c["seg"], out)
    else:
        render_clip(src_local, c["seg"], out)
        verdict = final_review(c, src_local, out)
        if verdict == "drop":
            out.unlink(missing_ok=True)
            c["status"] = CANCELLED
            c["dropped"] = "final review"
            return
        note = "\n".join(x for x in (note, verdict) if x)
    c["file_id"] = drive.upload(out, "drive_clips", "video/mp4")
    if src_local and not c.get("raw_id"):
        try:
            make_edit_copy(drive, c, src_local)
        except Exception as e:
            log(f"edit copy failed: {e}")
    prev = telegram_copy(out, c["seg"]["kind"])
    dur, w, h = probe(prev)
    c["msg_id"] = tg.send_video(prev, caption(c, note), tg.buttons(cid), width=w, height=h, duration=int(dur))
    c["status"] = PENDING
    if c["seg"]["kind"] == "long":
        try:
            th = make_thumb(out, c["seg"])
            tg.send_photo(th, "🖼 এই ভিডিওর থাম্বনেইল (YouTube ও Facebook-এ এটাই যাবে)। বদলাতে চাইলে Re-edit চেপে "
                              "লিখুন, যেমন: \"থাম্বনেইলে লিখো ...\"", reply_to=c["msg_id"])
            th.unlink(missing_ok=True)
        except Exception as e:
            log(f"thumbnail failed: {e}")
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


HEAR_TRIES = 4  # a class is judged only when all of it was heard; after this many tries, with what was heard


def make_new(drive, state):
    from analyze import PartsMissing, class_pieces, find_segments
    requeue(drive, state)
    videos = drive.list("drive_inbox", video_only=True)
    if not videos:
        return
    if time.time() < state.get("gemini_wait_until", 0):
        log("Gemini free limit reached earlier; waiting before the next class.")
        return
    done_names = {x.get("name") for x in state.get("sources", {}).values()} - set(CFG.get("reprocess", []))
    for dup in [x for x in videos if x["name"] in done_names]:
        # the same class was uploaded again: never make the same clips twice
        drive.move(dup["id"], "drive_processed")
        log(f"Already made clips from {dup['name']}; skipped the second copy")
        videos.remove(dup)
    if not videos:
        return
    v = videos[0]
    log(f"Processing {v['name']} ({int(v.get('size', 0)) // (1024 * 1024)} MB)")
    src = drive.download(v["id"], WORK / ("source" + Path(v["name"]).suffix))
    dur, _, _ = probe(src)
    memo = state.setdefault("heard", {}).setdefault(v["id"], {"tries": 0, "pieces": {}})
    last_try = memo["tries"] >= HEAR_TRIES - 1
    try:
        segments = find_segments(src, dur, heard=memo["pieces"], accept_missing=last_try)
    except PartsMissing as e:
        # 2026-12-22: 4 of 5 parts were never heard and the class was still called "nothing good"
        src.unlink(missing_ok=True)
        memo["tries"] += 1
        state["gemini_wait_until"] = time.time() + 3600
        log(f"{e}; the missing parts will be tried again in 1 hour")
        return
    except RuntimeError as e:
        src.unlink(missing_ok=True)
        state["gemini_wait_until"] = time.time() + 3 * 3600  # try this class again in 3 hours
        log(f"{e}; will try again in 3 hours")
        alert("gemini", f"আজ Gemini-র ফ্রি সীমা শেষ হয়ে গেছে, তাই <b>{html.escape(v['name'])}</b> ক্লাসটা "
                        f"এখন এডিট করা গেল না। ৩ ঘণ্টা পর নিজে থেকেই আবার চেষ্টা হবে, আপনাকে কিছু করতে হবে না।", 20)
        return
    state["heard"].pop(v["id"], None)
    drive.move(v["id"], "drive_processed")
    if not segments and len(memo["pieces"]) < len(class_pieces(dur)):
        tg.send_message(f"⚠️ Gemini ব্যস্ত থাকায় <b>{html.escape(v['name'])}</b> ক্লাসের সবটা শোনা যায়নি। "
                        "যতটুকু শোনা গেছে, তাতে ভালো অংশ পাওয়া যায়নি। Claude-কে জানান।")
    elif not segments:
        tg.send_message(f"ℹ️ <b>{html.escape(v['name'])}</b> ক্লাসে পোস্ট করার মতো সেরা কোনো অংশ পাওয়া যায়নি "
                        "(এখন শুধু সেরাগুলোই নেওয়া হয়)। তবু কোনো অংশ চাইলে নিচের বাটন চাপুন।",
                        markup=tg.more_button(v["id"]))
    else:
        tg.send_message(f"🎓 <b>{html.escape(v['name'])}</b> থেকে {len(segments)}টি ভিডিও বানানো হয়েছে। "
                        f"প্রতিটা দেখে বাটন চাপুন।\n\nনিজের পছন্দের কোনো অংশ চাইলে নিচের বাটন চাপুন।",
                        markup=tg.more_button(v["id"]))
    state.setdefault("sources", {})[v["id"]] = {"name": v["name"], "more_sent": True, "testi_checked": True}
    stamp = time.strftime("%y%m%d%H%M")
    cids = [f"{stamp}{i:02d}" for i in range(1, len(segments) + 1)]
    for i, seg in enumerate(segments, 1):
        cid = f"{stamp}{i:02d}"
        c = {"seg": seg, "source_id": v["id"], "source_name": v["name"], "created": time.strftime("%Y-%m-%d")}
        try:
            send_for_approval(cid, c, src, drive)
        except Exception as e:
            log(f"clip {cid} failed: {e}")
            c["status"] = ERROR
            alert("clip", f"একটা ক্লিপ বানাতে সমস্যা হয়েছে ({html.escape(str(e))[:150]})। বাকিগুলো ঠিক আছে।", 3)
        state["clips"][cid] = c
        save(drive, state)
        read_telegram(drive, state)  # button presses made while this long job runs are handled right away
    try:  # before / after videos of students who spoke again
        import progress
        new = progress.save_moments(drive, state, src, v["id"], v["name"], segments, cids)
        save(drive, state)
        if new:
            progress.make_pairs(drive, state, new, send_for_approval)
            save(drive, state)
    except Exception as e:
        log(f"before/after step failed: {e}")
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
        if r.get("auto") and time.time() < state.get("gemini_wait_until", 0):
            continue  # automatic scans wait for the Gemini limit; the teacher's own requests always try
        r["status"] = "working"
        save(drive, state)
        src = None
        try:
            src = drive.download(r["source_id"], WORK / "request_source.mp4")
            dur, _, _ = probe(src)
            segments = find_segments(src, dur, request=r["text"])
            if not segments and r.get("auto"):
                log(f"no praise moments in {r['source_name']}")
            elif not segments:
                tg.send_message("🔍 আপনার বলা অংশটা এই ক্লাসে খুঁজে পাইনি। একটু অন্যভাবে লিখে আবার "
                                "➕ বাটন চাপুন।", reply_to=r.get("prompt_id"))
            stamp = time.strftime("%y%m%d%H%M")
            for i, seg in enumerate(segments, 1):
                cid = f"{stamp}r{i}"
                c = {"seg": seg, "source_id": r["source_id"], "source_name": r["source_name"],
                     "created": time.strftime("%Y-%m-%d"), "requested": r["text"]}
                try:
                    send_for_approval(cid, c, src, drive, note="⭐ পুরনো ক্লাস থেকে ছাত্রের প্রশংসা" if r.get("auto")
                                      else "🎯 আপনার চাওয়া অংশ")
                except Exception as e:
                    log(f"requested clip {cid} failed: {e}")
                    c["status"] = ERROR
                state["clips"][cid] = c
            r["status"] = "done"
        except RuntimeError as e:
            if r.get("auto"):
                log(f"auto scan {rid} paused: {e}")
                r["status"] = "ready"
                state["gemini_wait_until"] = time.time() + 3 * 3600
                continue
            log(f"request {rid} failed: {e}")
            r["status"] = "ready" if r.get("tries", 0) < 2 else "failed"
            r["tries"] = r.get("tries", 0) + 1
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


TESTI_TEXT = ("ছাত্র যেখানে হাসিমুখে প্রতিষ্ঠান (HELAL'S English Centre), শিক্ষক বা ক্লাসের প্রশংসা করেছে, "
              "ধন্যবাদ দিয়েছে বা ভালো রিভিউ দিয়েছে, সব অংশ")


def testimonial_backfill(drive, state):
    """Classes made before praise moments were looked for: scan each once for testimonials,
    one class at a time and only when no new class is waiting (new classes come first)."""
    if not CFG.get("testimonial_backfill", True) or time.time() < state.get("gemini_wait_until", 0):
        return
    reqs = state.setdefault("requests", {})
    if any(r.get("auto") and r["status"] in ("ready", "working") for r in reqs.values()):
        return
    if drive.list("drive_inbox", video_only=True):
        return
    done = state.setdefault("testi_scanned", [])
    for sid, src in state.get("sources", {}).items():
        if sid in done or src.get("deleted") or src.get("testi_checked"):
            continue
        done.append(sid)
        reqs[f"auto_{sid}"] = {"source_id": sid, "source_name": src.get("name", ""), "status": "ready",
                               "text": TESTI_TEXT, "auto": True}
        log(f"Testimonial scan queued for {src.get('name')}")
        save(drive, state)
        return


def from_plan(c):
    """The system's own talking video, re-made from its saved plan. A finished video made outside (imported) can
    also say "talking", but it has no plan: only its texts can change."""
    return bool(c["seg"].get("talking")) and not c.get("imported")


def redo_edits(drive, state):
    from analyze import parse_edit
    todo = [(cid, c) for cid, c in state["clips"].items() if c["status"] == EDIT_REQ]
    if not todo:
        return
    cache = {}
    for cid, c in todo:
        seg = c["seg"]
        if from_plan(c):  # the teacher's own video: re-made from its saved plan
            try:
                import talking
                talking.redo(drive, state, cid, c, save)
            except Exception as ex:
                log(f"edit {cid} failed: {ex}")
                c["status"] = PENDING
                tg.send_message(f"⚠️ এডিট করা যায়নি ({html.escape(str(ex))[:200]})। আবার Re-edit চাপুন।",
                                reply_to=c.get("msg_id"))
            save(drive, state)
            continue
        times = (seg["start_s"], seg["end_s"], seg.get("cuts"), c.get("raw_id"))
        try:
            e = parse_edit(seg, c.get("edit_text", ""))
            if e.get("kind") in ("short", "long") and not c.get("imported"):
                seg["kind"] = e["kind"]
            for k in ("overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn"):
                if e.get(k):
                    seg[k] = e[k]
            if e.get("tags"):
                seg["tags"] = e["tags"]
            if c.get("imported"):  # finished video made outside: only the post texts can change
                c["status"] = PENDING
                tg.edit_caption(c["msg_id"], caption(c, f"✏️ লেখা বদলানো হয়েছে: {html.escape(e.get('reply_bn', ''))}"),
                                tg.buttons(cid))
                save(drive, state)
                continue
            if seg.get("progress"):  # before / after video: only the texts change
                old = c.get("file_id")
                new_id = f"{cid}e"
                state["clips"].pop(cid)
                state["clips"][new_id] = c
                send_for_approval(new_id, c, None, drive, note=f"✏️ নতুন সংস্করণ: {html.escape(e.get('reply_bn', ''))}")
                if old:
                    drive.delete(old)
                save(drive, state)
                continue
            gone = state.get("sources", {}).get(c["source_id"], {}).get("deleted")
            if gone and c.get("raw_id"):
                # the big class video was deleted: work on the clip's own small copy (times shifted)
                key = "raw_" + c["raw_id"]
                if key not in cache:
                    cache[key] = drive.download(c["raw_id"], WORK / f"{key}.mp4")
                src = cache[key]
                off = c.get("raw_off", 0.0)
            else:
                if c["source_id"] not in cache:
                    src = WORK / f"src_{c['source_id']}.mp4"
                    cache[c["source_id"]] = drive.download(c["source_id"], src)
                src = cache[c["source_id"]]
                off = 0.0
            if off:
                seg["start_s"] -= off
                seg["end_s"] -= off
                seg["cuts"] = [[x - off, y - off] for x, y in seg.get("cuts") or []]
            total, _, _ = probe(src)
            seg["start_s"] = round(max(0.0, seg["start_s"] + float(e.get("start_shift_s") or 0)), 2)
            seg["end_s"] = round(min(total, seg["end_s"] + float(e.get("end_shift_s") or 0)), 2)
            if seg["end_s"] - seg["start_s"] < 5:
                raise ValueError("clip became too short")
            raw_before = c.get("raw_id")
            if off:
                c["raw_id"] = "keep"  # do not make a new copy from the copy
            else:
                c.pop("raw_id", None)  # a fresh copy is made from the full class for the new start/end
            old = c.get("file_id")
            new_id = f"{cid}e"
            state["clips"].pop(cid)
            state["clips"][new_id] = c
            try:
                send_for_approval(new_id, c, src, drive, note=f"✏️ নতুন সংস্করণ: {html.escape(e.get('reply_bn', ''))}")
            finally:
                if off:  # back to times in the original class
                    c["raw_id"] = raw_before
                    seg["start_s"] = round(seg["start_s"] + off, 2)
                    seg["end_s"] = round(seg["end_s"] + off, 2)
                    seg["cuts"] = [[round(x + off, 2), round(y + off, 2)] for x, y in seg.get("cuts") or []]
            seg["start"], seg["end"] = fmt_len(seg["start_s"]), fmt_len(seg["end_s"])
            if old:
                drive.delete(old)
            if not off and raw_before and raw_before != c.get("raw_id"):
                try:
                    drive.delete(raw_before)
                except Exception:
                    pass
        except Exception as ex:
            if c["seg"] is seg and not seg.get("progress"):
                seg["start_s"], seg["end_s"], cuts, raw = times
                if cuts is not None:
                    seg["cuts"] = cuts
                if raw:
                    c["raw_id"] = raw
            log(f"edit {cid} failed: {ex}")
            c["status"] = PENDING
            tg.send_message(f"⚠️ এডিট করা যায়নি ({html.escape(str(ex))[:200]})। আবার Re-edit চাপুন।",
                            reply_to=c.get("msg_id"))
        save(drive, state)
    for p in cache.values():
        p.unlink(missing_ok=True)



# ---------- finished videos made outside this system ----------
def ready_waiting(drive):
    if not CFG.get("drive_ready"):
        return []
    return [f for f in drive.list("drive_ready") if f["name"].lower().endswith(".json")]


def import_ready(drive, state):
    """Finished videos edited elsewhere (e.g. by Claude) wait in Drive "8_Ready_To_Post" as NAME.mp4 +
    NAME.json (post texts, same fields as an AI clip) + optional NAME.jpg (thumbnail). They go to Telegram
    for approval exactly as they are (no AI editing); Approve queues them like any clip."""
    if not CFG.get("drive_ready"):
        return
    by = {}
    for f in drive.list("drive_ready"):
        stem, ext = os.path.splitext(f["name"])
        by.setdefault(stem, {})[ext.lower()] = f
    done = state.setdefault("ready_done", [])
    for stem, fs in by.items():
        v, meta = fs.get(".mp4"), fs.get(".json")
        if not v or not meta or v["id"] in done:
            continue
        local = None
        try:
            mp = drive.download(meta["id"], WORK / f"ready_{stem}.json")
            seg = json.loads(mp.read_text(encoding="utf-8-sig"))
            mp.unlink(missing_ok=True)
            local = drive.download(v["id"], WORK / f"ready_{stem}.mp4")
            dur, w, h = probe(local)
            seg.setdefault("kind", "short" if h > w and dur <= 90 else "long")
            seg.setdefault("start_s", 0.0)
            seg.setdefault("end_s", round(dur, 2))
            seg.setdefault("start", "")
            seg.setdefault("language_spoken", "বাংলা")
            seg.setdefault("proofread", True)
            fix_brand_seg(seg)
            sid = f"ready_{v['id']}"
            cid = "r" + time.strftime("%y%m%d%H%M")
            while cid in state["clips"]:  # two ready videos in the same minute
                cid += "x"
            c = {"seg": seg, "source_id": sid, "source_name": v["name"], "created": time.strftime("%Y-%m-%d"),
                 "file_id": v["id"], "imported": True, "priority": bool(seg.get("priority"))}
            state.setdefault("sources", {})[sid] = {"name": v["name"], "more_sent": True, "testi_checked": True,
                                                    "deleted": True}
            for oid, oc in state["clips"].items():  # a corrected version replaces the earlier one
                if (seg.get("replaces") and oc.get("imported") and oc.get("source_name") == seg["replaces"]
                        and oc["status"] in (PENDING, AWAIT_EDIT, EDIT_REQ, APPROVED, ERROR)):
                    oc["status"] = CANCELLED
                    try:
                        drive.move(oc["file_id"], "drive_rejected")
                        tg.edit_caption(oc["msg_id"], caption(oc, "❌ বাতিল: নতুন ঠিক করা সংস্করণ নিচে পাঠানো হলো"))
                    except Exception as e:
                        log(f"cancel old version {oid}: {e}")
            drive.move(v["id"], "drive_clips")
            if fs.get(".jpg"):
                seg["thumb_file_id"] = fs[".jpg"]["id"]
                drive.move(fs[".jpg"]["id"], "drive_clips")
            prev = telegram_copy(local, "short" if h > w else "long")
            pd, pw, ph = probe(prev)
            c["msg_id"] = tg.send_video(prev, caption(c, "🎬 Claude-এর এডিট করা ভিডিও, পোস্টের জন্য রেডি"),
                                        tg.buttons(cid), width=pw, height=ph, duration=int(pd))
            c["status"] = PENDING
            if seg.get("thumb_file_id"):
                th = drive.download(seg["thumb_file_id"], WORK / f"ready_{stem}.jpg")
                tg.send_photo(th, "🖼 থাম্বনেইল (YouTube ও Facebook-এ এটাই যাবে)", reply_to=c["msg_id"])
                th.unlink(missing_ok=True)
            if seg.get("personal_caption_bn"):
                tg.send_message("👤 আপনার ব্যক্তিগত Facebook আইডির জন্য (পেজের পোস্ট Share করে এটা লিখে দিন):\n\n"
                                + html.escape(seg["personal_caption_bn"]), reply_to=c["msg_id"])
            if prev != local:
                prev.unlink(missing_ok=True)
            drive.delete(meta["id"])
            state["clips"][cid] = c
            done.append(v["id"])
            log(f"ready video {v['name']} sent for approval as {cid}")
        except Exception as e:
            log(f"ready video {stem} failed: {e}")
            alert("ready", f"রেডি ভিডিও <b>{html.escape(stem)}</b> টেলিগ্রামে পাঠাতে সমস্যা: {html.escape(str(e))[:150]}", 6)
        finally:
            if local:
                local.unlink(missing_ok=True)
        save(drive, state)

# ---------- daily posting schedule ----------
BD = __import__("datetime").timezone(__import__("datetime").timedelta(hours=6))
BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


def post_times():
    """Posting times: from config, or the ones the analytics clearly found better for our audience."""
    L = STATE.get("learnings") or {}
    conf = CFG.get("post_times_bd", ["21:00"])
    learned = L.get("post_times_bd") or []
    if not (CFG.get("learn_post_times", True) and L.get("confidence") in ("medium", "high") and len(learned) == 3):
        return conf
    # the teacher chose how MANY posts a day (4 on 2026-12-07); the analytics only move the times. Before
    # 2026-12-13 the 3 learned times replaced all 4 and one daily post was silently lost: keep the learned
    # times and fill up with the teacher's times that are at least 2 hours away from them
    def mins(t):
        h, m = map(int, t.split(":"))
        return h * 60 + m
    out = []
    for t in sorted(learned):  # 2026-12-19 the analytics gave 20:04 and 20:22: two posts 18 minutes apart
        if all(abs(mins(t) - mins(x)) >= 110 for x in out):
            out.append(t)
    for t in conf:
        if len(out) >= len(conf):
            break
        if all(abs(mins(t) - mins(x)) >= 110 for x in out):
            out.append(t)
    return sorted(out)


def _slots(day):
    import datetime as dt
    out = []
    for t in post_times():
        h, m = map(int, t.split(":"))
        out.append(dt.datetime(day.year, day.month, day.day, h, m, tzinfo=BD))
    return sorted(out)


def due_slot(state):
    """The latest posting time that has passed and was not used yet, else None."""
    import datetime as dt
    now = dt.datetime.now(BD)
    last = state.get("last_slot", "")
    # GitHub's timer often starts runs late (sometimes an hour or more): a missed time is still posted
    # as long as the next posting time has not come yet (so never two videos at once)
    slots = _slots(now - dt.timedelta(days=1)) + _slots(now)
    passed = [t for t in slots if t <= now]
    if passed and passed[-1].strftime("%Y-%m-%d %H:%M") > last and now - passed[-1] < dt.timedelta(hours=10):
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
    part = "দুপুর" if 12 <= t.hour < 15 else "বিকেল" if 15 <= t.hour < 18 else "সন্ধ্যা" if 18 <= t.hour < 20 \
        else "রাত" if t.hour >= 20 or t.hour < 5 else "সকাল"
    return f"{day} {part} {h}{'টা' if t.minute == 0 else ':' + str(t.minute).zfill(2)}".translate(BN_DIGITS)


NOW_RE = re.compile(r"^\s*(এখনই|এখনি|এক্ষুনি)(\s+পোস্ট(\s+(করো|করুন|কর|দাও|দিন))?)?\s*[।.!]*\s*$")


def clean_letters(seg):
    """2026-12-22: the light Gemini model put Tamil letters inside a Bangla word. Before posting: ask for a
    correction, and a word that still has foreign letters is left out."""
    keys = ("seo_title", "title_alt_bn", "description_bn", "caption_alt_bn", "tags", "hashtags")
    if not any(foreign_letters(seg.get(k)) for k in keys):
        return
    log("Foreign letters in the post texts: correcting")
    try:
        from analyze import proofread
        proofread(seg)
    except Exception as e:
        log(f"proofread failed: {e}")
    for k in keys:
        v = seg.get(k)
        if isinstance(v, list):
            seg[k] = [x for x in v if not foreign_letters(x)]
        elif foreign_letters(v):
            seg[k] = "\n".join(" ".join(w for w in line.split(" ") if not foreign_letters(w)) for line in v.split("\n"))


def tell_front_line(state):
    """Student videos approved before they were moved forward: show the new posting time and the "now" button."""
    front = [(cid, c) for cid, c in queue(state) if front_line(c)]
    for cid, c in front:
        if c.get("front_told") or c.get("now") or not c.get("msg_id"):
            continue
        when = bn_time(planned(state, cid)[1])
        tg.edit_caption(c["msg_id"], caption(c, f"✅ Approve হয়েছে · লাইনের সামনে আনা হয়েছে · পোস্ট হবে আনুমানিক {when}"
                                             .translate(BN_DIGITS)), tg.queued_buttons(cid))
        c["front_told"] = True


def held(cid):
    """A clip the teacher wants out only at a set time (config hold_until, Bangladesh time 'YYYY-MM-DD HH:MM')."""
    import datetime as dt
    until = CFG.get("hold_until", {}).get(cid)
    if not until:
        return False
    t = dt.datetime.strptime(until, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone(dt.timedelta(hours=6)))
    return dt.datetime.now(dt.timezone.utc) < t


def queue(state):
    return sorted([(cid, c) for cid, c in state["clips"].items() if c["status"] == APPROVED and not held(cid)],
                  key=lambda x: x[1].get("approved_at", 0))


def front_line(c):
    """Students' phone videos the teacher wants out in 2-3 days instead of at the end of the line (2026-12-23):
    config student_front_until = the last making date this counts for; one made again (talk_redo) keeps its place."""
    return bool(c["seg"].get("student_video")) and (c.get("created", "9") <= CFG.get("student_front_until", "")
                                                    or c.get("source_name") in CFG.get("talk_redo", []))


def slot_role(slot):
    """What the teacher wants at this posting time (config slot_kinds, in the order of the day's times): "class",
    "praise" or "own". None when the plan does not fit the number of times."""
    kinds = CFG.get("slot_kinds") or []
    day = _slots(slot)
    return kinds[day.index(slot)] if len(kinds) == len(day) and slot in day else None


def _line_memory(state):
    """What choosing the next video depends on besides the line itself."""
    posted = [c for c in state["clips"].values() if c["status"] == POSTED]
    return {"front": max((c.get("posted_at", 0) for c in posted if front_line(c)), default=0),
            "own": max((c.get("posted_at", 0) for c in posted if own_video(c)), default=0),
            "turns": dict(state.get("fresh_turns", {}))}


def line_points(c):
    """How much a waiting class clip deserves the next posting time (not scored yet: an ordinary clip)."""
    return (c.get("line_score") or 6) + (c["seg"].get("kind") == "short")


def _choose(q, slot, now, mem, rank):
    """The video for one posting time, out of the line q. mem is updated (see _line_memory)."""
    pri = [x for x in q if x[1].get("priority")]
    if pri:  # a video the teacher asked to post first (e.g. a time-sensitive announcement)
        return pri[0]
    # every second posting time takes one of these student videos, the others stay as they were
    front = [x for x in q if front_line(x[1])]
    if front:
        if now - mem["front"] > 7 * 3600:
            mem["front"] = now
            return front[0]
        q = [x for x in q if x not in front] or q
    # students' phone videos wait in the normal line like class clips (except front_line above)
    role = slot_role(slot)
    own = [x for x in q if own_video(x[1])]
    cls = [x for x in q if not own_video(x[1])]
    if own:
        # the teacher's rule (2026-12-07): his own fresh videos must not wait in the line, at most one a day.
        # Since 2026-12-24 they have their own time; another time takes one only when more than a day passed
        # without any (26 h, not 24: so they come back to their own time instead of staying at the other one)
        gap_h = (now - mem["own"]) / 3600
        if not cls or gap_h > (20 if role in ("own", None) else 26):
            mem["own"] = now
            q = own
        else:
            q = cls
    if q is not own and role:  # praise at its own time, class clips at the others; the other kind only fills a gap
        q = [x for x in q if bool(x[1]["seg"].get("is_testimonial")) == (role == "praise")] or q
    if CFG.get("best_first") and q is not own:
        # the teacher, 2026-12-24: the best class clips first, not a long line in order of time. The daily score
        # (insights.judge_line) decides; a short one gets one point more, because short ones get more views. The
        # weak ones stay in the line but only come when nothing better waits. best_first false = the rules below
        return min(q, key=lambda x: (-line_points(x[1]), x[1].get("approved_at", 0)))
    want = "short" if slot.hour < 20 else "long"
    pref = [x for x in q if x[1]["seg"]["kind"] == want] or q
    # the daily analytics lesson ranks the waiting clips: the one most likely to do well goes first,
    # but nothing waits for ever: a clip approved more than 5 days ago goes before ranked ones
    old = [x for x in pref if now - x[1].get("approved_at", now) > 5 * 86400]
    fresh = sorted([x for x in pref if x not in old], key=lambda x: rank.get(x[0], len(rank)))
    # 2026-12-19: with a long line (111 clips = 4 weeks) pure oldest-first meant a new class waited a month.
    # Now every other time takes the best NEW clip (approved in the last 5 days, ranked by the analytics); the
    # other times take the oldest, so nothing waits for ever. Each kind of time has its own turn
    if fresh and old:
        turn = mem["turns"][str(role)] = not mem["turns"].get(str(role), False)
        return fresh[0] if turn else old[0]
    return (old or fresh)[0]


def pick_for_slot(state, slot):
    from insights import queue_rank
    q = queue(state)
    if not q:
        return []
    mem = _line_memory(state)
    x = _choose(q, slot, time.time(), mem, queue_rank(state))
    state["fresh_turns"] = mem["turns"]
    return [x]


def post_plan(state):
    """[(posting time, clip id, clip)] for the whole line, as it stands now: used only to tell the teacher when."""
    from insights import queue_rank
    q, mem, rank, out = queue(state), _line_memory(state), queue_rank(state), []
    for t in next_slots(state, len(q)):
        x = _choose(q, t, max(t.timestamp(), time.time()), mem, rank)
        q = [y for y in q if y[0] != x[0]]
        out.append((t, *x))
    return out


def planned(state, cid):
    """(place in the posting order, time) of an approved clip."""
    plan = post_plan(state)
    hit = [(n, t) for n, (t, i, _) in enumerate(plan, 1) if i == cid]  # none: it is on hold (config hold_until)
    return hit[0] if hit else (len(plan) + 1, next_slots(state, len(plan) + 1)[-1])


# ---------- publishing ----------
def apply_fixes(state):
    """One-off corrections from config: clips already posted whose state was lost, and clips the teacher approved
    whose Approve press was lost (they are posted at once)."""
    done = state.setdefault("fixes_done", [])
    for cid, links in CFG.get("mark_posted", {}).items():
        c = state["clips"].get(cid)
        if c and f"posted:{cid}" not in done:
            c.setdefault("links", {}).update(links)
            c["status"] = POSTED
            c["posted_at"] = time.time()
            done.append(f"posted:{cid}")
            log(f"{cid} marked as posted (fix)")
    for cid in CFG.get("retry_extras", []):  # posted videos whose Instagram/TikTok upload should be tried again
        c = state["clips"].get(cid)
        if c and f"extras:{cid}" not in done and c["status"] == POSTED:
            c["extra_retry_at"] = time.time()
            done.append(f"extras:{cid}")
    for cid in CFG.get("force_approve", []):
        c = state["clips"].get(cid)
        if c and f"approve:{cid}" not in done and c["status"] in (PENDING, APPROVED, ERROR):
            c["status"] = APPROVED
            c["seg"]["post_now"] = True
            c.setdefault("approved_at", time.time())
            done.append(f"approve:{cid}")
            log(f"{cid} approved (fix)")


def _tg_safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:  # a Telegram hiccup must never lose what was just posted
        log(f"Telegram failed: {e}")


def extras_due(state):
    """Posted videos whose Instagram/TikTok upload failed and should be tried again now."""
    return [(cid, c) for cid, c in state["clips"].items()
            if c["status"] == POSTED and c.get("extra_retry_at") and time.time() >= c["extra_retry_at"]]


_PUBLISHING = [False]


def publish_approved(drive, state, retry=None):
    """Never two at once: the minute hook during a long ffmpeg step could otherwise post the same clip again."""
    if _PUBLISHING[0]:
        return
    _PUBLISHING[0] = True
    try:
        _publish_approved(drive, state, retry)
    finally:
        _PUBLISHING[0] = False


def _publish_approved(drive, state, retry=None):
    import publish as pub
    pub.FB_STATE = state
    apply_fixes(state)
    todo = [(cid, c) for cid, c in queue(state) if c.get("now") or c["seg"].get("post_now")][:1]
    if retry:
        todo = retry[:1]
    elif not todo:  # urgent "post now" / ready videos marked post_now go at once, no slot
        slot = due_slot(state)
        if not slot:
            return
        todo = pick_for_slot(state, slot)
        if not todo:
            return
        state["last_slot"] = slot.strftime("%Y-%m-%d %H:%M")
    for cid, c in todo:
        s = c["seg"]
        if "proofread" not in s:  # clips made before proofreading existed: check the post texts now
            try:
                from analyze import proofread
                proofread(s)
            except Exception as e:
                log(f"proofread failed: {e}")
        clean_letters(s)
        fix_brand_seg(s)
        own = s.get("own_tags_only", bool(c.get("imported")))  # finished outside videos: only their own tags
        base_t, base_h = ([], []) if own else (CFG["base_tags"], CFG["base_hashtags"])
        footer = s.get("footer_bn") or (CFG.get("ready_footer") if c.get("imported") else "") or CFG["description_footer"]
        tags = list(dict.fromkeys(s["tags"] + base_t))
        while tags and len(",".join(tags)) > 480:
            tags.pop()
        hashtags = " ".join(dict.fromkeys([h if h.startswith("#") else "#" + h for h in s["hashtags"]]
                                          + base_h))
        desc = f"{s['description_bn']}\n\n{footer}\n\n{hashtags}"
        try:
            local = drive.download(c["file_id"], WORK / f"pub_{cid}.mp4")
        except Exception as e:
            if not retry:
                raise
            log(f"{cid} retry: video no longer in Drive ({e})")
            c.pop("extra_retry_at", None)
            continue
        thumb = None
        if s.get("thumb_file_id"):
            try:
                thumb = drive.download(s["thumb_file_id"], WORK / f"thumb_{cid}.jpg")
            except Exception as e:
                log(f"thumbnail download failed: {e}")
        if s["kind"] == "long" and not thumb and not s.get("no_thumb"):
            try:
                thumb = make_thumb(local, s)
            except Exception as e:
                log(f"thumbnail failed: {e}")
        pub.THUMB["path"] = thumb
        links = c.setdefault("links", {})
        errors = []
        tags_rev = list(reversed(hashtags.split()))
        desc_alt = f"{s.get('caption_alt_bn') or s['description_bn']}\n\n{footer}\n\n{' '.join(tags_rev)}"
        title_alt = s.get("title_alt_bn") or s["seo_title"]
        # "post now" means everywhere now, the second page too
        delay = 0 if c.get("now") else int(CFG.get("facebook_second_page_delay_min", 90)) * 60
        targets = [("YouTube", CFG["upload_to_youtube"], pub.youtube, s["seo_title"], desc)]
        for n, pid in enumerate(pub.page_ids()):
            # the second page gets different wording and goes out later, so the two pages do not look copied
            later = int(time.time()) + delay * n if n and delay else 0
            targets.append((f"Facebook{'' if n == 0 else ' ' + str(n + 1)}", CFG["upload_to_facebook"],
                            functools.partial(pub.facebook, page=pid, publish_at=later),
                            title_alt if n else s["seo_title"], desc_alt if n else desc))
        # the teacher (2026-12-08): the SAME videos that go to YouTube/Facebook also go to Instagram and TikTok,
        # at the same posting time (landscape ones too, within each app's length limit)
        secs = pub._seconds(local)
        if secs <= 900 and CFG.get("upload_to_instagram", True):
            # Instagram Reels: through each page that has an Instagram professional account linked
            try:
                for n, (pid, ig) in enumerate(pub.instagram_accounts(state).items()):
                    targets.append((f"Instagram{'' if n == 0 else ' ' + str(n + 1)}", True,
                                    functools.partial(pub.instagram, page=pid, ig=ig),
                                    s["seo_title"], desc))
            except Exception as e:
                log(f"Instagram accounts: {e}")
        if secs <= 600 and CFG.get("upload_to_tiktok", True) and (pub.buffer_on() or pub.TIKTOK.get("refresh_token")):
            targets.append(("TikTok", True, pub.tiktok_buffer if pub.buffer_on() else pub.tiktok, s["seo_title"], " ".join(hashtags.split()[:5])))
        for name, enabled, fn, title, text in targets:
            if not enabled or links.get(name):
                continue
            try:
                links[name] = fn(local, s["kind"], title, text, tags)
                if name.startswith("Instagram") and pub.LAST_IG.get("id"):
                    c.setdefault("ig_media", {})[name] = [pub.LAST_IG["id"], fn.keywords.get("page")]
                if fn is pub.tiktok_buffer:
                    state.setdefault("buffer_checks", {})[pub.BUFFER_LAST["id"]] = {"cid": cid, "at": time.time()}
                if name == "YouTube" and s["kind"] == "long" and thumb:
                    import growth
                    growth.start_ab(drive, c, local, thumb)
                log(f"{cid} {name} OK {links[name]}")
                if name == "YouTube" and pub.LAST_YT.get("thumb_error"):
                    alert("yt_thumb", "YouTube-এ ভিডিও উঠেছে, কিন্তু থাম্বনেইল বসানো যায়নি। সাধারণত YouTube চ্যানেল "
                                      "ফোন নম্বর দিয়ে যাচাই করা না থাকলে এমন হয়। youtube.com/verify খুলে একবার ফোন নম্বর দিয়ে "
                                      "যাচাই করে নিন, তারপর থেকে নিজে নিজে বসবে।", 72)
                if name == "YouTube" and pub.LAST_YT.get("privacy") not in ("", CFG.get("youtube_privacy", "public")):
                    alert("yt_private", "YouTube ভিডিওটা আপলোড হয়েছে, কিন্তু Google এটাকে <b>Private</b> করে রেখেছে। "
                                        "নতুন Google অ্যাপের ভিডিও Google যাচাই না করা পর্যন্ত Private থাকে। "
                                        "Claude-কে বলুন, যাচাইয়ের আবেদন করে দেবে। Facebook-এ ঠিকমতো পোস্ট হচ্ছে।", 72)
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                errors.append(f"{name}: {e} {body[:200]}")
                why = explain_error(name, f"{e} {body}")
                if why:
                    alert(f"pub_{name}", why, 12)
        local.unlink(missing_ok=True)
        if thumb:
            thumb.unlink(missing_ok=True)
        later_note = f" (⏰ {delay // 60} মিনিট পরে নিজে প্রকাশ হবে)".translate(BN_DIGITS)
        done = "\n".join(f"{k}: {v}{later_note if delay and k.startswith('Facebook ') else ''}" for k, v in links.items())
        soft = [x for x in errors if x.startswith(("Instagram", "TikTok"))]
        if soft and len(soft) == len(errors):  # extra platforms failed: the video is still posted, tell once
            log("extra platforms failed: " + " | ".join(soft))
            tries = c.get("extra_tries", 0) + 1
            c["extra_tries"] = tries
            if tries < 3:  # 2026-12-19: try again in a later run (most of these failures are passing hiccups)
                c["extra_retry_at"] = time.time() + 2 * 3600 * tries
            else:
                c.pop("extra_retry_at", None)
                alert("pub_extra", "ভিডিওটা YouTube ও Facebook-এ উঠেছে, কিন্তু " + ", ".join(sorted({x.split(":")[0] for x in soft}))
                      + "-এ ৩ বার চেষ্টা করেও যায়নি। আপনাকে কিছু করতে হবে না; সময় পেলে Claude-কে জানান।", 48)
            errors = []
        elif c.get("extra_retry_at"):
            c.pop("extra_retry_at", None)
        if errors:
            c["status"] = ERROR
            save(drive, state)
            _tg_safe(tg.edit_caption, c["msg_id"], caption(c, "⚠️ আপলোডে সমস্যা হয়েছে। আবার চেষ্টা করতে Approve চাপুন।"),
                     tg.buttons(cid))
            _tg_safe(tg.send_message, "⚠️ " + html.escape("\n".join(errors))[:1500] + ("\n\n" + done if done else ""),
                     reply_to=c["msg_id"])
        elif retry:  # Instagram/TikTok try again: the video was already posted and announced
            save(drive, state)
            log(f"{cid} extra platforms tried again: {', '.join(links)}")
        else:
            c["status"] = POSTED
            c["posted_at"] = time.time()
            c.pop("now", None)
            save(drive, state)  # first: so a later hiccup can never make the same video go out twice
            try:
                drive.move(c["file_id"], "drive_posted")
            except Exception as e:
                log(f"move to posted failed: {e}")
            _tg_safe(tg.edit_caption, c["msg_id"], caption(c, "✅ আপলোড হয়েছে"))
            _tg_safe(tg.send_message, "✅ আপলোড হয়েছে\n" + html.escape(done), reply_to=c["msg_id"])
        save(drive, state)


# ---------- reminders and weekly report ----------
def queue_reminder(drive, state):
    """Once a day: if fewer than 2 days of posts are waiting in the line, remind the teacher."""
    import datetime as dt
    now = dt.datetime.now(BD)
    today = now.strftime("%Y-%m-%d")
    per_day = len(CFG.get("post_times_bd", [])) or 1
    n = len(queue(state))
    if n >= 2 * per_day or state.get("queue_warn_day") == today or now.hour < 10:
        return
    waiting = sum(1 for c in state["clips"].values() if c["status"] == PENDING)
    days = f"প্রায় {n // per_day} দিনের" if n >= per_day else "আজকের জন্যও যথেষ্ট না"
    msg = f"📋 পোস্টের লাইনে আর মাত্র <b>{n}টি</b> ভিডিও আছে ({days})। প্রতিদিন {per_day}টা করে যায়।\n\n"
    if waiting:
        msg += f"👉 {waiting}টি ভিডিও আপনার অনুমোদনের অপেক্ষায় আছে। উপরে দেখে Approve চাপুন।"
    else:
        msg += "👉 নতুন ক্লাসের ভিডিও OBS-এর \"my editing videos\" ফোল্ডারে রাখুন, বাকি সব আমি করবো।"
    tg.send_message(msg.translate(BN_DIGITS))
    state["queue_warn_day"] = today
    save(drive, state)



def own_video(c):
    """The teacher's own iPhone video (not a student's phone video, which is edited the same way)."""
    return bool(c["seg"].get("talking")) and not c["seg"].get("student_video")

def own_video_reminder(drive, state):
    """Own videos (the teacher's iPhone videos) running out: one short reminder a week to shoot one."""
    import datetime as dt
    import talking
    now = dt.datetime.now(BD)
    week = now.strftime("%G-W%V")
    if now.hour < 11 or state.get("own_remind_week") == week:
        return
    if not any(own_video(c) for c in state["clips"].values()):
        return  # the teacher has not started sending own videos yet
    stock = sum(1 for c in state["clips"].values() if own_video(c) and c["status"] in (APPROVED, PENDING))
    if stock >= 2 or any(not f.get("student") for f, _ in talking.inbox(drive)):
        return
    tg.send_message("🎥 আপনার নিজের ভিডিও আর মাত্র " + str(stock).translate(BN_DIGITS) + "টা বাকি। সময় পেলে iPhone-এ "
                    "২-৩ মিনিটের একটা ভিডিও করে \"Daily Videos\" ফোল্ডারে রাখুন। একটা ভিডিও থেকেই কয়েকটা পোস্ট বানাবো।")
    state["own_remind_week"] = week
    save(drive, state)


def weekly_report(drive, state):
    """Every Friday after 9 PM BD: what was posted this week and which videos got the most views."""
    import datetime as dt
    import publish as pub
    now = dt.datetime.now(BD)
    week = now.strftime("%G-W%V")
    if now.weekday() != 4 or now.hour < 21 or state.get("report_week") == week:
        return
    pub.FB_STATE = state
    posted = [c for c in state["clips"].values() if c["status"] == POSTED]
    week_ago = time.time() - 7 * 86400
    this_week = [c for c in posted if c.get("posted_at", 0) >= week_ago]
    shorts = sum(1 for c in this_week if c["seg"]["kind"] == "short")
    yt_ids = {}
    for c in posted:
        link = c.get("links", {}).get("YouTube", "")
        if link:
            yt_ids[link.rstrip("/").split("/")[-1]] = c
    try:
        views = pub.youtube_views(yt_ids)
    except Exception as e:
        views = {}
        log(f"report: YouTube views failed: {e}")
    lines = [f"📊 <b>এই সপ্তাহের রিপোর্ট</b>",
             f"✅ পোস্ট হয়েছে: {len(this_week)}টি ভিডিও ({shorts}টি শর্ট, {len(this_week) - shorts}টি বড়)",
             f"📋 লাইনে আছে: {len(queue(state))}টি · অনুমোদনের অপেক্ষায়: "
             f"{sum(1 for c in state['clips'].values() if c['status'] == PENDING)}টি"]
    top = sorted(((v, yt_ids[k]) for k, v in views.items()), key=lambda x: -x[0])[:3]
    if top:
        lines.append("\n🏆 <b>YouTube-এ সবচেয়ে বেশি দেখা:</b>")
        for i, (v, c) in enumerate(top, 1):
            lines.append(f"{i}. {html.escape(c['seg']['seo_title'][:70])} — {v} বার")
    fb_total, fb_known = 0, 0
    for c in this_week:
        for name, link in c.get("links", {}).items():
            if name.startswith("Facebook"):
                vid = link.rstrip("/").split("/")[-1]
                pages = pub.page_ids()
                idx = 0 if name == "Facebook" else int(name.split()[-1]) - 1
                if idx < len(pages):
                    v = pub.facebook_views(pages[idx], vid)
                    if v is not None:
                        fb_total, fb_known = fb_total + v, fb_known + 1
    if fb_known:
        lines.append(f"\n📘 এই সপ্তাহের Facebook ভিডিওগুলো মোট দেখা হয়েছে: {fb_total} বার")
    tg.send_message("\n".join(lines).translate(BN_DIGITS))
    state["report_week"] = week
    save(drive, state)


def daily_insights(drive, state):
    """Every day: read YouTube + Facebook numbers, learn what works, short Bangla report (replaces the
    Friday-only weekly report)."""
    import insights
    insights.daily(drive, state, lambda text: tg.send_message(text[:4000]), save)


# ---------- Drive cleanup ----------
def unsent(state):
    return [(cid, c) for cid, c in sorted(state["clips"].items())
            if c["status"] == ERROR and c.get("file_id") and not c.get("msg_id") and not c.get("links")]


def resend_unsent(drive, state, max_n=6):
    """Clips that were made but never reached Telegram (e.g. a too-long caption, a network error):
    send them for approval now, a few per run."""
    for cid, c in unsent(state)[:max_n]:
        local = None
        try:
            local = drive.download(c["file_id"], WORK / f"resend_{cid}.mp4")
            prev = telegram_copy(local, c["seg"]["kind"])
            dur, w, h = probe(prev)
            c["msg_id"] = tg.send_video(prev, caption(c, "🔁 আগে টেলিগ্রামে পাঠানো যায়নি, এখন পাঠানো হলো"),
                                        tg.buttons(cid), width=w, height=h, duration=int(dur))
            c["status"] = PENDING
            if prev != local:
                prev.unlink(missing_ok=True)
            log(f"resent {cid} for approval")
        except Exception as e:
            log(f"resend {cid} failed: {e}")
            c["resend_tries"] = c.get("resend_tries", 0) + 1
            if c["resend_tries"] >= 3:
                c["msg_id"] = -1  # give up on this one
        finally:
            if local:
                local.unlink(missing_ok=True)
        save(drive, state)


def edit_copy_backlog(state):
    """Classes older than keep_class_days that are only kept because waiting clips have no edit copy."""
    days = CFG.get("keep_class_days", 4)
    seen = state.get("drive_seen", {})
    out = {}
    for cid, c in state["clips"].items():
        sid = c.get("source_id")
        if (c["status"] in (PENDING, AWAIT_EDIT, EDIT_REQ, ERROR) and not c.get("raw_id")
                and not c.get("seg", {}).get("progress") and sid in seen
                and not state.get("sources", {}).get(sid, {}).get("deleted")
                and time.time() - seen[sid] > days * 86400):
            out.setdefault(sid, []).append(cid)
    return out


def make_edit_copies(drive, state, max_classes=3):
    """For clips made before edit copies existed: make them, so the big class videos can be deleted."""
    from common import START
    for n, (sid, cids) in enumerate(edit_copy_backlog(state).items()):
        if n >= max_classes or time.time() - START > 110 * 60:
            break  # leave time for the rest of the run; the next run continues
        src = None
        try:
            src = drive.download(sid, WORK / "copy_source.mp4")
            for cid in cids:
                make_edit_copy(drive, state["clips"][cid], src)
            log(f"Edit copies made for {len(cids)} clips of {state['clips'][cids[0]].get('source_name')}")
        except Exception as e:
            log(f"edit copies for {sid} failed: {e}")
        finally:
            if src:
                src.unlink(missing_ok=True)
        save(drive, state)
        read_telegram(drive, state)
    if not edit_copy_backlog(state):
        state["cleanup_at"] = 0  # delete the freed class videos in the next check


def cleanup_drive(drive, state):
    """Every 6 hours: delete what is no longer needed so the free 15 GB never fills up.
    Class videos: CFG keep_class_days after their clips were made (the originals stay on the laptop),
    but never while a clip from that class still waits for approval or a re-edit.
    Posted clips: keep_posted_days after posting (they live on YouTube/Facebook). Rejected clips: keep_rejected_days."""
    if time.time() - state.get("cleanup_at", 0) < 6 * 3600:
        return
    keep = {"drive_processed": CFG.get("keep_class_days", 14), "drive_posted": CFG.get("keep_posted_days", 3),
            "drive_rejected": CFG.get("keep_rejected_days", 3)}
    try:
        used0, limit0 = drive.storage()
    except Exception:
        used0, limit0 = 0, 0
    tight = bool(limit0 and used0 > 0.8 * limit0)
    # a class video is still needed only by waiting clips that have no small edit copy yet
    busy_sources = {c.get("source_id") for c in state["clips"].values()
                    if c["status"] in (PENDING, AWAIT_EDIT, EDIT_REQ, ERROR) and not c.get("raw_id")
                    and not c.get("seg", {}).get("progress")}
    if not tight:  # old classes not yet searched for praise moments wait for that search (unless Drive is tight)
        scanned = set(state.get("testi_scanned", []))
        busy_sources |= {sid for sid, v in state.get("sources", {}).items()
                         if CFG.get("testimonial_backfill", True) and sid not in scanned and not v.get("testi_checked")}
    busy_sources |= {r.get("source_id") for r in state.get("requests", {}).values()
                     if r.get("status") in ("await", "ready", "working")}
    seen = state.setdefault("drive_seen", {})
    kept_finals = {c.get("final_kept_id") for c in state["clips"].values() if c.get("final_kept_id")}
    if tight:
        kept_finals = set()
    now, freed, count, live = time.time(), 0, 0, set()
    for key, days in keep.items():
        for f in drive.list(key, video_only=True):
            live.add(f["id"])
            first = seen.setdefault(f["id"], now)
            if f["id"] in kept_finals and now - first < CFG.get("talk_keep_days", 60) * 86400:
                continue  # a top video: kept for a re-post with a new hook
            if now - first < days * 86400 or f["id"] in busy_sources:
                continue
            try:
                drive.delete(f["id"])
                freed += int(f.get("size", 0))
                count += 1
                if f["id"] in state.get("sources", {}):
                    state["sources"][f["id"]]["deleted"] = True
                log(f"Cleanup: deleted {f['name']} from {CFG[key]}")
            except Exception as e:
                log(f"Cleanup: could not delete {f['name']}: {e}")
    for fid in [k for k in seen if k not in live]:
        seen.pop(fid)
    # 2026-12-19 Drive was 76% full: when it passes 70%, edit copies of clips approved more than 7 days ago go
    # too (a re-edit after approval is rare; such a clip can still be posted as it is)
    roomy = not (limit0 and used0 > 0.7 * limit0)
    for c in state["clips"].values():  # edit copies of posted or cancelled clips are no longer needed
        stale = (not roomy and c["status"] == APPROVED
                 and time.time() - c.get("approved_at", time.time()) > 7 * 86400)
        if c.get("raw_id") and c.get("raw_id") != "keep" and (c["status"] in (POSTED, CANCELLED) or stale):
            try:
                drive.delete(c["raw_id"])
                count += 1
            except Exception as e:
                if "404" not in str(e) and "notFound" not in str(e):
                    log(f"Cleanup: could not delete an edit copy: {e}")
                    continue
            c.pop("raw_id", None)
    try:
        import talking
        talking.cleanup(drive, state)
    except Exception as e:
        log(f"talking cleanup failed: {e}")
    state["cleanup_at"] = now
    if count:
        log(f"Cleanup: {count} files, {freed // (1024 * 1024)} MB freed")
    try:
        used, limit = drive.storage()
        try:
            import progress
            progress.cleanup_moments(drive, state, used, limit)
        except Exception as e:
            log(f"moment cleanup failed: {e}")
        if limit and used > 0.85 * limit:
            alert("storage", f"Google Drive প্রায় ভরে গেছে ({used * 100 // limit}% ব্যবহার হয়েছে)। "
                             "পুরনো ভিডিও নিজে থেকেই মুছে যাচ্ছে। তবুও এই মেসেজ বারবার এলে Claude-কে জানান।", 24)
    except Exception as e:
        log(f"storage check failed: {e}")
    save(drive, state)


# ---------- reading Telegram ----------
KEY_RE = __import__("re").compile(r"^(AIza[\w-]{30,}|AQ\.[\w.-]{30,})$")


def read_telegram(drive, state):
    updates = tg.get_updates(state.get("tg_offset", 0))
    for u in updates:
        if u.get("kick"):  # the laptop just uploaded a video ("start now"), not a Telegram update
            continue
        state["tg_offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        shown = "(key)" if KEY_RE.match((m.get("text") or "").strip()) else (m.get("text") or "")[:12]
        log(f"Update {u['update_id']}: {[k for k in u if k != 'update_id']} chat={m.get('chat', {}).get('type')} "
            f"text={shown!r}")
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
        if msg and str(msg.get("chat", {}).get("id")) == allowed and KEY_RE.match((msg.get("text") or "").strip()):
            try:
                tg.delete_message(msg["message_id"])  # a key must not stay in the chat
            except Exception as e:
                log(f"could not delete the key message: {e}")
            tg.send_message("🔑 চাবি টেলিগ্রামে পাঠাবেন না, মেসেজটা মুছে দিয়েছি। চাবি বসাতে Claude-কে বলুন।")
            continue
        if cb:
            if str(cb["message"]["chat"]["id"]) != allowed:
                continue
            action, _, cid = cb.get("data", "").partition(":")
            if action == "mo":
                src = state.setdefault("sources", {}).get(cid) or {}
                if src.get("deleted"):
                    tg.answer(cb["id"], "এই ক্লাসের ভিডিও জায়গা বাঁচাতে মুছে ফেলা হয়েছে")
                    tg.send_message(f"ℹ️ <b>{html.escape(src.get('name', 'এই ক্লাস'))}</b>-এর ভিডিও "
                                    f"{CFG.get('keep_class_days', 14)} দিন পর Drive থেকে মুছে ফেলা হয়েছে, তাই এখান "
                                    "থেকে আর নতুন অংশ বানানো যাবে না।".translate(BN_DIGITS))
                    continue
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
            if action == "nw":
                c["status"] = APPROVED
                c["approved_at"] = time.time()
                c["now"] = True
                tg.answer(cb["id"], "এখনই পোস্ট হচ্ছে")
                tg.edit_caption(c["msg_id"], caption(c, "🚀 এখনই পোস্ট হচ্ছে (কয়েক মিনিট লাগবে)"))
                import growth
                growth.queue_quote(state, cid, c)
            elif action == "ap":
                import growth
                growth.queue_quote(state, cid, c)
                c["status"] = APPROVED
                c["approved_at"] = time.time()
                if c["seg"].get("post_now"):  # the teacher wants this one out right away, not in the line
                    tg.answer(cb["id"], "এখনই পোস্ট হচ্ছে")
                    tg.edit_caption(c["msg_id"], caption(c, "✅ Approve হয়েছে · কয়েক মিনিটের মধ্যে পোস্ট হচ্ছে"))
                    continue
                pos, when = planned(state, cid)
                when = bn_time(when)
                tg.answer(cb["id"], f"লাইনে রাখা হলো, পোস্ট হবে {when}")
                tg.edit_caption(c["msg_id"], caption(c, f"✅ Approve হয়েছে · লাইনে {pos} নম্বর · "
                                                        f"পোস্ট হবে আনুমানিক {when}".translate(BN_DIGITS)),
                                tg.queued_buttons(cid))
                c["front_told"] = True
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
                    lines = [f"{i}. {bn_time(t)} · {html.escape(c['seg']['seo_title'][:60])}"
                             for i, (t, _, c) in enumerate(post_plan(state), 1)]
                    tg.send_message("📊 " + (", ".join(f"{k}: {v}" for k, v in counts.items()) or "কিছু নেই")
                                    + ("\n\n🗓 পোস্টের লাইন:\n" + "\n".join(lines) if lines else ""))
                continue
            reply_to = (msg.get("reply_to_message") or {}).get("message_id")
            if reply_to and NOW_RE.match(text):  # older approved videos have no button: a reply works the same
                hit = [(i, x) for i, x in state["clips"].items() if x.get("msg_id") == reply_to]
                if hit and hit[0][1]["status"] == APPROVED:
                    hit[0][1]["now"] = True
                    tg.send_message("🚀 এখনই পোস্ট হচ্ছে (কয়েক মিনিট লাগবে)", reply_to=msg["message_id"])
                    continue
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


GEMINI_KEYS = []  # every Gemini key we know, best first (Drive key, Drive backups, GitHub secret)


def use_drive_gemini_key(drive):
    """A newer Gemini key can be dropped in Drive "HELAL Auto Clips/gemini_key.json" ({"GEMINI_API_KEY": ...,
    optional "BACKUP_KEYS": [...]}, written from the teacher's laptop), so a key can be replaced without touching
    the GitHub secrets. All known keys are remembered so a broken key can be swapped for a working one."""
    keys = []
    try:
        _, k = drive.read_state("gemini_key.json")
        k = k or {}
        if k.get("GEMINI_API_KEY"):
            keys.append(k["GEMINI_API_KEY"].strip())
            log("Using the Gemini key saved in Drive")
        keys += [x.strip() for x in k.get("BACKUP_KEYS", []) if isinstance(x, str) and x.strip()]
    except Exception as e:
        log(f"Drive Gemini key not readable: {e}")
    keys += [x.strip() for x in os.environ.get("GEMINI_BACKUP_KEY", "").split(",") if x.strip()]
    if os.environ.get("GEMINI_SECRET_KEY") or os.environ.get("GEMINI_API_KEY"):
        keys.append((os.environ.get("GEMINI_SECRET_KEY") or os.environ["GEMINI_API_KEY"]).strip())
    os.environ.setdefault("GEMINI_SECRET_KEY", os.environ.get("GEMINI_API_KEY", ""))
    GEMINI_KEYS[:] = list(dict.fromkeys(x for x in keys if x))
    os.environ["GEMINI_ALL_KEYS"] = ",".join(GEMINI_KEYS)
    if GEMINI_KEYS:
        os.environ["GEMINI_API_KEY"] = GEMINI_KEYS[0]


def _key_id(key):
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def drop_dead_gemini_keys(state):
    """A key whose prepaid credit ran out (402) is skipped for 14 days, so no time is lost on it every run."""
    dead = state.get("dead_gemini", {})
    alive = [k for k in GEMINI_KEYS if time.time() - dead.get(_key_id(k), 0) > 14 * 86400]
    if alive and len(alive) < len(GEMINI_KEYS):
        log(f"Skipping {len(GEMINI_KEYS) - len(alive)} Gemini key(s) with no credit")
        GEMINI_KEYS[:] = alive
        os.environ["GEMINI_ALL_KEYS"] = ",".join(GEMINI_KEYS)
        os.environ["GEMINI_API_KEY"] = GEMINI_KEYS[0]


def _gemini_problem(err):
    """'quota' = free daily limit or busy (fixes itself), 'broken' = the key itself no longer works."""
    e = str(err)
    if any(x in e for x in ("RESOURCE_EXHAUSTED", "UNAVAILABLE", "503", "429", "DEADLINE", "timed out")):
        # 2026-12-07: the free daily limit message (429) also says "check your plan and billing details": that
        # is NOT a broken key. Only used-up prepaid credit (402) is.
        if "prepayment" in e.lower() or "credits are depleted" in e.lower():
            return "broken"
        return "quota"
    return "broken"


def gemini_health(drive, state, every_h=6, force=False):
    """Every few hours (and before clip work): is Gemini working? Tries each known key with each model.
    Uses the first working key. If none works because of the key itself (billing, blocked, wrong key),
    the teacher gets a Telegram message right away, so clip making never stops silently."""
    if not force and time.time() - state.get("gemini_check_at", 0) < every_h * 3600:
        return True
    from google import genai
    from google.genai import types
    import analyze
    models = [x for x in dict.fromkeys([CFG["gemini_model"]] + CFG.get("gemini_fallback_models", []))
              if x not in analyze.DEAD]
    results = []
    for i, key in enumerate(GEMINI_KEYS):
        client = genai.Client(api_key=key, http_options=types.HttpOptions(api_version="v1beta", timeout=60000))
        kind = "broken"
        for m in models:
            try:
                client.models.generate_content(model=m, contents="Reply with the single word OK.")
                kind = "ok"
                break
            except Exception as e:
                k = _gemini_problem(e)
                log(f"Gemini check: key {i + 1}, {m}: {str(e)[:120]}")
                if "NOT_FOUND" in str(e)[:80]:
                    continue
                if k == "quota":
                    kind = "quota"
                elif kind != "quota":
                    kind = "broken"
                    if "credits are depleted" in str(e).lower() or "prepayment" in str(e).lower():
                        state.setdefault("dead_gemini", {})[_key_id(key)] = time.time()
                    break  # the key itself is the problem: other models will not help
        results.append(kind)
        if kind == "ok":
            break
    state["gemini_check_at"] = time.time()
    good = [i for i, k in enumerate(results) if k == "ok"] or [i for i, k in enumerate(results) if k == "quota"]
    if good:
        i = good[0]
        os.environ["GEMINI_API_KEY"] = GEMINI_KEYS[i]
        if i > 0 and results[0] == "broken":
            alert("gemini_backup", "Gemini-র মূল চাবিটা (API key) আর কাজ করছে না, তাই অতিরিক্ত চাবি দিয়ে কাজ চলছে। "
                                   "কাজ থামেনি। সময় পেলে Claude-কে বলুন, নতুন একটা ফ্রি চাবি বানিয়ে দেবে।", 24)
        log(f"Gemini check: OK (key {i + 1}{', free limit for now' if results[i] == 'quota' else ''})")
        STATE.get("alerts", {}).pop("gemini_broken", None)
        return True
    alert("gemini_broken", "Gemini কাজ করছে না, তাই নতুন ক্লাস থেকে ভিডিও বানানো এখন থেমে আছে। "
                           "(চাবি বা Google-এর বিলিং-এ সমস্যা)। আগে থেকে Approve করা ভিডিওগুলো নিয়মমতো পোস্ট হতে থাকবে। "
                           "Claude-কে বলুন, নতুন একটা ফ্রি চাবি বানিয়ে দেবে।", 6)
    log("Gemini check: no working key")
    return False


def posting_watchdog(state):
    """If a posting time passed long ago and nothing was posted although videos are waiting, say so."""
    import datetime as dt
    slot = due_slot(state)
    if slot and queue(state) and dt.datetime.now(BD) - slot > dt.timedelta(minutes=90):
        alert("late_post", f"{bn_time(slot)}-এর ভিডিও এখনো পোস্ট হয়নি (GitHub দেরি করছে)। "
                           "সুযোগ পেলেই নিজে থেকে পোস্ট হবে। বারবার এই মেসেজ এলে Claude-কে জানান।", 12)


def laptop_kick_key(drive, state):
    """The laptop uploader may start a run right after it uploads a video (instead of waiting for the timer):
    it posts a tiny "kick" to the relay, signed with the relay key, which it reads from this Drive file."""
    url = tg.relay_url()
    if not url or state.get("kick_key_written") == url:
        return
    tmp = WORK / "kick.json"
    import json
    fid, _ = drive.read_state("laptop_kick.json")
    drive.write_state(fid, {"url": url + "/tg", "key": tg.relay_key()}, tmp, name="laptop_kick.json")
    state["kick_key_written"] = url
    save(drive, state)


def check_buffer(state):
    """Did the TikTok videos sent through Buffer really go out? If not, tell the teacher (never sent twice)."""
    import publish as pub
    checks = state.get("buffer_checks") or {}
    if not checks or not pub.buffer_on():
        return
    for post_id, item in list(checks.items()):
        age = time.time() - item["at"]
        if age < 5 * 60:
            continue
        try:
            status, link = pub.buffer_post_status(post_id)
        except Exception as e:
            log(f"Buffer check failed: {e}")
            status, link = "", ""
        if status == "sent":
            log(f"{item['cid']} TikTok is public {link}")
            c = state["clips"].get(item["cid"])
            if c and link:
                c.setdefault("links", {})["TikTok"] = link
            checks.pop(post_id)
        elif status == "error" or age > 24 * 3600:
            log(f"{item['cid']} TikTok through Buffer not published (status {status or 'unknown'})")
            alert("buffer_post", "একটা ভিডিও TikTok-এ পোস্ট হয়নি, বাকি জায়গায় ঠিকমতো গেছে। Claude-কে বলুন, দেখে দেবে।", 24)
            checks.pop(post_id)


def load_tiktok_login(drive):
    """TikTok login (made once on the laptop) lives in Drive tiktok_login.json; a new refresh token is saved back."""
    import publish as pub
    try:
        fid, d = drive.read_state("tiktok_login.json")
        if d and d.get("refresh_token"):
            pub.TIKTOK.update(d)
            pub.TIKTOK["_fid"] = fid
    except Exception as e:
        log(f"TikTok login not readable: {e}")


def save_tiktok_login(drive):
    import publish as pub
    if pub.TIKTOK.pop("_changed", None):
        try:
            data = {k: v for k, v in pub.TIKTOK.items() if not k.startswith("_")}
            drive.write_state(pub.TIKTOK.get("_fid"), data, WORK / "tt.json", name="tiktok_login.json")
        except Exception as e:
            log(f"TikTok login save failed: {e}")


def talk_requeue(drive, state):
    """Own videos named in config "talk_redo" are edited once more from the original (e.g. 2026-12-13: a class video
    was blurred; with the new scene check it is shown whole and sharp). The earlier clips of that video that are not
    posted yet are cancelled. Urgent videos go back to the urgent folder (the result returns to the laptop)."""
    done = state.setdefault("talk_redone", [])
    names = [n for n in CFG.get("talk_redo", []) if n not in done]
    if not names:
        return
    for f in drive.list("drive_processed", video_only=True):
        if f["name"] not in names:
            continue
        old = [c for c in state["clips"].values() if c.get("source_name") == f["name"] and c.get("talking")]
        urgent = any(c.get("urgent") for c in old) or not old
        student = any(c["seg"].get("student_video") for c in old)
        for c in old:
            if c["status"] not in (POSTED, CANCELLED):
                c["status"] = CANCELLED
        state.get("sources", {}).pop(f["id"], None)
        state.get("talk_started", {}).pop(f["id"], None)
        drive.move(f["id"], "drive_student_inbox" if student else "drive_urgent" if urgent else "drive_talk_inbox")
        log(f"Own video back for a new edit: {f['name']} ({len(old)} earlier clips cancelled)")
    done.extend(names)
    save(drive, state)


def make_talking(drive, state):
    """The teacher's own videos (urgent ones first). Several in one run while there is time."""
    import talking
    from common import START
    talk_requeue(drive, state)
    for _ in range(4):
        if time.time() - START > 100 * 60:
            break
        try:
            if not talking.make_new(drive, state, save, alert):
                break
        except Exception as e:
            import traceback
            traceback.print_exc()
            alert("talk", f"আপনার ভিডিও এডিটে সমস্যা হয়েছে ({html.escape(str(e))[:150]})। Claude-কে জানান।", 6)
            break
        read_telegram(drive, state)
        publish_approved(drive, state)  # an urgent video's "post now" pressed meanwhile


def growth_work(state):
    """Is a growth job due? "render" if it needs the video tools, True for light jobs, False if nothing."""
    import datetime as dt
    now = dt.datetime.now(BD)
    hh, mm = map(int, CFG.get("quote_time_bd", "12:30").split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if CFG.get("repost_top_videos", True) and now.weekday() == 2 and now.hour >= 11 \
            and state.get("repost_week") != now.strftime("%G-W%V"):
        return "render"
    if (CFG.get("quote_cards", True) and slot <= now < slot + dt.timedelta(hours=6)
            and state.get("quote_day") != now.strftime("%Y-%m-%d")
            and any(not q.get("done") for q in state.get("quotes", []))):
        return True
    for c in state["clips"].values():
        ab = c.get("ab")
        if ab and ab.get("phase") != "done" and c["status"] == POSTED:
            age_h = (time.time() - c.get("posted_at", time.time())) / 3600
            step = int((age_h - 24) // 24)
            side = ["A", "B", "B", "A"][step] if 0 <= step < 4 else ("end" if step >= 4 else None)
            if side and (not ab.get("marks") or ab["marks"][-1][2] != side):
                return True
    return False


def run_growth(drive, state):
    import growth
    for job in (lambda: growth.mark_top(state), lambda: growth.post_quote(drive, state, save),
                lambda: growth.run_ab(drive, state, save),
                lambda: growth.repost(drive, state, save, tg.send_message)):
        try:
            job()
        except Exception as e:
            log(f"growth job failed: {e}")
    save_tiktok_login(drive)
    save(drive, state)


def save(drive, state):
    global _STATE_ID
    _STATE_ID = drive.write_state(_STATE_ID, state, WORK / "state.json")


def main():
    global _STATE_ID
    from drive import Drive
    drive = Drive()
    _STATE_ID, state = drive.read_state()
    use_drive_gemini_key(drive)
    drop_dead_gemini_keys(state)
    state.setdefault("clips", {})
    state.setdefault("tg_offset", 0)
    if not tg.CHAT_ID and state.get("chat_id"):
        tg.CHAT_ID = state["chat_id"]

    global STATE
    STATE = state
    if "--check" in sys.argv:
        for job in (queue_reminder, own_video_reminder, daily_insights, cleanup_drive, gemini_health,
                    lambda d, s: posting_watchdog(s)):
            try:
                if tg.CHAT_ID:
                    job(drive, state)
            except Exception as e:
                log(f"{job.__name__} failed: {e}")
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
        try:
            laptop_kick_key(drive, state)
        except Exception as e:
            log(f"laptop kick key: {e}")
        pending_updates = [u for u in tg.get_updates(state["tg_offset"]) if not u.get("kick")]
        log(f"Telegram updates waiting: {len(pending_updates)}")
        import talking
        waiting_talk = talking.inbox(drive, state) if tg.CHAT_ID else []
        wait_until = state.get("gemini_wait_until", 0)
        talk_waiting = any((urgent and time.time() >= wait_until - 100 * 60) or time.time() >= wait_until
                           for _, urgent in waiting_talk)
        growth_due = growth_work(state)
        apply_fixes(state)  # only to see if there is work; the real change is saved by the full run
        busy = bool(pending_updates or talk_waiting or growth_due
                    or (tg.CHAT_ID and time.time() >= state.get("gemini_wait_until", 0)
                        and drive.list("drive_inbox", video_only=True))
                    or any(c["status"] == EDIT_REQ for c in state["clips"].values())
                    or any(r["status"] == "ready" and not (r.get("auto") and time.time() < state.get("gemini_wait_until", 0))
                           for r in state.get("requests", {}).values())
                    or (CFG.get("testimonial_backfill", True) and time.time() >= state.get("gemini_wait_until", 0)
                        and any(k not in state.get("testi_scanned", []) and not v.get("deleted") and not v.get("testi_checked")
                                for k, v in state.get("sources", {}).items())
                        and not drive.list("drive_inbox", video_only=True))
                    or any(c.get("source_id") not in state.get("sources", {}) for c in state["clips"].values())
                    or any(n not in state.get("reprocessed", []) for n in CFG.get("reprocess", []))
                    or bool(edit_copy_backlog(state))
                    or bool(unsent(state))
                    or bool(ready_waiting(drive))
                    or any(c.get("now") or c["seg"].get("post_now") for _, c in queue(state))
                    or any(front_line(c) and not c.get("front_told") for _, c in queue(state))
                    or (due_slot(state) and queue(state))
                    or bool(extras_due(state)))
        talk_edit = any(c["status"] == EDIT_REQ and from_plan(c) for c in state["clips"].values())
        redo_talk = any(n not in state.get("talk_redone", []) for n in CFG.get("talk_redo", []))
        busy = busy or redo_talk
        talk = talk_waiting or talk_edit or growth_due == "render" or redo_talk
        print(f"work={'true' if busy else 'false'} talk={'true' if talk else 'false'}")
        with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
            f.write(f"work={'true' if busy else 'false'}\ntalk={'true' if talk else 'false'}\n")
        return

    import analyze
    import insights
    analyze.LEARNED = insights.editor_notes(state)
    analyze.SHORT = insights.short_limits(state)
    if analyze.LEARNED:
        log(f"Using {len(state['learnings']['editor_rules'])} lessons from our analytics")

    def tick(last=[0.0]):
        if time.time() - last[0] < 15:
            return
        last[0] = time.time()
        before = state.get("tg_offset")
        read_telegram(drive, state)
        if state.get("tg_offset") != before:
            save(drive, state)
    analyze.TICK = tick

    def post_if_due(last=[0.0], busy=[False]):
        """Called every minute during long renders and Gemini waits: a posting time that comes in the middle
        of a long job is kept (2026-12-19: the 12:00 video went out at 15:44 behind a long edit)."""
        if busy[0] or time.time() - last[0] < 110:
            return
        last[0] = time.time()
        busy[0] = True
        try:
            tick()
            if due_slot(state) and queue(state) or any(c.get("now") or c["seg"].get("post_now") for _, c in queue(state)):
                log("Posting time came during a long job: posting now")
                publish_approved(drive, state)
        finally:
            busy[0] = False

    def tick_and_post():
        tick()
        post_if_due()
    analyze.TICK = tick_and_post
    import common
    common.BUSY_HOOK = post_if_due

    load_tiktok_login(drive)
    read_telegram(drive, state)
    if not tg.CHAT_ID:
        log("Waiting for the teacher to press Start in the Telegram bot.")
        return
    offer_more_buttons(state)
    tell_front_line(state)
    save(drive, state)
    import_ready(drive, state)  # first: a corrected version must cancel the old one before any posting
    publish_approved(drive, state)
    redo_edits(drive, state)
    do_requests(drive, state)
    resend_unsent(drive, state)
    try:  # pick a working Gemini key before any listening work (posting above never needs Gemini)
        gemini_ok = gemini_health(drive, state, every_h=1)
    except Exception as e:
        log(f"Gemini check failed: {e}")
        gemini_ok = True
    if gemini_ok:
        make_talking(drive, state)
        make_new(drive, state)
        make_talking(drive, state)  # a video that arrived while the class was being made
    run_growth(drive, state)
    make_edit_copies(drive, state)
    if gemini_ok:
        testimonial_backfill(drive, state)
        do_requests(drive, state)
    # anything pressed during the long work above
    read_telegram(drive, state)
    publish_approved(drive, state)
    for item in extras_due(state)[:2]:
        try:
            publish_approved(drive, state, retry=[item])
        except Exception as e:
            log(f"extra platforms retry failed: {e}")
    check_buffer(state)
    redo_edits(drive, state)
    do_requests(drive, state)
    save_tiktok_login(drive)
    save(drive, state)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        if STATE.get("chat_id") and not tg.CHAT_ID:
            tg.CHAT_ID = STATE["chat_id"]
        if tg.CHAT_ID:
            alert("crash", f"সিস্টেমে একটা সমস্যা হয়েছে, কাজ থেমে গেছে:\n<code>{html.escape(str(e))[:300]}</code>\n\n"
                           "কিছুক্ষণ পর নিজে আবার চেষ্টা করবে। বারবার এই মেসেজ এলে Claude-কে জানান।", 6)
            if _STATE_ID:
                try:
                    from drive import Drive
                    save(Drive(), STATE)  # remember that the alert was sent
                except Exception:
                    pass
        sys.exit(1)
