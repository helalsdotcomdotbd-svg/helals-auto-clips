"""Gemini for the teacher's own talking videos: exact Bangla transcript per speech piece, then an editor's plan
(what to cut, the hook, captions with gold key words, pop-up cards, texts for posting)."""
import json, os
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel

from common import CFG, log

AUDIENCE = """HELAL'S English Centre is a Bangladeshi spoken-English school. Founder and teacher: হেলাল উদ্দিন.
Audience: Bangladeshi expatriates (প্রবাসী) in the Middle East, Malaysia, Singapore, Europe and people planning to go
abroad; they watch on mobile (YouTube Shorts, Facebook Reels, Instagram, TikTok) and want simple spoken English
for work and daily life. The teacher records himself on his iPhone, speaking to the camera in Bangla
(sometimes with English sentences). Sometimes the topic is Islamic (e.g. Quran recitation classes)."""


STUDENT_AUDIENCE = """HELAL'S English Centre is a Bangladeshi spoken-English school (founder and teacher: হেলাল উদ্দিন).
Audience: Bangladeshi expatriates (প্রবাসী) in the Middle East, Malaysia, Singapore, Europe and people planning to go
abroad; they watch on mobile (YouTube Shorts, Facebook Reels, Instagram, TikTok) and want simple spoken English.
This video is NOT the teacher: it is one of the centre's STUDENTS, who recorded themself on their own phone while
speaking or practising English (1-3 minutes) and sent it to the centre on WhatsApp. The student agreed that it may
be posted. The centre posts the best ones as honest social proof: a real student speaking English."""


class Piece(BaseModel):
    i: int
    text: str
    kind: str  # speech / filler / noise


class Transcript(BaseModel):
    pieces: List[Piece]


TRANSCRIBE = AUDIENCE + """

You get the teacher's speech cut into numbered pieces (in order). Each piece's audio follows its label.
For EVERY piece write exactly what he says:
- Bangla words in Bangla script, the way Bangladeshis write them (loan words like ইংলিশ, ক্লাস in Bangla script).
- A full English sentence or phrase that he says in English (e.g. when teaching a sentence): English letters.
- Islamic phrases in their usual Bangla spelling (আসসালামু আলাইকুম, ইনশাআল্লাহ, কুরআন, তিলাওয়াত).
- Write fillers too ("আ", "উম", "এ") so the editor can cut them.
kind: "speech" (real words), "filler" (only আ/উম/hesitation sounds) or "noise" (no speech).
Return one entry per piece, using the piece numbers given. Never skip a piece, never merge pieces."""


STUDENT_TRANSCRIBE = STUDENT_AUDIENCE + """

You get the student's speech cut into numbered pieces (in order). Each piece's audio follows its label.
For EVERY piece write exactly what the student says:
- English words and sentences in English letters, EXACTLY as said: keep their own grammar and word choice, never
  correct or improve their English (the captions must match the voice).
- Bangla words (if any) in Bangla script, the way Bangladeshis write them.
- Write fillers too ("uh", "um", "আ", "এ") so the editor can cut them.
kind: "speech" (real words), "filler" (only uh/um/hesitation sounds) or "noise" (no speech).
Return one entry per piece, using the piece numbers given. Never skip a piece, never merge pieces."""


class Hook(BaseModel):
    first: int
    last: int
    text_bn: str
    key_word_bn: str


class Caption(BaseModel):
    i: int
    text: str


class Popup(BaseModel):
    i: int
    until: int
    style: str
    text: str
    sub_bn: str
    gold: bool


class Highlight(BaseModel):
    first: int
    last: int
    hook_first: int
    hook_last: int
    hook_text_bn: str
    seo_title: str
    description_bn: str


class Plan(BaseModel):
    topic_bn: str
    is_islamic: bool
    what_is_said_bn: str
    quality_score: int
    drop: List[int]
    hook: Hook
    intro_title_bn: str
    intro_sub_bn: str
    captions: List[Caption]
    popups: List[Popup]
    end_title_bn: str
    end_sub_bn: str
    seo_title: str
    title_alt_bn: str
    description_bn: str
    caption_alt_bn: str
    tags: List[str]
    hashtags: List[str]
    thumb_text_bn: str
    thumb_text_alt_bn: str
    quote_bn: str
    highlights: List[Highlight]


