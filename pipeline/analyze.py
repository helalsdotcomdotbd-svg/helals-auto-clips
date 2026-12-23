"""Gemini listens to the whole class (Bangla + English), finds every good part,
decides Short (vertical) or Long (landscape, full conversation), and writes
honest, SEO-friendly titles, descriptions and tags."""
import json, os, re, subprocess, time
from pathlib import Path
from typing import List

from pydantic import BaseModel

from common import CFG, log

PROMPT = """You are the video editor and YouTube/Facebook SEO expert for HELAL'S English Centre,
a Bangladeshi spoken-English school. The audience: Bangladeshi expatriates (প্রবাসী) in the Middle East,
Malaysia, Singapore, Europe, and people planning to go abroad, who want to speak simple English for work
and daily life, without memorising grammar. Most viewers watch on mobile and search in Bangla or Banglish.

The attached audio is a recorded online class. People speak Bangla, English or a mix.
Listen to the WHOLE recording carefully before answering, from the first to the last minute.
Good parts near the end count just as much as parts near the start: check every section of the recording.

TASK: Find ONLY the best parts (at most {max_n}; fewer is better than one ordinary part). Two kinds:

A) "long" = the COMPLETE practice/conversation between the teacher and ONE student, from where that
   student's turn starts (greeting / being called) to where it clearly ends. Keep it whole, do not cut
   the middle. {long_min}-{long_max} seconds. Use this when a student practises speaking for a while.
   VERY IMPORTANT: when a student speaks English continuously for a long time (2, 5 or even 10+ minutes),
   return that WHOLE stretch as ONE long part, from its very start to its very end. Never return only a small
   piece of it and never split it into several parts. Pauses, noises, stumbles or Bangla slips inside it do
   NOT end the stretch: an editor will cut those bits out later. You may ALSO return a short highlight from it.
B) "short" = one strong highlight of {short_min}-{short_max} seconds for vertical Shorts/Reels.
   It must make sense on its own. A short may come from inside a long part.

These videos are REAL class recordings used as social proof (people should see real students really
speaking in a live class), not tutorials. All students have agreed to be shown.
MOST IMPORTANT, NEVER MISS: TESTIMONIALS. Any moment where a student praises the centre (HELAL'S English Centre),
the teacher, the class or the method, says they improved / gained confidence thanks to the class, thanks the
teacher, recommends the class to others, or gives a good review, especially happily or with a smile. These are
the most valuable clips. Return EVERY such moment, even short ones (10-60 s, usually "short"), in addition to
the {max_n} other parts. Set is_testimonial true for them. Start where the student begins the praise and include
the whole praise. The title must say honestly what the student said (e.g. "ছাত্রের মুখে ক্লাসের অভিজ্ঞতা").

Then prefer these moments, best first:
  1. a student speaking English confidently or fluently (or clearly better than at the start),
  2. the teacher correcting a student in a friendly or funny way and the student getting it right,
  3. lively moments: laughter, applause, the class reacting, a student's happy reaction,
  4. a real testimonial (what a student says about their progress or the class),
  5. the teacher teaching one useful sentence for work/shop/hospital/airport/life abroad with its Bangla meaning.

Avoid: silence, connection problems, roll call, admin or payment talk, personal phone numbers,
chit-chat without context. Every part must start at the beginning of a sentence and end after a complete thought.

For EACH part return:
- kind: "short" or "long"
- is_testimonial: true ONLY if a student really praises/thanks/recommends the centre, teacher or class here
- start, end: exact timestamps in the recording, "MM:SS" or "H:MM:SS"
- language_spoken: "English", "Bangla" or "Mixed" (what is ACTUALLY spoken in this part)
- speaker: "student", "teacher" or "both"
- what_is_said_bn: 1-3 Bangla sentences describing accurately what happens
- quality_score: 1-10, be strict. 9-10 = a stranger scrolling Facebook would stop and watch to the end (real joy or
  laughter, a shy student finding courage, clear progress, two minutes or more of really good English in one go);
  7-8 = a clear, interesting or useful moment with real life in it (a student speaking well, a friendly or funny
  correction that works, a sentence people need at work); 5-6 = correct but ordinary practice, like many other
  clips; 1-4 = dull, unclear, or only makes sense inside the class. Only 7 and more is posted, so most classes
  give one to three clips, and a weak class gives none
- overlay_title_bn: max 40 characters, Bangla title text shown ON the video
- hook_bn: max 28 characters, a short punchy line shown big in the first 3 seconds to make people stop
  scrolling. Always Bangla. Build it from what the student really says (their main point), polished into an attractive,
  attention-grabbing line; the core meaning must stay true. It must be STRICTLY
  based on what is actually said or happens in this part (e.g. the student's
  own words, what the teacher corrects, "লাইভ ক্লাসে ইংরেজিতে কথা বলছে" only if that is true). No invention.
- thumb_text_bn: max 24 characters, Bangla, shown very big on the thumbnail. Build it from what the student REALLY
  says in this part (their main point / feeling), then make it an attractive, curiosity-making hook line that makes
  the audience want to watch. You may polish and reword it nicely; it need not be word-for-word, but the core
  meaning must stay true (no claims the student did not make). E.g. student: "I can speak now" ->
  "এখন আমি ইংরেজিতে কথা বলতে পারি!"; student praises the class -> "এই ক্লাসই আমার ভয় দূর করেছে!" (only if true).
- student_name: the featured student's name ONLY if you are sure of it, else "". Never guess a name.
- seo_title: YouTube/Facebook title. Long: max 90 characters; short: max 70 characters. Put the main search
  phrase first. Use phrases people search for, where true: স্পোকেন ইংলিশ ক্লাস, লাইভ ক্লাস, ছাত্রের ইংরেজি
  প্র্যাকটিস, ইংরেজিতে কথা বলা, প্রবাসীদের জন্য ইংলিশ, Spoken English Class, English Speaking Practice.
  Natural Bangla, true to the content.
- description_bn: 2-4 lines in Bangla, specific to THIS part (what the viewer will learn/see), with search
  phrases used naturally. Do not include phone numbers or links (added automatically).
- tags: 8-15 search tags (Bangla and English/Banglish) that this audience really types,
  e.g. "spoken english bangla", "ইংরেজিতে কথা বলা", "প্রবাসী ইংলিশ", "english for work abroad".
- hashtags: 3-5 hashtags without spaces.

STRICT HONESTY RULES (titles, overlay, description):
- The centre's name must ALWAYS be spelled exactly: in Bangla text "হেলাল'স ইংলিশ সেন্টার" (e.g. "হেলাল'স ইংলিশ
  সেন্টারের ক্লাস"), in English text "HELAL'S English Centre", hashtag #HELALSEnglishCentre. No other spelling.
- 100% true to what is said in that part. Never invent facts.
- Say a student is "speaking English" ONLY if language_spoken is "English" or mostly English AND a student speaks.
- Do not mention durations ("3 months"), names, countries or results unless clearly said in that part.
- Simple spoken Bangla, respectful "আপনি". Never use the word "ভাই". No fake urgency, no clickbait lies, no emojis.
If nothing is good, return an empty list.
"""


