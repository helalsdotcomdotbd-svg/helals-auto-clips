"""The teacher's own iPhone videos (face + own voice): laptop folder -> Drive -> automatic edit in the approved
style -> Telegram approval (same buttons as class clips) -> the same posting line, analytics and learning.

Drive folders: drive_talk_inbox (normal videos) and drive_urgent (urgent: made first, can be posted at once with
the "এখনই পোস্ট" button, and the finished file also goes to drive_urgent_ready, which the laptop downloads).
drive_student_inbox: practice videos that STUDENTS recorded on their phones and sent on WhatsApp; the teacher saves
the good ones in the laptop folder "ছাত্রদের ভিডিও". Same edit style, but the student is named (never the teacher),
their English is kept exactly as said, no nasheed/quote card/extra Shorts, and they wait in the normal posting line
like class clips."""
import html, json, subprocess, time
from pathlib import Path

from common import CFG, WORK, log, fix_brand_seg
import telegram as tg

BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


def inbox(drive, state=None):
    """[(file, urgent)] waiting videos: urgent ones first, then the teacher's own, then students' (file["student"])."""
    out = []
    for key, urgent in (("drive_urgent", True), ("drive_talk_inbox", False), ("drive_student_inbox", False)):
        if key not in CFG:
            continue
        try:
            out += [({**f, "student": key == "drive_student_inbox"}, urgent) for f in drive.list(key, video_only=True)]
        except Exception as e:
            log(f"talk inbox {key}: {e}")
    # a student's video that waits for the main Gemini model must not hold up the others
    later = {k: v.get("later", 0) for k, v in ((state or {}).get("talk_started") or {}).items()}
    return [x for x in out if later.get(x[0]["id"], 0) <= time.time()]


def _voice_from_prep(prep: Path, out: Path):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(prep), "-vn", "-ac", "1",
                    "-ar", "48000", str(out)], check=True)
    return out


def _seg_from_plan(plan, part=None):
    """The clip's texts in the same fields the class clips use (so posting, Telegram, analytics just work)."""
    seg = {
        "talking": True, "vertical": True, "language_spoken": "Bangla", "speaker": "teacher",
        "what_is_said_bn": plan.get("what_is_said_bn", ""), "quality_score": plan.get("quality_score", 7),
        "overlay_title_bn": plan.get("intro_title_bn", ""), "hook_bn": (plan.get("hook") or {}).get("text_bn", ""),
        "seo_title": plan.get("seo_title", ""), "title_alt_bn": plan.get("title_alt_bn", ""),
        "description_bn": plan.get("description_bn", ""), "caption_alt_bn": plan.get("caption_alt_bn", ""),
        "tags": plan.get("tags", []), "hashtags": plan.get("hashtags", []),
        "thumb_text_bn": plan.get("thumb_text_bn", ""), "thumb_text_alt_bn": plan.get("thumb_text_alt_bn", ""),
        "quote_bn": plan.get("quote_bn", ""), "is_islamic": bool(plan.get("is_islamic")),
        "topic_bn": plan.get("topic_bn", ""), "student_name": "", "is_testimonial": False, "cuts": [],
        "start_s": 0.0, "proofread": True,
    }
    if plan.get("student_video"):
        seg.update({"student_video": True, "speaker": "student", "language_spoken": "English",
                    "student_name": plan.get("student_name_en", ""), "quote_bn": "", "is_islamic": False})
    if part:
        seg.update({"seo_title": part.get("seo_title") or seg["seo_title"],
                    "title_alt_bn": part.get("seo_title") or seg["title_alt_bn"],
                    "description_bn": part.get("description_bn") or seg["description_bn"],
                    "hook_bn": part.get("hook_text_bn") or seg["hook_bn"], "highlight": True, "quote_bn": ""})
    return seg


def _part_plan(plan, part):
    """The plan for a highlight Short: its own hook, only its pieces."""
    p = dict(plan)
    p["hook"] = {"first": part["hook_first"], "last": part["hook_last"], "text_bn": part["hook_text_bn"],
                 "key_word_bn": ""}
    return p


