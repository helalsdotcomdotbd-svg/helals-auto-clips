"""Before / after videos of the same student.

Every new clip of a student speaking English (name read from the on-screen label) is kept as a small
"moment" file in Drive. When the same student shows up again at least `progress_min_days` later, Gemini
listens to both moments. Only if the student is really better now (same person, clearly more fluent or
confident) is a before/after Short made and sent for approval like any other clip."""
import datetime as dt
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import List

from pydantic import BaseModel

from common import CFG, WORK, log

BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
BN_MONTHS = ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই", "আগস্ট", "সেপ্টেম্বর",
             "অক্টোবর", "নভেম্বর", "ডিসেম্বর"]
PART_MAX = 27  # seconds of each side, so the whole Short stays under a minute
MOMENT_MAX = 60


def norm_name(name):
    n = re.sub(r"\(.*?\)|\[.*?\]", " ", name or "").lower()
    n = re.sub(r"[^\w\s]", " ", n)
    n = " ".join(w for w in n.split() if not w.isdigit())
    return n if len(n.replace(" ", "")) >= 3 else ""


def class_date(source_name):
    m = re.search(r"(20\d\d)[-_. ]?(\d\d)[-_. ]?(\d\d)", source_name or "")
    if m:
        try:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            pass
    return time.strftime("%Y-%m-%d")


def save_moments(drive, state, src: Path, source_id, source_name, segs, cids):
    """Keep the student's good speaking part (already cleaned of weak bits) for later comparisons."""
    from render import prepare
    moments = state.setdefault("moments", [])
    day = class_date(source_name)
    new = []
    for seg, cid in zip(segs, cids):
        key = norm_name(seg.get("student_name"))
        lang = (seg.get("language_spoken") or "").lower()
        if not key or "english" not in lang or seg.get("speaker", "student") == "teacher":
            continue
        if any(m["key"] == key and m["date"] == day for m in moments):
            continue  # one moment per student per class is enough
        out = WORK / f"moment_{cid}.mp4"
        tmp = WORK / f"moment_{cid}_j.mp4"
        try:
            v, a, b = prepare(src, seg["start_s"], seg["end_s"], seg.get("cuts"), tmp)
            b = min(b, a + MOMENT_MAX)  # small files: 720p, at most one minute (about 3-6 MB)
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.2f}", "-to", f"{b:.2f}",
                            "-i", str(v), "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,"
                            "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30", "-c:v", "libx264", "-preset",
                            "veryfast", "-crf", "26", "-c:a", "aac", "-b:a", "96k", str(out)], check=True)
            fid = drive.upload(out, "drive_moments", "video/mp4")
        except Exception as e:
            log(f"  could not keep the moment of {seg.get('student_name')}: {e}")
            continue
        finally:
            tmp.unlink(missing_ok=True)
            out.unlink(missing_ok=True)
        m = {"key": key, "name": seg["student_name"], "date": day, "file_id": fid, "cid": cid,
             "source_id": source_id, "said": seg.get("what_is_said_bn", ""), "dur": round(b - a, 1)}
        moments.append(m)
        new.append(m)
        log(f"  kept a moment of {seg['student_name']} ({day})")
    return new


COMPARE_PROMPT = """You compare two recordings of a student of HELAL'S English Centre (spoken English for Bangladeshi
expatriates). Audio 1 = BEFORE (class on {d1}). Audio 2 = NOW (class on {d2}). On-screen name: {name}.
Be strictly honest; the video will be posted publicly as proof of progress.
- same_person: true only if it is clearly the same student in both (voice, name).
- clearly_better: true only if the student is CLEARLY better now: speaks more fluently, longer sentences, fewer
  pauses, more confidence. If you are not sure, false.
- what_changed_bn: 1-2 Bangla sentences about the real change you hear.
- before_start_s/before_end_s and after_start_s/after_end_s: the best window of at most {mx} seconds in each audio
  that shows the difference, starting and ending between sentences (seconds from the start of that audio).
- overlay_title_bn (max 40 chars), hook_bn (max 28 chars), thumb_text_bn (max 24 chars): Bangla, attractive but
  100% true to what you hear (e.g. "দেখুন কতটা বদলে গেছে!", "এখন থেমে থেমে নয়, সাবলীল!").
- seo_title (max 70 chars, main search phrase first, e.g. "স্পোকেন ইংলিশ ক্লাসে ছাত্রের উন্নতি: আগে আর এখন"),
  description_bn (2-4 honest Bangla sentences), tags (10-15), hashtags (5-8, Bangla or English, start with #).
The centre's name: in Bangla text "হেলাল'স ইংলিশ সেন্টার", in English "HELAL'S English Centre". Never use "ভাই".
Never invent durations, countries or results; the time between the classes is given above and may be used.
"""