class Segment(BaseModel):
    kind: str
    start: str
    end: str
    language_spoken: str
    speaker: str
    what_is_said_bn: str
    quality_score: int
    overlay_title_bn: str
    hook_bn: str
    student_name: str
    thumb_text_bn: str
    is_testimonial: bool
    seo_title: str
    description_bn: str
    tags: List[str]
    hashtags: List[str]


class Result(BaseModel):
    segments: List[Segment]


def fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"


def to_seconds(ts: str) -> float:
    sec = 0.0
    for p in re.findall(r"\d+(?:\.\d+)?", ts):
        sec = sec * 60 + float(p)
    return sec


def extract_audio(video: Path, out: Path):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", str(out)], check=True)
    return out


def silences(audio: Path):
    """List of (start, end) pauses, used to cut exactly between sentences."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(audio), "-af",
                        "silencedetect=noise=-32dB:d=0.35", "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", p.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", p.stderr)]
    return list(zip(starts, ends))


def snap(st, en, pauses):
    near_start = [e for s, e in pauses if st - 3 <= e <= st + 1.5]
    if near_start:
        st = max(min(near_start, key=lambda e: abs(e - st)) - 0.2, 0)
    near_end = [s for s, e in pauses if en - 1.5 <= s <= en + 3]
    if near_end:
        en = min(near_end, key=lambda s: abs(s - en)) + 0.3
    return st, en


REQUEST_PROMPT = """You are the video editor for HELAL'S English Centre (Bangladeshi spoken-English school for expatriates).
The attached audio is a recorded online class (Bangla, English or mixed). Listen to the WHOLE recording.

The teacher asked for a specific part, in their own words (Bangla, maybe voice-typed):
"{request}"
If the request is about praise / reviews / testimonials, return EVERY moment where a student praises, thanks or
recommends the centre, teacher or class (up to 6), each as its own part, with is_testimonial true.

Find the part(s) that match this request best (usually 1, at most 2) and choose the most beautiful, engaging
stretch of it. Decide "short" (vertical, {short_min}-{short_max} s, one strong highlight) or "long"
(landscape, the complete conversation, {long_min}-{long_max} s); if the teacher says short/long/Reel/বড়, follow it.
Start at the beginning of a sentence and end after a complete thought.
If nothing matches, return an empty list.