def render_clip(drive, c, prep: Path, voice: Path, out: Path):
    """(Re)make one talking clip from its saved plan. Returns the timeline."""
    import talk_render as tr
    t = c["seg"]["talk"]
    plan = t["plan"]
    keep = [i for i in range(len(t["chunks"])) if i not in set(plan.get("drop", []))]
    pplan = _part_plan(plan, t["part"]) if t.get("part") else plan
    pplan = {**pplan, "no_music": t.get("no_music", False)}
    # set for every clip (CFG is shared by all clips of one run): blur/zoom only for a real talking-head shot
    CFG.setdefault("_talk_blur_default", CFG.get("talk_background_blur", True))
    head = (t.get("scene") or {}).get("talking_head", True)
    no_blur = t["no_blur"] if t.get("no_blur") is not None else not head
    CFG["talk_background_blur"] = CFG["_talk_blur_default"] and not no_blur
    CFG["talk_no_zoom"] = not head
    part = (t["part"]["first"], t["part"]["last"]) if t.get("part") else None
    tl = tr.render(prep, voice, t["chunks"], pplan, keep, out, part)
    seg = c["seg"]
    seg["end_s"] = round(tl["total"], 2)
    seg["kind"] = "short"  # the teacher's rule: own videos are vertical Shorts/Reels only, no landscape thumbnail
    seg["seconds"] = round(tl["total"], 1)
    t["timeline"] = tl
    return tl