class StudentPlan(Plan):
    student_name_en: str
    student_name_bn: str


STUDENT_PLAN = STUDENT_AUDIENCE + """

You are the senior video editor and social-media growth expert of the centre. Below is the full transcript of the
student's video, as numbered speech pieces with their times in seconds (start-end) and kind.
{pieces}

Make the editing plan. The centre's STANDING RULES (never break them):
- First truly understand what the student says in the whole video. Everything you write must be 100% true to it.
- Remove everything weak: fillers (uh, um, আ), long hesitations, stumbles, false starts and restarts (when a sentence
  is said again, keep only the best/last complete version), repeated words, Bangla slips inside English talk
  ("সরি", "আবার বলি"), off-topic bits, coughs, "is it recording?" remarks. Keep complete sentences, a natural flow
  and the student's real level: never cut so much that it looks fake. Put those piece numbers in "drop".
- hook: the student's single most impressive, confident English line, 3-5 seconds long (one piece or a few
  consecutive pieces; first..last; total time 3-6 s). It is shown first, with big Bangla text text_bn (max 30
  characters, Bangla, attractive and TRUE about this student, e.g. "দেখুন কত সুন্দর ইংলিশ বলছেন!"; never a claim
  nobody made, e.g. no "৩ মাসে" unless the student says it). key_word_bn = the one word of text_bn shown in gold.
- intro_title_bn (max 20 chars, e.g. "আমাদের শিক্ষার্থী") and intro_sub_bn (max 26 chars, e.g. "ইংলিশে কথা বলছেন").
- captions: for EVERY kept piece (not in drop), the caption text = exactly what the student says there, without
  fillers. English stays English, word for word, with the student's own grammar (never corrected). Mark 1-2 key
  words per caption with *stars* (shown in gold).
- popups: 2-5 short cards at the top, at piece "i" until piece "until": style "english" = a good English sentence
  the student really says (text in English as said, sub_bn = its Bangla meaning); style "check" = a short TRUE Bangla
  point with a tick (max 18 chars, e.g. "আত্মবিশ্বাস নিয়ে", gold true for the best one); style "badge" only if needed
  (text max 22 chars, sub_bn small label). Never cover the whole video with cards.
- end_title_bn / end_sub_bn: the WhatsApp end screen, e.g. "আপনিও এভাবে ইংলিশ বলুন" / "আজই WhatsApp করুন".
- is_islamic: always false. quote_bn: always "". highlights: always [].
- student_name_en / student_name_bn: the student's name ONLY if the student clearly says it in the video
  ("My name is ..."); first name only, English letters / Bangla script. Otherwise "" for both.
- Never guess the student's gender: write শিক্ষার্থী (not ছাত্র/ছাত্রী), never "ভাই"/"আপু". Respectful "আপনি".
- quality_score 1-10: how clear, confident and impressive the English is for the audience.
- Posting texts, all Bangla, simple, no emojis, no fake urgency, no claims not in the video, phone numbers/links are
  added automatically. Make clear it is a real student of হেলাল'স ইংলিশ সেন্টার speaking/practising English:
  seo_title (max 70 chars, phrases people really search, e.g. ইংলিশে কথা বলা, স্পোকেন ইংলিশ), title_alt_bn
  (different wording for the second Facebook page), description_bn (2-4 lines), caption_alt_bn (different wording,
  2-3 lines), tags (8-15 Bangla + English/Banglish search tags), hashtags (3-5, no spaces), thumb_text_bn (max 24
  chars), thumb_text_alt_bn (a different max-24-char text).
- The centre's name is always exactly "হেলাল'স ইংলিশ সেন্টার" in Bangla text, "HELAL'S English Centre" in English.
"""