For each part return the same fields as always:
kind, is_testimonial, start, end ("MM:SS" or "H:MM:SS"), language_spoken, speaker, what_is_said_bn, quality_score,
overlay_title_bn (max 40 chars), hook_bn (max 28 chars, strictly from what is said), thumb_text_bn (max 24 chars), student_name (only if clearly
said), seo_title (search phrases like স্পোকেন ইংলিশ ক্লাস, লাইভ ক্লাস, ছাত্রের ইংরেজি প্র্যাকটিস where true),
description_bn (2-4 lines, no phone numbers or links), tags (8-15), hashtags (3-5).
STRICT HONESTY: everything 100% true to what is said in that part. Respectful আপনি. Never use the word "ভাই".
"""


PIECE, OVERLAP = 20 * 60, 60  # seconds
DEAD = set()  # Gemini models that no longer exist
# Lessons from our own YouTube/Facebook numbers (set by run.py from insights.py; empty = none yet)
LEARNED = ""
SHORT = None  # (min, max) Shorts seconds the numbers prefer, inside the config limits
TICK = None  # set by run.py: handles Telegram button presses while Gemini is busy


def _wait(seconds):
    """Sleep, but answer Telegram presses every ~20 s so the teacher never waits for a long job."""
    end = time.time() + seconds
    while True:
        if TICK:
            try:
                TICK()
            except Exception as e:
                print(f"telegram tick failed: {e}", flush=True)
        left = end - time.time()
        if left <= 0:
            return
        time.sleep(min(20, left))


def join_stretches(found):
    """Classes are heard in ~20 min pieces. A long stretch that crosses a piece border comes back as two long
    parts that touch or overlap: join them into one, so a 10-minute English stretch stays one video."""
    longs = sorted([s for s in found if s["kind"].lower().startswith("l")], key=lambda s: s["_st"])
    others = [s for s in found if not s["kind"].lower().startswith("l")]
    joined = []
    for s in longs:
        p = joined[-1] if joined else None
        if p and s["_st"] <= p["_en"] + 5 and s.get("speaker") == p.get("speaker"):
            if s["_en"] > p["_en"]:
                p["_en"] = s["_en"]
                p["end"] = s["end"]
            p["quality_score"] = max(p["quality_score"], s["quality_score"])
            p["is_testimonial"] = bool(p.get("is_testimonial") or s.get("is_testimonial"))
            if s.get("language_spoken") != p.get("language_spoken"):
                p["language_spoken"] = "Mixed"
        else:
            joined.append(s)
    return joined + others


def class_pieces(duration):
    """Start times: long classes are heard in ~20 minute pieces, so the whole class gets equal attention."""
    return [0.0] if duration <= 25 * 60 else [float(x) for x in range(0, int(duration - OVERLAP), PIECE - OVERLAP)]


class PartsMissing(RuntimeError):
    """Gemini was too busy to hear some pieces of the class; the pieces it did hear are kept for the next try."""


def find_segments(video: Path, duration: float, request: str = "", heard: dict = None, accept_missing: bool = True):
    """heard: pieces already heard on an earlier try (piece number -> its parts); new pieces are added to it, so
    a retry only listens to what is missing. accept_missing=False: raise PartsMissing instead of judging a class
    that was only partly heard."""
    from google import genai
    from google.genai import types

    audio = extract_audio(video, video.with_suffix(".mp3"))
    pauses = silences(audio)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    smin, smax = SHORT or (CFG["short_min_seconds"], CFG["short_max_seconds"])
    limits = dict(short_min=smin, short_max=smax,
                  long_min=CFG["long_min_seconds"], long_max=CFG["long_max_seconds"])
    model = os.environ.get("GEMINI_MODEL") or CFG["gemini_model"]
    starts = class_pieces(duration)
    found, failed = [], 0
    heard = {} if heard is None else heard
    for n, off in enumerate(starts, 1):
        if str(n) in heard:
            found += [dict(seg) for seg in heard[str(n)]]
            log(f"Part {n}/{len(starts)} was already heard on an earlier try")
            continue
        length = duration if len(starts) == 1 else min(PIECE, duration - off)
        chunk = audio.with_name(f"piece_{n}.mp3")
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", str(off), "-t", str(length),
                        "-i", str(audio), "-c", "copy", str(chunk)], check=True)
        log(f"Gemini listening to part {n}/{len(starts)} ({off / 60:.0f}-{(off + length) / 60:.0f} min)")
        f = client.files.upload(file=str(chunk))
        for _ in range(60):
            f = client.files.get(name=f.name)
            if f.state and f.state.name == "ACTIVE":
                break
            _wait(5)
        if request:
            prompt = REQUEST_PROMPT.format(request=request.replace('"', "'"), **limits)
        else:
            per = CFG["max_segments_per_video"] if len(starts) == 1 else 3
            prompt = PROMPT.format(max_n=per, **limits) + LEARNED
        if len(starts) > 1:
            prompt += (f"\nNOTE: this audio is piece {n} of {len(starts)} of a longer class. Give timestamps from "
                       f"the start of THIS audio piece. If nothing in this piece fits, return an empty list.")
        resp = None
        models = [x for x in dict.fromkeys([model] + CFG.get("gemini_fallback_models", [])) if x not in DEAD]
        out_of_quota = set()
        for attempt in range(5):
            usable = [x for x in models if x not in DEAD and x not in out_of_quota]
            if not usable:
                break
            m = usable[attempt // 2 % len(usable)]  # busy twice: let the next free model listen
            try:
                resp = client.models.generate_content(
                    model=m, contents=[f, prompt],
                    config=types.GenerateContentConfig(response_mime_type="application/json",
                                                       response_schema=Result, temperature=0.2))
                break
            except Exception as e:
                msg = str(e)
                log(f"Gemini error ({m}, try {attempt + 1}): {msg[:160]}")
                if "404" in msg[:40] or "NOT_FOUND" in msg[:60]:
                    DEAD.add(m)  # model retired: never try it again
                    continue
                if "RESOURCE_EXHAUSTED" in msg[:80]:
                    out_of_quota.add(m)  # free daily limit for this model: try the next model now
                    continue
                _wait(45 * (attempt + 1))  # busy (503): wait and retry
        if resp is None and models and all(x in DEAD or x in out_of_quota for x in models):
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass
            chunk.unlink(missing_ok=True)
            raise RuntimeError("Gemini daily free limit reached on every model")
        try:
            client.files.delete(name=f.name)
        except Exception:
            pass
        chunk.unlink(missing_ok=True)
        if resp is None:
            failed += 1
            log(f"  part {n} skipped: Gemini did not answer")
            continue
        segs = json.loads(resp.text).get("segments", [])
        for seg in segs:
            seg["_st"] = to_seconds(seg["start"]) + off
            seg["_en"] = min(to_seconds(seg["end"]) + off, off + length)
        heard[str(n)] = [dict(seg) for seg in segs]
        found += segs
        if n < len(starts):
            _wait(30)  # free tier: stay under the tokens-per-minute limit
    if failed == len(starts) and accept_missing:
        raise RuntimeError("Gemini did not answer (busy or daily free limit reached)")
    if failed:
        log(f"  {failed} of {len(starts)} parts could not be heard this time")
        if not accept_missing:
            raise PartsMissing(f"{failed} of {len(starts)} parts not heard yet")

    found = join_stretches(found)
    out = []
    for s in found:
        kind = "long" if s["kind"].lower().startswith("l") else "short"
        st, en = snap(s.pop("_st"), min(s.pop("_en"), duration), pauses)
        lo, hi = CFG[f"{kind}_min_seconds"], CFG[f"{kind}_max_seconds"]
        length = en - st
        testi = bool(s.get("is_testimonial"))
        min_len = 8 if testi else lo * 0.75
        min_q = 4 if testi else CFG["min_quality_score"]
        if (not request and s["quality_score"] < min_q) or length < min_len or st < 0:
            log(f"  skipped: {kind} {fmt(st)}-{fmt(en)} score {s['quality_score']}")
            continue
        if length > hi:
            en = st + hi
        s["start"], s["end"] = fmt(st), fmt(en)
        out.append({**s, "kind": kind, "start_s": round(st, 2), "end_s": round(en, 2)})
    # the same moment found twice (pieces overlap): keep the better one; then keep the best N
    out.sort(key=lambda x: -x["quality_score"])
    best = []
    for s in out:
        if all(min(s["end_s"], b["end_s"]) - max(s["start_s"], b["start_s"]) < 0.5 * (s["end_s"] - s["start_s"])
               or s["kind"] != b["kind"] for b in best):
            best.append(s)
    testis = [x for x in best if x.get("is_testimonial")]
    others = [x for x in best if not x.get("is_testimonial")]
    limit = (6 if testis else 2) if request else CFG["max_segments_per_video"]
    if request:
        keep = (testis + others)[:limit]
    else:  # every testimonial is kept, on top of the best other parts
        keep = testis[:8] + others[:limit]
    out = sorted(keep, key=lambda x: x["start_s"])
    out = verify_segments(client, model, audio, out, requested=bool(request), video=video)
    log(f"Gemini found {len(out)} good parts")
    for s in out:
        log(f"  [{s['kind']}] {s['start']}-{s['end']} ({s['language_spoken']}, {s['quality_score']}/10) {s['seo_title']}")
    return out


VERIFY_PROMPT = """You are checking ONE clip cut from a class of HELAL'S English Centre before it is posted.
The attached audio is exactly this clip. Listen to ALL of it carefully (Bangla, English or mixed).
The texts written for it:
{seg}

