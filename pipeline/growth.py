"""Extra growth jobs (all free, all silent unless the teacher must act):
  - quote cards: the teacher's own words as a branded picture, posted on the Facebook pages (+ Instagram)
  - thumbnail A/B test for YouTube long videos (two texts, ABBA days, the one with more views stays)
  - re-post an old top video with a NEW hook and titles (once a week at most, through Telegram approval)
  - mark top videos early so their files are kept for a later re-post
"""
import datetime as dt
import html, time
from pathlib import Path

from common import CFG, WORK, log

BD = dt.timezone(dt.timedelta(hours=6))
BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


# ---------------------------------------------------------------- quote cards
def queue_quote(state, cid, c):
    """Called when a clip with a quote is approved."""
    q = (c["seg"].get("quote_bn") or "").strip()
    if q and CFG.get("quote_cards", True) and not any(x["cid"] == cid for x in state.get("quotes", [])):
        state.setdefault("quotes", []).append({"cid": cid, "text": q, "at": time.time(), "done": False})


def post_quote(drive, state, save):
    """One quote picture a day at quote_time_bd (between the video posts), on both pages (+ Instagram)."""
    import publish as pub
    import talk_render as tr
    from common import fix_brand
    now = dt.datetime.now(BD)
    hh, mm = map(int, CFG.get("quote_time_bd", "12:30").split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    day = now.strftime("%Y-%m-%d")
    if now < slot or now - slot > dt.timedelta(hours=6) or state.get("quote_day") == day:
        return
    todo = [q for q in state.get("quotes", []) if not q.get("done")]
    if not todo:
        return
    q = todo[0]
    state["quote_day"] = day
    pub.FB_STATE = state
    img = tr.quote_card(fix_brand(q["text"]), WORK / "quote.jpg")
    msg = (f"“{q['text']}”\n— {CFG.get('talk_name_bn', 'হেলাল উদ্দিন')}, হেলাল'স ইংলিশ সেন্টার\n\n"
           f"{CFG['description_footer']}\n\n{' '.join(CFG['base_hashtags'])}")
    links, url = {}, ""
    delay = int(CFG.get("facebook_second_page_delay_min", 90)) * 60
    for n, page in enumerate(pub.page_ids()):
        try:
            pid, u = pub.facebook_photo(img, msg, page, int(time.time()) + delay * n if n else 0)
            links[f"Facebook{'' if n == 0 else ' ' + str(n + 1)}"] = pid
            url = url or u
        except Exception as e:
            log(f"quote card on page {page} failed: {e}")
    if url and CFG.get("upload_to_instagram", True):
        for page, ig in pub.instagram_accounts(state).items():
            try:
                links["Instagram"] = pub.instagram_photo(url, msg, page, ig)
                break
            except Exception as e:
                log(f"quote card on Instagram failed: {e}")
    q["done"], q["links"], q["posted_at"] = True, links, time.time()
    img.unlink(missing_ok=True)
    state["quotes"] = [x for x in state["quotes"] if not x.get("done") or time.time() - x.get("posted_at", 0) < 30 * 86400]
    log(f"Quote card posted: {links}")
    save(drive, state)


# ---------------------------------------------------------------- thumbnail A/B test
def start_ab(drive, c, video: Path, thumb_a):
    """At YouTube upload of a long video: keep thumbnail A and make thumbnail B (needs a frame of the video)."""
    import run
    s = c["seg"]
    alt = (s.get("thumb_text_alt_bn") or "").strip()
    if not CFG.get("thumbnail_ab_test", True) or not alt or alt == s.get("thumb_text_bn") or not thumb_a:
        return
    b = None
    try:
        b = run.make_thumb(video, {**s, "thumb_text_bn": alt})
        b = b.rename(b.with_name(b.stem + "_B.jpg"))
        c["ab"] = {"phase": "new", "a": s.get("thumb_text_bn"), "b": alt, "showing": "A",
                   "a_id": drive.upload(Path(thumb_a), "drive_edit_copies", "image/jpeg"),
                   "b_id": drive.upload(b, "drive_edit_copies", "image/jpeg")}
    except Exception as e:
        log(f"A/B thumbnail failed: {e}")
        c.pop("ab", None)
    finally:
        if b:
            Path(b).unlink(missing_ok=True)


def run_ab(drive, state, save):
    """ABBA over days 2-5 after posting (day 1 is skipped: every video gets its first rush then).
    A = thumbnail text at upload, B = the alternative. Views per hour in each window decide; the winner stays and
    the result goes into the learning loop (which wording our audience clicks)."""
    import publish as pub
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from common import google_creds
    plan = ["A", "B", "B", "A"]
    yt = None
    for cid, c in state["clips"].items():
        ab = c.get("ab")
        if not ab or ab.get("phase") == "done" or c["status"] != "posted" or not ab.get("b_id"):
            continue
        link = c.get("links", {}).get("YouTube", "")
        if not link:
            continue
        vid = link.rstrip("/").split("/")[-1]
        age_h = (time.time() - c.get("posted_at", time.time())) / 3600
        step = int((age_h - 24) // 24)  # 0..3 inside the test
        if step < 0:
            continue
        try:
            views = pub.youtube_views([vid]).get(vid)
        except Exception as e:
            log(f"A/B views failed: {e}")
            continue
        if views is None:
            continue
        marks = ab.setdefault("marks", [])  # [hours, views, side]
        if marks and marks[-1][2] == (plan[step] if step < 4 else "end"):
            continue  # nothing new yet
        side = plan[step] if step < 4 else "end"
        marks.append([round(age_h, 1), views, side])
        want = side
        if side == "end":
            per = {"A": [0.0, 0.0], "B": [0.0, 0.0]}
            for (h0, v0, s0), (h1, v1, _) in zip(marks, marks[1:]):
                if s0 in per and h1 > h0:
                    per[s0][0] += v1 - v0
                    per[s0][1] += h1 - h0
            ra = per["A"][0] / per["A"][1] if per["A"][1] else 0
            rb = per["B"][0] / per["B"][1] if per["B"][1] else 0
            want = "B" if rb > ra * 1.1 else "A"
            ab["winner"] = want
            ab["rates"] = [round(ra, 2), round(rb, 2)]
            ab["phase"] = "done"
            state.setdefault("ab_results", []).append({"a": ab["a"], "b": ab["b"], "winner": want,
                                                      "views_per_hour": ab["rates"], "title": c["seg"].get("seo_title")})
            del state["ab_results"][:-20]
            log(f"A/B {cid}: winner {want} ({ab['rates']})")
        if want == ab.get("showing", "A"):
            save(drive, state)
            continue
        try:
            if yt is None:
                yt = build("youtube", "v3", credentials=google_creds(), cache_discovery=False)
            if want == "B":
                p = drive.download(ab["b_id"], WORK / f"ab_{cid}.jpg")
            else:
                if not ab.get("a_id"):
                    continue
                p = drive.download(ab["a_id"], WORK / f"ab_{cid}.jpg")
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(p), mimetype="image/jpeg")).execute()
            ab["showing"] = want
            p.unlink(missing_ok=True)
        except Exception as e:
            log(f"A/B thumbnail switch failed: {e}")
        if ab.get("phase") == "done":
            for k in ("a_id", "b_id"):
                try:
                    drive.delete(ab.pop(k))
                except Exception:
                    pass
        save(drive, state)