PLAN = AUDIENCE + """

You are the senior video editor and social-media growth expert of the centre. Below is the full transcript of one
of the teacher's own videos, as numbered speech pieces with their times in seconds (start-end) and kind.
{pieces}

Make the editing plan. The teacher's STANDING RULES (never break them):
- First truly understand what he says in the whole video. Everything you write must be 100% true to his words.
- Remove everything weak: fillers (আ, উম), stumbles, false starts and restarts (when he says a sentence again, keep
  only the best/last complete version), repeated words, mistakes, off-topic bits, coughs, "cut"/"আবার" remarks.
  Keep the meaning complete and the flow natural. Put those piece numbers in "drop".
- hook: the single most attention-grabbing TRUE line from his own words, 3-5 seconds long (one piece or a few
  consecutive pieces; first..last; their total time must be 3-6 s). It is shown first, before the brand intro, with
  big Bangla text text_bn (max 30 characters, Bangla, attractive, his real meaning, no claim he did not make).
  key_word_bn = the one word of text_bn shown in gold.
- intro_title_bn (max 20 chars) and intro_sub_bn (max 26 chars): the brand intro card (e.g. "গুরুত্বপূর্ণ আপডেট" /
  "কুরআন তিলাওয়াত ক্লাস"), true to the topic.
- captions: for EVERY kept piece (not in drop), the caption text = what he says there, cleaned (no fillers), correct
  Bangla spelling. Mark 1-2 key words per caption with *stars* (shown in gold), e.g. "এখন থেকে *ইংলিশ শেখার* আপডেট".
- popups: 3-8 short text cards that pop up at the top while he speaks, at the piece "i" until piece "until":
  style "check" = a short Bangla point with a tick (max 18 chars; gold true for the most important one),
  style "english" = an English sentence he says or teaches (text in English, sub_bn = its Bangla meaning),
  style "badge" = an announcement (text max 22 chars, sub_bn = small label like "শীঘ্রই আসছে").
  Use only things he really says. Never cover the whole video with cards.
- end_title_bn / end_sub_bn: the WhatsApp end screen lines (e.g. "নতুন ব্যাচে ভর্তি চলছে" / "আজই WhatsApp করুন",
  or for an announcement its topic + "শীঘ্রই শুরু হচ্ছে, ইনশাআল্লাহ").
- is_islamic: true if the topic is Islamic (Quran, tilawat, Ramadan, dua...). Then a soft vocal-only nasheed is added.
- quality_score 1-10: how useful/engaging this is for the audience.
- Posting texts, all Bangla, simple, respectful "আপনি", never the word "ভাই", no emojis, no fake urgency, no
  claims he did not make, phone numbers/links are added automatically:
  seo_title (max 70 chars, main search phrase first, phrases people really search), title_alt_bn (different wording
  for the second Facebook page), description_bn (2-4 lines), caption_alt_bn (different wording, 2-3 lines),
  tags (8-15 Bangla + English/Banglish search tags), hashtags (3-5, no spaces), thumb_text_bn (max 24 chars,
  big thumbnail text), thumb_text_alt_bn (a different max-24-char thumbnail text for an A/B test),
  quote_bn: one strong sentence of his (his real words, lightly cleaned, max 120 chars) for a quote image post.
- highlights: the teacher does not shoot often, so one video must fill several posting days. If the kept video is
  longer than 100 seconds, make 2-3 extra stand-alone Shorts of 30-75 s (different parts, no big overlap) from the
  best parts (first..last piece, each must make sense alone) with their own hook (hook_first..hook_last inside that part,
  3-5 s) and hook_text_bn, seo_title, description_bn. Otherwise [].
- The centre's name is always exactly "হেলাল'স ইংলিশ সেন্টার" in Bangla text, "HELAL'S English Centre" in English.
"""


def _client():
    from google import genai
    from google.genai import types
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))


def _generate(contents, schema, temperature=0.2):
    """Ask Gemini; on "busy" wait and retry, on a model's free limit try the next model, then the next key."""
    from google.genai import types
    import analyze
    keys = [os.environ["GEMINI_API_KEY"]] + [k for k in os.environ.get("GEMINI_ALL_KEYS", "").split(",")
                                             if k and k != os.environ["GEMINI_API_KEY"]]
    models = [m for m in dict.fromkeys([CFG["gemini_model"]] + CFG.get("gemini_fallback_models", []))
              if m not in analyze.DEAD]
    for key in keys:
        os.environ["GEMINI_API_KEY"] = key
        client = _client()
        quota, busy = set(), 0
        while True:
            usable = [m for m in models if m not in analyze.DEAD and m not in quota]
            if not usable or busy >= 5:
                break
            m = usable[busy % len(usable)]
            try:
                r = client.models.generate_content(
                    model=m, contents=contents,
                    config=types.GenerateContentConfig(response_mime_type="application/json",
                                                       response_schema=schema, temperature=temperature))
                return json.loads(r.text)
            except Exception as e:
                msg = str(e)
                log(f"  Gemini ({m}) error: {msg[:150]}")
                if "NOT_FOUND" in msg[:80] or "404" in msg[:40]:
                    analyze.DEAD.add(m)
                elif "RESOURCE_EXHAUSTED" in msg[:80]:
                    quota.add(m)
                else:
                    busy += 1
                    analyze._wait(20 * busy)
    os.environ["GEMINI_API_KEY"] = keys[0]
    raise RuntimeError("Gemini busy or free limit reached")