1. Is this part really good for the audience (Bangladeshi expatriates learning spoken English) and does it make
   sense on its own? Social proof (real students speaking in a live class, friendly corrections, laughter,
   testimonials) is good. Silence, admin talk, connection problems, unclear audio are not.
2. Is every text 100% true to what is actually said and happens? Check especially: is English really spoken
   when the text says so, is it really a student speaking, are names/numbers/countries really said.
   Never use the word "ভাই". Phone numbers stay out of the description.
3. STUDENT NAME: the attached pictures are frames from this clip (online class screen). The name label on the
   speaking student's video tile is the true spelling. student_name = that name EXACTLY as written on screen
   (same letters; write it in Bangla letters only when used inside Bangla text, as a faithful transliteration).
   If the label is not readable or you are not sure who the featured student is, student_name = "" and REMOVE
   every name from the texts. Any name in the texts that does not match the on-screen name must be fixed or removed.
Return:
- keep: false if the clip is not worth posting or makes no sense alone
- after listening, quality_score: 1-10, be strict. 9-10 = a stranger scrolling Facebook would stop and watch to the end (real joy or
  laughter, a shy student finding courage, clear progress, two minutes or more of really good English in one go);
  7-8 = a clear, interesting or useful moment with real life in it (a student speaking well, a friendly or funny
  correction that works, a sentence people need at work); 5-6 = correct but ordinary practice, like many other
  clips; 1-4 = dull, unclear, or only makes sense inside the class. Only 7 and more is posted, so most classes
  give one to three clips, and a weak class gives none