def review(drive, c, prep, voice, out):
    """Gemini watches the finished video like a senior editor (standing rule: final check before Telegram). Bits it
    wants cut are mapped back to speech pieces and the video is made once more. Never drops the teacher's video."""
    import talk_render as tr
    from analyze import review_clip
    seg, t = c["seg"], c["seg"]["talk"]
    try:
        r = review_clip(out, {**seg, "kind": "short"})
    except Exception as e:
        log(f"  final review failed: {e}")
        r = None
    if not r:
        return "⚠️ শেষ যাচাই করা যায়নি (Gemini ব্যস্ত)। দেখে Approve করুন।"
    seg["review"] = {"interest_score": r.get("interest_score"), "purpose_bn": r.get("purpose_bn", "")[:200]}
    more = set()
    for cut in r.get("cut") or []:
        for x in (float(cut["start_s"]), (float(cut["start_s"]) + float(cut["end_s"])) / 2, float(cut["end_s"]) - 0.05):
            i = tr.out_to_chunk(t["timeline"], t["chunks"], x)
            if i is not None:
                more.add(i)
    hook = t["plan"].get("hook") or {}
    more -= set(range(hook.get("first", -1), hook.get("last", -2) + 1))
    note = (f"🔎 শেষ যাচাই: {html.escape(r.get('purpose_bn', ''))}\n"
            f"👥 দর্শকের প্রতিক্রিয়া: {html.escape(r.get('audience_reaction_bn', ''))} (আগ্রহ {r.get('interest_score')}/10)")
    kept = len(t["chunks"]) - len(t["plan"].get("drop", []))
    if more and len(more) <= max(3, kept // 5):
        t["plan"]["drop"] = sorted(set(t["plan"].get("drop", [])) | more)
        render_clip(drive, c, prep, voice, out)
        note += f"\n✂️ শেষ যাচাইয়ে আরও {len(more)}টি অসুন্দর অংশ কেটে নতুন করে বানানো হয়েছে"
    return note.translate(BN_DIGITS)


def send(drive, state, cid, c, prep, voice, note="", do_review=True):
    """Render, check, save in Drive and send to Telegram with the buttons."""
    import run
    out = WORK / f"{cid}.mp4"
    if not c["seg"].get("texts_checked"):
        try:
            from analyze import proofread
            proofread(c["seg"])  # titles, description, tags: a separate spelling check
            c["seg"]["texts_checked"] = True
        except Exception as e:
            log(f"proofread failed: {e}")
    fix_brand_seg(c["seg"])
    render_clip(drive, c, prep, voice, out)
    if do_review:
        note = "\n".join(x for x in (note, review(drive, c, prep, voice, out)) if x)
    c["file_id"] = drive.upload(out, "drive_clips", "video/mp4")
    if c.get("urgent"):
        try:
            ready = out.with_name(f"{Path(c['source_name']).stem}_এডিট_{cid}.mp4")
            out.rename(ready)
            out = ready
            c["ready_id"] = drive.upload(out, "drive_urgent_ready", "video/mp4")
        except Exception as e:
            log(f"urgent copy for the laptop failed: {e}")
    prev = run.telegram_copy(out, "short")
    dur, w, h = run.probe(prev)
    head = ("🚨 <b>জরুরি ভিডিও</b>\n" if c.get("urgent") else
            "🎓 <b>শিক্ষার্থীর পাঠানো ভিডিও</b>\n" if c["seg"].get("student_video") else "🎙 <b>আপনার নিজের ভিডিও</b>\n")
    c["msg_id"] = tg.send_video(prev, head + run.caption(c, note), tg.buttons(cid),
                                width=w, height=h, duration=int(dur))
    c["status"] = run.PENDING
    s = c["seg"]
    try:
        if s.get("quote_bn") and CFG.get("quote_cards", True) and not s.get("student_video"):
            import talk_render as tr
            q = tr.quote_card(s["quote_bn"], WORK / f"{cid}_quote.jpg")
            tg.send_photo(q, "💬 কোট-কার্ড: এই ভিডিও Approve করলে আপনার কথাটা ছবি হিসেবেও Facebook-এ পোস্ট হবে।",
                          reply_to=c["msg_id"])
            q.unlink(missing_ok=True)
    except Exception as e:
        log(f"extra pictures failed: {e}")
    for p in {out, prev}:
        p.unlink(missing_ok=True)


def make_new(drive, state, save, alert):
    """One waiting video (urgent first) -> its clips, sent for approval."""
    import talk_render as tr
    import talk_ai, analyze
    waiting = inbox(drive, state)
    if not waiting:
        return False
    if time.time() < state.get("gemini_wait_until", 0) and not waiting[0][1]:
        return False
    if waiting[0][1] and time.time() < state.get("gemini_wait_until", 0) - 100 * 60:
        return False  # urgent: retried every ~20 minutes
    v, urgent = waiting[0]
    student = bool(v.get("student"))
    log(f"Talking video {'(URGENT) ' if urgent else '(STUDENT) ' if student else ''}{v['name']} "
        f"({int(v.get('size', 0)) // 1048576} MB)")
    voice, prep = WORK / "talk_voice.wav", WORK / "talk_prep.mp4"
    src = WORK / ("talk_src" + Path(v["name"]).suffix)
    started = state.setdefault("talk_started", {})
    try:
        info = started.get(v["id"])
        if info and info.get("prep_id") and info.get("scene"):  # cleaned + prepared before (Gemini was busy): reuse
            drive.download(info["prep_id"], prep)
            _voice_from_prep(prep, voice)
            prep_id = info["prep_id"]
            sc = info["scene"]
        else:
            drive.download(v["id"], src)
            sc = tr.scene(src)
            tr.clean_voice(src, voice)
            tr.prepare(src, voice, prep, fit=not sc["talking_head"])
            src.unlink(missing_ok=True)
            prep_id = drive.upload(prep, "drive_edit_copies", "video/mp4")
            started[v["id"]] = {"prep_id": prep_id, "at": time.time(), "scene": sc}
            save(drive, state)
        info = started.setdefault(v["id"], {})
        # the pieces and what was heard so far are kept, so a busy Gemini never costs the same listening twice
        chunks = info.get("chunks") or tr.speech_chunks(voice)
        if not chunks:
            tg.send_message(f"ℹ️ <b>{html.escape(v['name'])}</b> ভিডিওতে কোনো কথা শোনা যায়নি, তাই এডিট করা হলো না।")
            drive.move(v["id"], "drive_processed")
            started.pop(v["id"], None)
            return True
        paths = tr.chunk_audio(voice, chunks, WORK / "talk_chunks")
        try:
            if student:
                info["chunks"] = chunks
                full = tr.chunk_audio(voice, [[0.0, chunks[-1][1]]], WORK / "talk_full")[0]
                paths.append(full)
                words = talk_ai.hear_student(chunks, paths[:-1], full, info.setdefault("heard", {}))
            else:
                words = talk_ai.transcribe(chunks, paths)
            plan = talk_ai.make_plan(chunks, words, analyze.LEARNED + talk_lessons(state), student)
            if student:
                plan = talk_ai.exact_captions(plan, words)
            plan = talk_ai.proofread_plan(plan, student)
            if student:
                plan["student_video"] = True
                plan["lower_name_bn"] = (plan.get("student_name_bn") or "").strip() or \
                    CFG.get("student_name_default_bn", "আমাদের শিক্ষার্থী")
                plan["lower_role_en"] = CFG.get("student_role_en", "Student, HELAL'S English Centre")
        except talk_ai.NeedMainModel as e:
            info["later"] = time.time() + 2 * 3600
            log(f"student video waits 2 hours for the main Gemini model: {e}")
            save(drive, state)
            return True  # go on with the next video
        except RuntimeError as e:
            state["gemini_wait_until"] = time.time() + (20 * 60 if urgent else 2 * 3600)
            if urgent:
                alert("gemini_urgent", f"জরুরি ভিডিও <b>{html.escape(v['name'])}</b>: Gemini এখন খুব ব্যস্ত, তাই একটু দেরি হচ্ছে। "
                                       "২০ মিনিট পর নিজে আবার চেষ্টা হবে।", 2)
            else:
                log("Gemini busy or out of free quota: the video waits 2 hours (nothing to tell the teacher)")
            log(f"talking video waits: {e}")
            save(drive, state)
            return False
        finally:
            for p in paths:
                p.unlink(missing_ok=True)
        drive.move(v["id"], "drive_processed")
        started.pop(v["id"], None)
        state.setdefault("sources", {})[v["id"]] = {"name": v["name"], "more_sent": True, "testi_checked": True,
                                                   "talking": True, "student": student}
        stamp = time.strftime("%y%m%d%H%M")
        parts = [None] + ([] if student else [h for h in plan.get("highlights", [])[:3]
                                              if 0 <= h["first"] < h["last"] < len(chunks)])
        wkeys = {str(k): w for k, w in words.items()}
        for n, part in enumerate(parts, 1):
            cid = f"t{stamp}{n:02d}"
            seg = _seg_from_plan(plan, part)
            seg["talk"] = {"chunks": chunks, "words": wkeys, "plan": json.loads(json.dumps(plan)), "part": part,
                           "scene": sc}
            if student:
                cid = f"s{stamp}{n:02d}"
            c = {"seg": seg, "source_id": v["id"], "source_name": v["name"], "created": time.strftime("%Y-%m-%d"),
                 "talking": True, "urgent": urgent, "talk_prep_id": prep_id, "student": student}
            try:
                note = "✂️ হাইলাইট Short (পুরো ভিডিও থেকে সেরা অংশ)" if part else ""
                if student and (info.get("heard") or {}).get("unsure"):
                    note = "⚠️ কথা স্পষ্ট শোনা যায়নি। Approve করার আগে সাবটাইটেল কথার সাথে মিলিয়ে দেখুন।"
                elif student and int(plan.get("quality_score") or 0) < 5:
                    note = "⚠️ ইংলিশ খুব পরিষ্কার নয় মনে হচ্ছে। ভালো লাগলে তবেই Approve করুন।"
                send(drive, state, cid, c, prep, voice, note, do_review=True)
            except Exception as e:
                import traceback
                traceback.print_exc()
                c["status"] = "error"
                alert("talk_clip", f"{'শিক্ষার্থীর' if student else 'আপনার'} ভিডিও <b>{html.escape(v['name'])}</b> এডিটে সমস্যা হয়েছে "
                                   f"({html.escape(str(e))[:150]})। পরের রানে আবার চেষ্টা হবে না; Claude-কে জানান।", 3)
            state["clips"][cid] = c
            save(drive, state)
        return True
    finally:
        for p in (src, voice, prep):
            p.unlink(missing_ok=True)


def redo(drive, state, cid, c, save):
    """Re-edit a talking clip from the teacher's Bangla instruction (texts, hook, cuts, music, blur)."""
    import talk_ai, run
    seg, t = c["seg"], c["seg"]["talk"]
    e = talk_ai.parse_edit(seg, c.get("edit_text", ""))
    plan = t["plan"]
    hook = plan.setdefault("hook", {})
    if e.get("hook_text_bn"):
        hook["text_bn"] = seg["hook_bn"] = e["hook_text_bn"]
        if t.get("part"):
            t["part"]["hook_text_bn"] = e["hook_text_bn"]
    if e.get("hook_first", -1) >= 0 and e.get("hook_last", -1) >= e["hook_first"]:
        hook["first"], hook["last"] = e["hook_first"], e["hook_last"]
        if t.get("part"):
            t["part"]["hook_first"], t["part"]["hook_last"] = e["hook_first"], e["hook_last"]
    for k in ("intro_title_bn", "intro_sub_bn", "end_title_bn", "end_sub_bn"):
        if e.get(k):
            plan[k] = e[k]
    for k in ("seo_title", "description_bn", "thumb_text_bn"):
        if e.get(k):
            seg[k] = e[k]
    if e.get("music") in ("on", "off"):
        t["no_music"] = e["music"] == "off"
        if e["music"] == "on":
            plan["is_islamic"] = True
    if e.get("blur") in ("on", "off"):
        t["no_blur"] = e["blur"] == "off"
    drop = set(plan.get("drop", [])) | {i for i in e.get("drop_more", []) if 0 <= i < len(t["chunks"])}
    drop -= set(e.get("keep_again", []))
    plan["drop"] = sorted(drop)
    caps = {x["i"]: x for x in plan.get("captions", [])}
    for f in e.get("caption_fixes", []):
        caps[f["i"]] = {"i": f["i"], "text": f["text"]}
    plan["captions"] = sorted(caps.values(), key=lambda x: x["i"])
    prep = drive.download(c["talk_prep_id"], WORK / "talk_prep_edit.mp4")
    voice = _voice_from_prep(prep, WORK / "talk_voice_edit.wav")
    try:
        old = c.get("file_id")
        new_id = cid + "e"
        state["clips"].pop(cid)
        state["clips"][new_id] = c
        send(drive, state, new_id, c, prep, voice, f"✏️ নতুন সংস্করণ: {html.escape(e.get('reply_bn', ''))}",
             do_review=False)
        if old:
            try:
                drive.delete(old)
            except Exception:
                pass
    finally:
        prep.unlink(missing_ok=True)
        voice.unlink(missing_ok=True)


def talk_lessons(state):
    """Lessons from the numbers that are only about the teacher's own videos."""
    rules = (state.get("learnings") or {}).get("talk_rules") or []
    if not rules:
        return ""
    return ("\nLESSONS FROM OUR NUMBERS FOR THE TEACHER'S OWN VIDEOS (use them for the hook, cuts, captions, cards "
            "and titles; honesty always wins):\n" + "\n".join(f"- {r}" for r in rules) + "\n")


def cleanup(drive, state):
    """A talking video's full-size working copy is needed for re-edits and for re-posting a top video later:
    keep it while any of its clips waits, and for talk_keep_days after posting if it did well, else delete it."""
    by_prep = {}
    for cid, c in state["clips"].items():
        if c.get("talk_prep_id"):
            by_prep.setdefault(c["talk_prep_id"], []).append(c)
    now = time.time()
    for pid, cs in by_prep.items():
        if any(c["status"] in ("pending", "awaiting_edit", "edit_requested", "approved", "error") for c in cs):
            continue
        top = any(c.get("keep_final") for c in cs)
        last = max(c.get("posted_at", 0) or c.get("approved_at", 0) or 0 for c in cs)
        days = CFG.get("talk_keep_days", 60) if top else 4
        if now - last < days * 86400:
            continue
        try:
            drive.delete(pid)
        except Exception as e:
            if "404" not in str(e) and "notFound" not in str(e):
                continue
        for c in cs:
            c.pop("talk_prep_id", None)
            t = c["seg"].get("talk") or {}
            for k in ("words", "chunks", "timeline"):
                t.pop(k, None)
        log("Cleanup: removed a talking video's working copy")
    for c in state["clips"].values():  # urgent copies the laptop has not fetched in 3 days
        if c.get("ready_id") and now - c.get("approved_at", c.get("posted_at", now)) > 3 * 86400 and \
                c["status"] in ("posted", "cancelled"):
            try:
                drive.delete(c["ready_id"])
            except Exception:
                pass
            c.pop("ready_id", None)