def transcribe(chunks, paths: List[Path], student=False):
    """{i: {"text", "kind"}} for every speech piece (pieces sent as separate audio parts, so times are exact)."""
    from google.genai import types
    out = {}
    batch = 150  # one request for a normal video (free Gemini allows only a few requests a day)
    for b in range(0, len(paths), batch):
        contents = [STUDENT_TRANSCRIBE if student else TRANSCRIBE]
        for i in range(b, min(len(paths), b + batch)):
            s, e = chunks[i]
            contents.append(f"Piece {i} ({e - s:.1f} s):")
            contents.append(types.Part.from_bytes(data=paths[i].read_bytes(), mime_type="audio/mp3"))
        log(f"  Gemini listening to pieces {b}-{min(len(paths), b + batch) - 1}")
        r = _generate(contents, Transcript, 0.1)
        for p in r.get("pieces", []):
            if b <= p["i"] < b + batch:
                out[p["i"]] = {"text": p["text"].strip(), "kind": p.get("kind", "speech")}
    return out


def make_plan(chunks, words, learned="", student=False):
    lines = [f'{i}. [{s:.2f}-{e:.2f}] ({words.get(i, {}).get("kind", "?")}) {words.get(i, {}).get("text", "")}'
             for i, (s, e) in enumerate(chunks)]
    prompt = (STUDENT_PLAN if student else PLAN).format(pieces="\n".join(lines)) + (learned or "")
    plan = _generate(prompt, StudentPlan if student else Plan, 0.3)
    if student:  # no nasheed, no quote card, no extra Shorts for a student's short phone video
        plan.update({"is_islamic": False, "quote_bn": "", "highlights": []})
    n = len(chunks)
    plan["drop"] = sorted({i for i in plan.get("drop", []) if 0 <= i < n}
                          | {i for i, w in words.items() if w.get("kind") in ("noise", "filler")})
    return plan


class TalkEdit(BaseModel):
    hook_text_bn: str
    hook_first: int
    hook_last: int
    intro_title_bn: str
    intro_sub_bn: str
    end_title_bn: str
    end_sub_bn: str
    seo_title: str
    description_bn: str
    thumb_text_bn: str
    music: str  # "on", "off" or ""
    blur: str  # "on", "off" or ""
    drop_more: List[int]
    keep_again: List[int]
    caption_fixes: List[Caption]
    reply_bn: str


EDIT = AUDIENCE + """

The teacher asked to change one of his edited videos. His instruction (Bangla, maybe voice-typed):
"{text}"

Current plan (hook, intro, end texts, titles) and the transcript pieces (number, times, caption; DROPPED pieces are
cut out of the video):
{plan}
{pieces}

Return only what must change; leave a field "" (or -1 / []) to keep it:
hook_text_bn / hook_first / hook_last (new hook text or other hook pieces), intro_title_bn, intro_sub_bn,
end_title_bn, end_sub_bn, seo_title, description_bn, thumb_text_bn, music ("on"/"off" for the nasheed),
blur ("on"/"off" background blur), drop_more (piece numbers to cut out), keep_again (dropped pieces to put back),
caption_fixes (piece number + corrected caption text with *gold* key words),
reply_bn: one short Bangla line telling him what you changed.
Everything stays 100% true to his words. Never the word "ভাই"."""