- what_is_said_bn: accurate 1-3 Bangla sentences
- overlay_title_bn, hook_bn, thumb_text_bn, seo_title, description_bn: the corrected text (repeat the same text if it is already
  correct; keep the same length limits, SEO style and honesty rules)
- problem_bn: one short Bangla sentence about what you corrected, or "" if nothing
- thumb_text_bn and hook_bn: Bangla, attractive hook lines built from what the student really says. Polishing is
  fine, but fix them if they claim anything the student did not really say or mean.
- is_testimonial: true only if a student really praises, thanks or recommends the centre/teacher/class here.
  Such a clip is very valuable: keep it (keep=true) unless the praise is not real or cannot be heard.
- student_name: see rule 3.
- cut_out: be STRICT. The teacher wants only polished, beautiful moments; anything awkward must go (jump cuts):
  * silences or pauses longer than ~1 s, long "umm / aaa" hesitation, waiting for an answer
  * the student stumbling, getting stuck, unable to say the sentence, broken sentences that are then restarted
    (keep only the good, complete attempt), wrong answers that are not part of a nice correction
  * Bangla words or sentences the student slips into while the clip is about speaking English
    (the teacher's short Bangla explanation may stay if it is the point of the clip)
  * "hello, can you hear me", connection problems, noise, coughing, off-topic or admin talk, boring waiting
  Give seconds from the START of this audio (start_s, end_s). Cut whole pauses / words / sentences, never in the
  middle of a word or of a good answer, and keep the conversation understandable.
  For a long English stretch: keep ALL of the student's real speaking, only remove the bad bits between.
  Empty list only if the clip is truly clean from start to end.
"""


class Cut(BaseModel):
    start_s: float
    end_s: float


class Verify(BaseModel):
    cut_out: List[Cut]
    student_name: str
    is_testimonial: bool
    keep: bool
    quality_score: int
    what_is_said_bn: str
    overlay_title_bn: str
    hook_bn: str
    thumb_text_bn: str
    seo_title: str
    description_bn: str
    problem_bn: str


MAX_CUT = 0.6  # at most 60% of a clip may be cut away; more than that means the clip itself is weak


def min_len(seg):
    return 12 if seg.get("kind") == "short" else 40


def pause_cuts(seg, pauses, longer=1.0, leave=0.3):
    """Every silence longer than ~1 s inside the clip is shortened to a natural 0.6 s gap (absolute seconds)."""
    st, en = seg["start_s"], seg["end_s"]
    return [[a + leave, b - leave] for a, b in pauses
            if b - a > longer and a >= st + 0.5 and b <= en - 0.5]


def merge_cuts(seg, cuts):
    st, en = seg["start_s"], seg["end_s"]
    out = []
    for a, b in sorted(cuts):
        a, b = max(a, st + 0.3), min(b, en - 0.3)  # never cut the very first / last moment
        if b - a < 0.4:
            continue
        if out and a <= out[-1][1] + 0.3:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 2), round(b, 2)] for a, b in out]


def cut_ok(seg, cuts):
    total = seg["end_s"] - seg["start_s"]
    removed = sum(b - a for a, b in cuts)
    return removed <= MAX_CUT * total and total - removed >= min_len(seg)


def clean_cuts(seg, raw, pauses=()):
    """Gemini's cut list (seconds from clip start) + long silences -> safe absolute [start, end] pairs.
    Returns None when so much is weak that the clip should not be posted."""
    st = seg["start_s"]
    ai = [[st + float(c.get("start_s", 0)), st + float(c.get("end_s", 0))] for c in raw]
    ai = [c for c in ai if c[1] - c[0] >= 0.4]
    quiet = pause_cuts(seg, pauses)
    both = merge_cuts(seg, ai + quiet)
    if cut_ok(seg, both):
        return both
    return None


def joined_to_source(seg, t):
    """A time in the joined (already cut) clip -> the time in the source video."""
    from render import keep_ranges
    for a, b in keep_ranges(seg["start_s"], seg["end_s"], seg.get("cuts")):
        if t <= b - a:
            return a + t
        t -= b - a
    return seg["end_s"]


FINAL_PROMPT = """You are the strict final checker for a class clip of HELAL'S English Centre. The attached audio is the
clip AFTER editing. The teacher wants zero awkward moments in it. Listen to all of it and list anything still not
polished: pauses over ~1 s, hesitation, the student stumbling / stuck / restarting a sentence, Bangla slipping in
while the student is speaking English, connection problems, noise, off-topic talk.
Return clean=true only if nothing awkward is left. remaining: seconds from the START of this audio (start_s, end_s)
of each awkward bit (whole words/sentences/pauses only). Clip context: {what}
"""


class Final(BaseModel):
    clean: bool
    remaining: List[Cut]


def final_check(client, audio: Path, seg):
    """Re-listen to the clip as it will really look after the cuts; cut what is still awkward.
    Returns False if the clip cannot be made clean."""
    from google.genai import types
    from render import keep_ranges
    parts = keep_ranges(seg["start_s"], seg["end_s"], seg.get("cuts"))
    joined = audio.with_name("final_check.mp3")
    filt = "".join(f"[0:a]atrim={a:.2f}:{b:.2f},asetpts=PTS-STARTPTS[a{i}];" for i, (a, b) in enumerate(parts))
    filt += "".join(f"[a{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[out]"
    try:
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio),
                        "-filter_complex", filt, "-map", "[out]", "-b:a", "32k", str(joined)], check=True)
        data = joined.read_bytes()
    finally:
        joined.unlink(missing_ok=True)
    models = CFG.get("proofread_models") or [CFG["gemini_model"]]
    for m in [x for x in dict.fromkeys(models + [CFG["gemini_model"]]) if x not in DEAD]:
        try:
            resp = client.models.generate_content(
                model=m, contents=[types.Part.from_bytes(data=data, mime_type="audio/mp3"),
                                   FINAL_PROMPT.format(what=seg.get("what_is_said_bn", ""))],
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Final, temperature=0.1))
            f = json.loads(resp.text)
            break
        except Exception as e:
            if "NOT_FOUND" in str(e)[:80]:
                DEAD.add(m)
            log(f"  final check with {m} failed: {str(e)[:120]}")
    else:
        return True  # could not check: keep the clip as it is
    extra = [[joined_to_source(seg, float(c["start_s"])), joined_to_source(seg, float(c["end_s"]))]
             for c in f.get("remaining") or [] if float(c["end_s"]) - float(c["start_s"]) >= 0.4]
    if f.get("clean") or not extra:
        return True
    both = merge_cuts(seg, (seg.get("cuts") or []) + extra)
    if not cut_ok(seg, both):
        return False
    seg["cuts"] = both
    log(f"  final check cut {len(extra)} more awkward bits")
    return True


def frames(video: Path, seg, out_dir: Path, n=3):
    """A few small pictures from the clip so Gemini can read the students' name labels."""
    pics = []
    for k in range(n):
        t = seg["start_s"] + (seg["end_s"] - seg["start_s"]) * (k + 1) / (n + 1)
        f = out_dir / f"frame_{k}.jpg"
        r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                            "-frames:v", "1", "-vf", "scale=1280:-2", "-q:v", "4", str(f)])
        if r.returncode == 0 and f.exists():
            pics.append(f.read_bytes())
            f.unlink()
    return pics