class Compare(BaseModel):
    same_person: bool
    clearly_better: bool
    what_changed_bn: str
    before_start_s: float
    before_end_s: float
    after_start_s: float
    after_end_s: float
    overlay_title_bn: str
    hook_bn: str
    thumb_text_bn: str
    seo_title: str
    description_bn: str
    tags: List[str]
    hashtags: List[str]


def _mp3(video: Path):
    out = video.with_suffix(".mp3")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1",
                    "-ar", "16000", "-b:a", "32k", str(out)], check=True)
    data = out.read_bytes()
    out.unlink(missing_ok=True)
    return data


def compare(before: Path, after: Path, m1, m2):
    from google import genai
    from google.genai import types
    import analyze
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    prompt = COMPARE_PROMPT.format(d1=m1["date"], d2=m2["date"], name=m2["name"], mx=PART_MAX)
    a1, a2 = _mp3(before), _mp3(after)
    models = [CFG["gemini_model"]] + CFG.get("gemini_fallback_models", [])
    for m in [x for x in dict.fromkeys(models) if x not in analyze.DEAD]:
        try:
            resp = client.models.generate_content(
                model=m, contents=["Audio 1 (BEFORE):", types.Part.from_bytes(data=a1, mime_type="audio/mp3"),
                                   "Audio 2 (NOW):", types.Part.from_bytes(data=a2, mime_type="audio/mp3"), prompt],
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Compare, temperature=0.1))
            return json.loads(resp.text)
        except Exception as e:
            if "NOT_FOUND" in str(e)[:80]:
                analyze.DEAD.add(m)
            log(f"  compare with {m} failed: {str(e)[:120]}")
    return None


def gap_text(d1, d2):
    days = (dt.date.fromisoformat(d2) - dt.date.fromisoformat(d1)).days
    if days < 45:
        txt = f"{max(1, round(days / 7))} সপ্তাহ পরে..."
    elif days < 365:
        txt = f"{round(days / 30)} মাস পরে..."
    else:
        txt = f"{round(days / 365, 1):g} বছর পরে..."
    return txt.translate(BN_DIGITS)


def month_label(d, other):
    d, o = dt.date.fromisoformat(d), dt.date.fromisoformat(other)
    s = BN_MONTHS[d.month - 1]
    if d.year != o.year:
        s += f" {d.year}".translate(BN_DIGITS)
    return s


def _window(a, b, dur):
    a, b = max(0.0, float(a)), min(float(b), dur)
    if b - a < 6:  # nonsense window: take the start of the moment
        a, b = 0.0, min(dur, PART_MAX)
    return a, min(b, a + PART_MAX)