# ---------------------------------------------------------------- top videos: keep + re-post
def mark_top(state):
    """After 2 days: the top fifth of videos (fair views at 48 h) keep their files for a re-post later."""
    stats = state.get("stats", {})
    rows = []
    for cid, c in state["clips"].items():
        if c["status"] != "posted":
            continue
        hist = stats.get(cid, {}).get("hist", [])
        v48 = next((v for h, v in hist if h >= 44), None)
        if v48 is not None:
            rows.append((v48, cid))
    if len(rows) < 5:
        return
    rows.sort(reverse=True)
    for v, cid in rows[:max(1, len(rows) // 5)]:
        c = state["clips"][cid]
        if not c.get("keep_final"):
            c["keep_final"] = True
            c["keep_since"] = time.time()
            if c.get("file_id") and not c.get("talk_prep_id"):
                c["final_kept_id"] = c["file_id"]  # cleanup keeps this posted file for a later re-post


def repost(drive, state, save, send_message):
    """Once a week (Wednesday): the best video posted 30+ days ago (and not re-posted yet) gets a new hook,
    new titles and a new thumbnail, and goes to Telegram for approval like any new video."""
    import run, talk_ai, talking
    import talk_render as tr
    now = dt.datetime.now(BD)
    week = now.strftime("%G-W%V")
    if not CFG.get("repost_top_videos", True) or now.weekday() != 2 or now.hour < 11 or state.get("repost_week") == week:
        return
    state["repost_week"] = week
    stats = state.get("stats", {})
    cands = []
    for cid, c in state["clips"].items():
        if c["status"] != "posted" or c.get("reposted") or c.get("repost_of") or not c.get("keep_final") \
                or c["seg"].get("student_video"):  # the re-hook prompt speaks about the teacher's own words
            continue
        age = (time.time() - c.get("posted_at", time.time())) / 86400
        if age < 30:
            continue
        has_file = c.get("talk_prep_id") or c.get("final_kept_id")
        if not has_file:
            continue
        hist = stats.get(cid, {}).get("hist", [])
        cands.append(((hist[-1][1] if hist else 0) / max(age, 1), cid, age))
    if not cands:
        save(drive, state)
        return
    _, cid, age = max(cands)
    old = state["clips"][cid]
    import copy
    c = copy.deepcopy(old)
    for k in ("links", "msg_id", "file_id", "posted_at", "approved_at", "keep_final", "ab", "status", "ready_id"):
        c.pop(k, None)
    c["repost_of"] = cid
    c["urgent"] = False
    seg = c["seg"]
    try:
        from insights import editor_notes
        h = talk_ai.new_hook(seg, age, editor_notes(state))
    except Exception as e:
        log(f"re-post hook failed: {e}")
        save(drive, state)
        return
    seg.update({"seo_title": h["seo_title"], "title_alt_bn": h["title_alt_bn"], "description_bn": h["description_bn"],
                "thumb_text_bn": h["thumb_text_bn"], "hook_bn": h["hook_text_bn"]})
    new_id = f"r{time.strftime('%y%m%d%H%M')}"
    note = f"🔁 পুরনো সেরা ভিডিও (আগে ভালো চলেছিল), নতুন হুক ও নতুন শিরোনামে আবার পোস্টের জন্য"
    try:
        if c.get("talk_prep_id") and seg.get("talk", {}).get("chunks"):
            seg["talk"]["plan"].setdefault("hook", {})["text_bn"] = h["hook_text_bn"]
            if seg["talk"].get("part"):
                seg["talk"]["part"]["hook_text_bn"] = h["hook_text_bn"]
            prep = drive.download(c["talk_prep_id"], WORK / "repost_prep.mp4")
            voice = talking._voice_from_prep(prep, WORK / "repost_voice.wav")
            try:
                talking.send(drive, state, new_id, c, prep, voice, note, do_review=False)
            finally:
                prep.unlink(missing_ok=True)
                voice.unlink(missing_ok=True)
        else:  # class clip: a new 2 s hook card in front of the kept final video
            final = drive.download(c["final_kept_id"], WORK / "repost_final.mp4")
            frame = WORK / "repost_frame.jpg"
            run_ff = __import__("subprocess").run
            run_ff(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "4", "-i", str(final),
                    "-frames:v", "1", str(frame)], check=True)
            vertical = seg.get("kind") == "short" or seg.get("vertical")
            card = tr.hook_card(frame, h["hook_text_bn"], WORK / "repost_card.mp4", vertical=vertical)
            out = WORK / f"{new_id}.mp4"
            w, hh = (1080, 1920) if vertical else (1920, 1080)
            run_ff(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(card), "-i", str(final),
                    "-filter_complex", f"[1:v]scale={w}:{hh}:force_original_aspect_ratio=decrease,pad={w}:{hh}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1[v1];"
                    "[1:a]aresample=48000,aformat=channel_layouts=stereo[a1];"
                    "[0:v][0:a][v1][a1]concat=n=2:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(out)], check=True)
            for p in (final, frame, card):
                p.unlink(missing_ok=True)
            seg["end_s"] = round(seg.get("end_s", 0) + 2.2, 2)
            c["file_id"] = drive.upload(out, "drive_clips", "video/mp4")
            prev = run.telegram_copy(out, seg["kind"])
            dur, w_, h_ = run.probe(prev)
            c["msg_id"] = __import__("telegram").send_video(prev, run.caption(c, note), __import__("telegram").buttons(new_id),
                                                            width=w_, height=h_, duration=int(dur))
            c["status"] = run.PENDING
            for p in {out, prev}:
                p.unlink(missing_ok=True)
        state["clips"][new_id] = c
        old["reposted"] = new_id
        log(f"Re-post of {cid} sent for approval as {new_id}")
    except Exception as e:
        log(f"re-post failed: {e}")
    save(drive, state)