def _verify_call(client, model, contents):
    """Main model first; when it is out of quota or busy, the other free models listen instead."""
    from google.genai import types
    last = None
    for m in [x for x in dict.fromkeys([model] + CFG.get("gemini_fallback_models", [])) if x not in DEAD]:
        try:
            return client.models.generate_content(
                model=m, contents=contents,
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Verify, temperature=0.1))
        except Exception as e:
            last = e
            if "NOT_FOUND" in str(e)[:80]:
                DEAD.add(m)
            elif "RESOURCE_EXHAUSTED" not in str(e)[:80] and "UNAVAILABLE" not in str(e)[:80]:
                raise
    raise last


def verify_segments(client, model, audio: Path, segs, requested=False, video: Path = None):
    """Second pass: Gemini re-listens to each clip alone and corrects or drops it."""
    from google.genai import types
    keep = []
    pauses = silences(audio)
    for i, s in enumerate(segs):
        part = audio.with_name(f"verify_{i}.mp3")
        try:
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", str(s["start_s"]),
                            "-to", str(s["end_s"]), "-i", str(audio), "-c", "copy", str(part)], check=True)
            texts = {k: s.get(k) for k in ("kind", "language_spoken", "speaker", "student_name", "what_is_said_bn",
                                           "overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn")}
            resp = _verify_call(client, model, [types.Part.from_bytes(data=part.read_bytes(), mime_type="audio/mp3")]
                + [types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in (frames(video, s, audio.parent) if video else [])]
                + [VERIFY_PROMPT.format(seg=json.dumps(texts, ensure_ascii=False, indent=1))])
            v = json.loads(resp.text)
        except Exception as e:
            log(f"  verify failed for part {i + 1} ({e}); keeping first answer")
            keep.append(s)
            continue
        finally:
            part.unlink(missing_ok=True)
        testi = s.get("is_testimonial") and v.get("is_testimonial", True)
        min_q = 4 if testi else CFG["min_quality_score"]
        if not requested and (not v["keep"] or v["quality_score"] < min_q):
            log(f"  dropped after re-listening: {s['start']}-{s['end']} ({v['quality_score']}/10)")
            continue
        for k in ("what_is_said_bn", "overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn"):
            if v.get(k):
                s[k] = v[k]
        s["quality_score"] = v["quality_score"]
        s["is_testimonial"] = bool(testi)
        s["student_name"] = (v.get("student_name") or "").strip()
        cuts = clean_cuts(s, v.get("cut_out") or [], pauses)
        if cuts is None:
            if testi or requested:  # still worth showing: cut at least the long silences
                cuts = merge_cuts(s, pause_cuts(s, pauses))
                cuts = cuts if cut_ok(s, cuts) else []
            else:
                log(f"  dropped: too many weak bits inside {s['start']}-{s['end']}")
                continue
        s["cuts"] = cuts
        try:
            if not final_check(client, audio, s) and not (testi or requested):
                log(f"  dropped: still not clean after editing {s['start']}-{s['end']}")
                continue
        except Exception as e:
            log(f"  final check failed ({e}); keeping the edit as it is")
        if s["cuts"]:
            log(f"  {len(s['cuts'])} weak bits cut out ({sum(b - a for a, b in s['cuts']):.0f} s)")
        if v.get("problem_bn"):
            log(f"  corrected part {i + 1}: {v['problem_bn']}")
        keep.append(s)
        _wait(4)  # stay inside free-tier rate limits
    return keep