def parse_edit(seg, text):
    t = seg["talk"]
    dropped = set(t["plan"].get("drop", []))
    caps = {c["i"]: c["text"] for c in t["plan"].get("captions", [])}
    pieces = "\n".join(f'{i}. [{s:.1f}-{e:.1f}]{" DROPPED" if i in dropped else ""} {caps.get(i) or t["words"].get(str(i), {}).get("text", "")}'
                       for i, (s, e) in enumerate(t["chunks"]))
    plan = {k: t["plan"].get(k) for k in ("hook", "intro_title_bn", "intro_sub_bn", "end_title_bn", "end_sub_bn",
                                          "is_islamic")}
    plan.update({k: seg.get(k) for k in ("seo_title", "thumb_text_bn")})
    prompt = EDIT.format(text=text.replace('"', "'"), plan=json.dumps(plan, ensure_ascii=False), pieces=pieces)
    if seg.get("student_video"):
        prompt += ("\nNOTE: this video is NOT the teacher speaking: it is a STUDENT's own phone video. Keep the "
                   "student's English exactly as said (never correct it), never guess their gender (শিক্ষার্থী), "
                   "and keep music off.")
    return _generate(prompt, TalkEdit, 0.2)


class NewHook(BaseModel):
    hook_text_bn: str
    seo_title: str
    title_alt_bn: str
    description_bn: str
    thumb_text_bn: str


REHOOK = AUDIENCE + """

This video of ours did very well {age} days ago and will be posted once more, with a NEW opening hook and new
titles so returning viewers see something fresh and new viewers stop scrolling.
What happens in it: {what}
Old hook: {hook}
Old title: {title}
{lessons}
Write a different, attention-grabbing hook_text_bn (max 30 chars, Bangla, 100% true to the content), a new
seo_title (max 70 chars), title_alt_bn, description_bn (2-3 lines) and thumb_text_bn (max 24 chars).
Respectful "আপনি", never "ভাই", no emojis, no claims that are not in the video."""


def new_hook(seg, age_days, lessons=""):
    return _generate(REHOOK.format(age=int(age_days), what=seg.get("what_is_said_bn", ""),
                                   hook=seg.get("hook_bn", ""), title=seg.get("seo_title", ""),
                                   lessons=lessons), NewHook, 0.6)


class ProofCaps(BaseModel):
    captions: List[Caption]
    popups: List[Popup]
    hook_text_bn: str
    intro_title_bn: str
    intro_sub_bn: str
    end_title_bn: str
    end_sub_bn: str


PROOF = """You are a strict Bangla proofreader for on-screen video text of HELAL'S English Centre (Bangladesh).
Fix every spelling mistake, wrong word (speech-to-text errors), grammar and punctuation in the texts below, using
standard Bangladeshi Bangla spelling (e.g. কুরআন, তিলাওয়াত, ইনশাআল্লাহ, আসসালামু আলাইকুম, ইংলিশ, প্রবাসী).
Keep the meaning exactly; do not add or remove ideas; keep *stars* around the same key words; keep English sentences
in correct English. The centre's name in Bangla is exactly "হেলাল'স ইংলিশ সেন্টার". Never the word "ভাই".
Return every item (same i / until / style / gold values), corrected.
{texts}"""

STUDENT_PROOF = """
IMPORTANT: this is a STUDENT's video. English in the captions and in "english" pop-ups is the student's own speech:
copy it unchanged (never correct their English grammar or words, it must match the voice). Fix only Bangla text.
Never guess the student's gender (use শিক্ষার্থী)."""


def proofread_plan(plan, student=False):
    """Second, separate check of every on-screen word (the teacher saw wrong words in an earlier video)."""
    texts = {"captions": plan.get("captions", []), "popups": plan.get("popups", []),
             "hook_text_bn": (plan.get("hook") or {}).get("text_bn", ""),
             **{k: plan.get(k, "") for k in ("intro_title_bn", "intro_sub_bn", "end_title_bn", "end_sub_bn")}}
    try:
        prompt = PROOF.format(texts=json.dumps(texts, ensure_ascii=False))
        if student:
            prompt += STUDENT_PROOF
        r = _generate(prompt, ProofCaps, 0.1)
    except Exception as e:
        log(f"  on-screen proofread failed: {e}")
        return plan
    old = {c["i"] for c in plan.get("captions", [])}
    caps = [c for c in r.get("captions", []) if c.get("i") in old and c.get("text")]
    if len(caps) >= 0.9 * len(old):
        plan["captions"] = caps
    if len(r.get("popups", [])) == len(plan.get("popups", [])):
        plan["popups"] = r["popups"]
    if r.get("hook_text_bn"):
        plan.setdefault("hook", {})["text_bn"] = r["hook_text_bn"]
    for k in ("intro_title_bn", "intro_sub_bn", "end_title_bn", "end_sub_bn"):
        if r.get(k):
            plan[k] = r[k]
    return plan