def make_pairs(drive, state, new_moments, send_for_approval):
    """For each student who just spoke again, compare with their earliest moment and maybe make a video."""
    min_days = int(CFG.get("progress_min_days", 30))
    made = state.setdefault("progress_made", {})
    for m2 in new_moments:
        last = made.get(m2["key"])
        if last and (dt.date.fromisoformat(m2["date"]) - dt.date.fromisoformat(last)).days < min_days:
            continue
        older = [m for m in state.get("moments", []) if m["key"] == m2["key"] and m is not m2
                 and (dt.date.fromisoformat(m2["date"]) - dt.date.fromisoformat(m["date"])).days >= min_days]
        tried = state.setdefault("progress_tried", [])
        older = [m for m in older if f"{m['file_id']}>{m2['file_id']}" not in tried]
        if not older:
            continue
        m1 = min(older, key=lambda m: m["date"])
        tried.append(f"{m1['file_id']}>{m2['file_id']}")
        p1 = drive.download(m1["file_id"], WORK / "pb_before_src.mp4")
        p2 = drive.download(m2["file_id"], WORK / "pb_after_src.mp4")
        try:
            r = compare(p1, p2, m1, m2)
            if not r:
                continue
            if not (r["same_person"] and r["clearly_better"]):
                log(f"  before/after of {m2['name']}: not clearly better yet, no video ({r.get('what_changed_bn', '')})")
                continue
            b1 = _window(r["before_start_s"], r["before_end_s"], m1.get("dur", PART_MAX))
            b2 = _window(r["after_start_s"], r["after_end_s"], m2.get("dur", PART_MAX))
            total = (b1[1] - b1[0]) + (b2[1] - b2[0]) + 2.0
            seg = {k: r[k] for k in ("overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn",
                                     "tags", "hashtags")}
            seg.update({
                "kind": "short", "start_s": 0.0, "end_s": round(total, 2), "start": "", "end": "",
                "language_spoken": "English", "speaker": "student", "student_name": m2["name"],
                "what_is_said_bn": r["what_changed_bn"], "quality_score": 9, "is_testimonial": False,
                "progress": {"before": {"file_id": m1["file_id"], "date": m1["date"], "start_s": b1[0], "end_s": b1[1]},
                             "after": {"file_id": m2["file_id"], "date": m2["date"], "start_s": b2[0], "end_s": b2[1]},
                             "gap_text": gap_text(m1["date"], m2["date"]),
                             "before_label": "আগে · " + month_label(m1["date"], m2["date"]),
                             "after_label": "এখন · " + month_label(m2["date"], m1["date"])},
            })
            cid = time.strftime("%y%m%d%H%M") + "pa"
            c = {"seg": seg, "source_id": m2["source_id"], "source_name": f"আগে-পরে: {m2['name']}",
                 "created": time.strftime("%Y-%m-%d")}
            send_for_approval(cid, c, None, drive, note=f"📈 <b>আগে আর এখন</b>: {m2['name']} "
                              f"({m1['date']} → {m2['date']})")
            state["clips"][cid] = c
            made[m2["key"]] = m2["date"]
            log(f"  before/after video made for {m2['name']}")
            return  # one per run is plenty
        finally:
            p1.unlink(missing_ok=True)
            p2.unlink(missing_ok=True)


def render_from_moments(drive, seg, out: Path):
    from render import render_progress
    p = seg["progress"]
    f1 = drive.download(p["before"]["file_id"], WORK / "pr_before.mp4")
    f2 = drive.download(p["after"]["file_id"], WORK / "pr_after.mp4")
    try:
        return render_progress((f1, p["before"]["start_s"], p["before"]["end_s"], None),
                               (f2, p["after"]["start_s"], p["after"]["end_s"], None),
                               seg["overlay_title_bn"], out, seg.get("hook_bn", ""), seg.get("kind", "short"),
                               p["gap_text"], p["before_label"], p["after_label"])
    finally:
        f1.unlink(missing_ok=True)
        f2.unlink(missing_ok=True)


def cleanup_moments(drive, state, used=0, limit=0):
    """Saved moments never grow without end: per student only the FIRST moment (the "before") and the
    LATEST one are kept; a student not seen for a year is forgotten; if Drive is over 80% full, older
    moments go first (each student's latest stays). Moments used by a clip still waiting are kept."""
    POSTED, CANCELLED = "posted", "cancelled"  # same as run.py
    moments = state.get("moments", [])
    if not moments:
        return 0
    busy = set()
    for c in state.get("clips", {}).values():
        p = c.get("seg", {}).get("progress")
        if p and c.get("status") not in (POSTED, CANCELLED):
            busy |= {p["before"]["file_id"], p["after"]["file_id"]}
    today = dt.date.today()
    by = {}
    for m in moments:
        by.setdefault(m["key"], []).append(m)
    drop = []
    for key, ms in by.items():
        ms.sort(key=lambda m: m["date"])
        latest = ms[-1]
        if (today - dt.date.fromisoformat(latest["date"])).days > 365:
            drop += ms
            continue
        drop += ms[1:-1]  # keep first + latest
        if limit and used > 0.8 * limit and len(ms) > 1 and (today - dt.date.fromisoformat(ms[0]["date"])).days > 120:
            drop.append(ms[0])
    gone = 0
    for m in drop:
        if m["file_id"] in busy:
            continue
        try:
            drive.delete(m["file_id"])
        except Exception as e:
            if "404" not in str(e) and "notFound" not in str(e):
                log(f"Cleanup: could not delete moment of {m['name']}: {e}")
                continue
        moments.remove(m)
        gone += 1
    if gone:
        log(f"Cleanup: {gone} old student moments deleted")
    return gone