EDIT_PROMPT = """You help the teacher of HELAL'S English Centre fix a video clip that was cut from a class recording.
Current clip (JSON):
{seg}

The teacher wrote this change request (usually Bangla, maybe voice-typed with mistakes):
"{instruction}"

Return JSON with ONLY what must change:
- start_shift_s: seconds to move the START (negative = start earlier, positive = later). 0 if unchanged.
- end_shift_s: seconds to move the END (positive = end later). 0 if unchanged.
- kind: "short" or "long" if the teacher wants the type changed, else "".
- overlay_title_bn, hook_bn, thumb_text_bn (thumbnail words), seo_title, description_bn: new text if the teacher asked to change it (use the teacher's
  wording when given; keep the same honesty and SEO rules: true to the content, never the word "ভাই"), else "".
- tags: new full tag list if asked, else [].
- reply_bn: one short Bangla sentence telling the teacher what you changed.
If the request is vague like "আরেকটু আগে থেকে", use about 5-10 seconds.
"""


class Edit(BaseModel):
    start_shift_s: float
    end_shift_s: float
    kind: str
    overlay_title_bn: str
    hook_bn: str
    thumb_text_bn: str
    seo_title: str
    description_bn: str
    tags: List[str]
    reply_bn: str


def parse_edit(seg: dict, instruction: str) -> dict:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    keep = {k: seg.get(k) for k in ("kind", "start", "end", "language_spoken", "what_is_said_bn",
                                    "overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn", "tags")}
    prompt = EDIT_PROMPT.format(seg=json.dumps(keep, ensure_ascii=False, indent=1), instruction=instruction)
    model = os.environ.get("GEMINI_MODEL") or CFG["gemini_model"]
    resp = client.models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json",
                                           response_schema=Edit, temperature=0.2))
    return json.loads(resp.text)


# ---------- proofreading (spelling / grammar) before anything reaches Telegram ----------
PROOF_PROMPT = """You are a careful professional proofreader for HELAL'S English Centre (Bangla + English).
These texts will be shown on a video and posted on YouTube/Facebook:
{seg}

1. Fix EVERY spelling, grammar and punctuation mistake in Bangla and English: wrong Bangla spelling (ি/ী, ু/ূ,
   ন/ণ, স/শ/ষ, conjuncts, হসন্ত), wrong English spelling or grammar, extra/missing spaces, broken words,
   mixed-up scripts, double punctuation. Use standard Bangla (Bangla Academy) spelling.
2. The centre's name is ALWAYS spelled exactly: in Bangla text "হেলাল'স ইংলিশ সেন্টার" (e.g. "হেলাল'স ইংলিশ
   সেন্টারের ক্লাস"), in English text "HELAL'S English Centre". Replace any other spelling (হেলালস ইংলিশ সেন্টার, Helals English Center...).
   Do NOT change the meaning, facts, names or tone. Do not make texts longer. Keep "{brand}" exactly.
   Never use the word "ভাই". No phone numbers in the description.
3. tags and hashtags: fix spelling only, keep the same items (hashtags keep their # and have no spaces).
4. Also write for a SECOND Facebook page (same facts, honest, same style, different wording so the two posts
   do not look copied): title_alt_bn (a different natural title, same length) and caption_alt_bn
   (the description reworded, different first sentence).
Return the corrected fields, plus changes_bn: a very short Bangla list of what you fixed, or "" if nothing.
"""


class Proof(BaseModel):
    thumb_text_bn: str
    overlay_title_bn: str
    hook_bn: str
    seo_title: str
    description_bn: str
    tags: List[str]
    hashtags: List[str]
    title_alt_bn: str
    caption_alt_bn: str
    changes_bn: str


def proofread(seg: dict) -> str:
    """Corrects the texts of one clip in place. Uses the light models so the main quota is kept for
    listening. Returns a short Bangla note of what was fixed ("" if nothing or if it could not run)."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    fields = ("overlay_title_bn", "hook_bn", "thumb_text_bn", "seo_title", "description_bn", "tags", "hashtags")
    texts = {k: seg.get(k) for k in fields}
    prompt = PROOF_PROMPT.format(seg=json.dumps(texts, ensure_ascii=False, indent=1), brand="HELAL'S English Centre")
    models = CFG.get("proofread_models") or [CFG["gemini_model"]]
    for m in [x for x in dict.fromkeys(models + [CFG["gemini_model"]]) if x not in DEAD]:
        try:
            resp = client.models.generate_content(
                model=m, contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Proof, temperature=0.1))
            p = json.loads(resp.text)
        except Exception as e:
            if "NOT_FOUND" in str(e)[:80]:
                DEAD.add(m)
            log(f"  proofread with {m} failed: {str(e)[:120]}")
            continue
        for k in fields:
            v = p.get(k)
            if v and (not isinstance(v, list) or len(v) >= len(seg.get(k) or []) - 2):
                seg[k] = v
        seg["hashtags"] = [h if h.startswith("#") else "#" + h for h in (h.replace(" ", "") for h in seg["hashtags"])]
        for k in ("title_alt_bn", "caption_alt_bn"):
            if p.get(k):
                seg[k] = p[k]
        seg["proofread"] = True
        note = (p.get("changes_bn") or "").strip()
        if note:
            log(f"  proofread fixed: {note[:150]}")
        return note
    seg["proofread"] = False
    return ""


# ---------- final review of the FINISHED clip (what the teacher and the audience will really see) ----------
REVIEW_PROMPT = """You are the senior video editor of HELAL'S English Centre (spoken English for Bangladeshi expatriates).
Watch and listen to this FINISHED clip exactly as the audience will see it. The first {hook} seconds show a title
overlay and the last seconds may show an end card; judge the class content.
Clip info: {info}

1. Understand it: what is happening, what is the clip's purpose and main theme, what does the audience get from it,
   and how will Bangladeshi expatriates react: will it make them interested in joining the centre?
2. Find EVERY moment that looks or sounds bad and should be cut so the clip feels polished and professional:
   - the student getting stuck, long hesitation, "umm/aaa", stammering, restarting the same sentence
   - silences or waiting over ~1 s, noises, coughing, connection problems, "can you hear me"
   - if the clip is about speaking ENGLISH: any Bangla the student slips into in the middle
     (the teacher's short Bangla explanation may stay only if it is clearly part of the lesson)
   - if the clip is a Bangla explanation/practice: awkward, off-topic or unclear bits
   - anything embarrassing or boring that would make viewers scroll away
   Give each as seconds in THIS video (start_s, end_s). Whole words/sentences/pauses only; never cut a good answer
   in half; the result must still make sense. Do not list anything inside the first {hook} seconds.
Return:
- purpose_bn: 1 short Bangla sentence: what this clip shows and why it is good for the audience
- audience_reaction_bn: 1 short Bangla sentence: how viewers will likely feel
- interest_score: 1-10, how much this clip would make viewers interested in the centre
- cut: the list of bad moments ([] if none)
- verdict: "good" (nothing to cut), "fix" (good after the cuts) or "drop" (not worth posting even after cuts)
"""


class Review(BaseModel):
    purpose_bn: str
    audience_reaction_bn: str
    interest_score: int
    cut: List[Cut]
    verdict: str


def review_clip(clip: Path, seg):
    """Gemini watches the finished clip. Returns the Review dict, or None if no model could do it."""
    from google import genai
    from google.genai import types
    small = clip.with_name(clip.stem + "_review.mp4")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(clip), "-vf",
                    "scale='if(gt(iw,ih),640,-2)':'if(gt(iw,ih),-2,640)',fps=2", "-c:v", "libx264", "-preset",
                    "veryfast", "-crf", "30", "-c:a", "aac", "-b:a", "48k", "-ac", "1", str(small)], check=True)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    info = json.dumps({k: seg.get(k) for k in ("kind", "language_spoken", "speaker", "what_is_said_bn",
                                               "overlay_title_bn", "is_testimonial")}, ensure_ascii=False)
    prompt = REVIEW_PROMPT.format(hook=int(CFG.get("hook_seconds", 3)), info=info) + LEARNED
    f = None
    try:
        f = client.files.upload(file=str(small))
        for _ in range(60):
            f = client.files.get(name=f.name)
            if f.state and f.state.name == "ACTIVE":
                break
            _wait(5)
        models = CFG.get("review_models") or [CFG["gemini_model"]] + CFG.get("gemini_fallback_models", [])
        for m in [x for x in dict.fromkeys(models) if x not in DEAD]:
            for attempt in range(2):
                try:
                    resp = client.models.generate_content(
                        model=m, contents=[f, prompt],
                        config=types.GenerateContentConfig(response_mime_type="application/json",
                                                           response_schema=Review, temperature=0.1))
                    return json.loads(resp.text)
                except Exception as e:
                    msg = str(e)[:120]
                    log(f"  final review with {m} failed: {msg}")
                    if "NOT_FOUND" in msg:
                        DEAD.add(m)
                        break
                    if "RESOURCE_EXHAUSTED" in msg:
                        break
                    _wait(30)
        return None
    finally:
        small.unlink(missing_ok=True)
        if f is not None:
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass


def review_cuts(seg, review):
    """Review times are in the finished clip -> absolute source times, merged with the existing cuts.
    Returns the new cut list, or None if that would cut away too much."""
    hook = float(CFG.get("hook_seconds", 3))
    extra = []
    for c in review.get("cut") or []:
        a, b = max(float(c["start_s"]), hook), float(c["end_s"])
        if b - a >= 0.4:
            extra.append([joined_to_source(seg, a), joined_to_source(seg, b)])
    if not extra:
        return seg.get("cuts") or []
    both = merge_cuts(seg, (seg.get("cuts") or []) + extra)
    return both if cut_ok(seg, both) else None
