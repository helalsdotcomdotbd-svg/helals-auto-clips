"""Learn from our own audience, every day.

Once a day (in the light --check step, no video work):
 1. Read the numbers of every posted clip: YouTube (views, likes, comments, how much of the video people
    watched, new subscribers) and both Facebook pages (plays, how long people watched, reactions).
 2. Gemini compares the clips: what works, what does not, where we are weak, what to change.
 3. A short Bangla report goes to the teacher on Telegram.
 4. The lessons go back into the pipeline: analyze.py uses them when it picks and titles new clips and
    the final review uses them when it judges a finished clip; Shorts length follows the data; the next
    post from the queue is the one the data says will do best.
The honesty rules always win over the lessons: data can change WHICH true moment we show and HOW we say
it, never make us say something that was not said.

python insights.py --probe   -> only print what access we have (used by the "Analytics check" workflow)
python insights.py --dry     -> make today's report from the real numbers and only print it
"""
import datetime as dt
import html
import json
import os
import sys
import time

import requests

from common import CFG, log

BD = dt.timezone(dt.timedelta(hours=6))
BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
FB_API = "https://graph.facebook.com/v21.0"
TRACK_DAYS = 45          # keep reading numbers of clips posted in the last 45 days
REPORT_HOUR_BD = 10      # the daily report goes out with the first run after 10 AM Bangladesh time


# ---------- logins ----------
LOGIN_FILE = "analytics_login.json"  # in Drive "HELAL Auto Clips", written by tools/youtube_analytics_login.py


def analytics_creds(drive=None):
    """A Google login that may read YouTube numbers. If the teacher gave the extra read-only permission
    (tools/youtube_analytics_login.py saves that login in Drive), use it; else the normal upload login.
    No fixed scopes are asked for: the token gets whatever the teacher allowed. (Asking for a scope that was
    not allowed would break the login.)"""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    token = os.environ["GOOGLE_REFRESH_TOKEN"]
    if drive is not None:
        try:
            _, saved = drive.read_state(LOGIN_FILE)
            token = saved.get("GOOGLE_REFRESH_TOKEN") or token
        except Exception as e:
            log(f"insights: analytics login file not readable: {e}")
    creds = Credentials(token=None, refresh_token=token,
                        client_id=os.environ["GOOGLE_CLIENT_ID"],
                        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token")
    creds.refresh(Request())
    return creds


def granted_scopes(creds):
    try:
        r = requests.get("https://oauth2.googleapis.com/tokeninfo",
                         params={"access_token": creds.token}, timeout=30)
        return r.json().get("scope", "").split()
    except Exception:
        return []


# ---------- YouTube ----------
def yt_id(link):
    return link.rstrip("/").split("/")[-1].split("?")[0]


def youtube_numbers(creds, ids):
    """{video_id: {...}} from the YouTube Data API (views/likes/comments) and the YouTube Analytics API
    (average % watched, average seconds watched, shares, new subscribers). Missing access -> fewer keys."""
    from googleapiclient.discovery import build
    out, problems = {i: {} for i in ids}, []
    if not ids:
        return out, problems
    try:
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        for i in range(0, len(ids), 50):
            r = yt.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
            for it in r.get("items", []):
                st = it.get("statistics", {})
                out[it["id"]].update(views=int(st.get("viewCount", 0)), likes=int(st.get("likeCount", 0)),
                                     comments=int(st.get("commentCount", 0)))
    except Exception as e:
        problems.append(f"youtube_data: {str(e)[-300:]}")
    try:
        ya = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
        start = (dt.date.today() - dt.timedelta(days=TRACK_DAYS + 10)).isoformat()
        end = dt.date.today().isoformat()
        metrics = "views,averageViewDuration,averageViewPercentage,shares,subscribersGained,estimatedMinutesWatched"
        for i in range(0, len(ids), 50):
            r = ya.reports().query(ids="channel==MINE", startDate=start, endDate=end, metrics=metrics,
                                   dimensions="video", filters="video==" + ",".join(ids[i:i + 50]),
                                   maxResults=50).execute()
            cols = [h["name"] for h in r.get("columnHeaders", [])]
            for row in r.get("rows", []) or []:
                d = dict(zip(cols, row))
                v = out.setdefault(d["video"], {})
                v.update(avg_pct=round(float(d.get("averageViewPercentage", 0)), 1),
                         avg_sec=round(float(d.get("averageViewDuration", 0)), 1),
                         shares=int(d.get("shares", 0)), subs=int(d.get("subscribersGained", 0)),
                         minutes=round(float(d.get("estimatedMinutesWatched", 0)), 1))
                v.setdefault("views", int(d.get("views", 0)))
    except Exception as e:
        problems.append(f"youtube_analytics: {str(e)[-300:]}")
    return out, problems


# ---------- Facebook ----------
_FB_VIEW_KEYS = ("blue_reels_play_count", "fb_reels_total_plays", "post_video_views", "total_video_views",
                 "total_video_plays", "post_video_plays", "views")


def _num(v):
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, dict):  # e.g. reactions by type
        return sum(x for x in v.values() if isinstance(x, (int, float)))
    try:
        return float(v)
    except Exception:
        return None


def facebook_numbers(token, video_id):
    """Whatever Facebook tells about one video/reel: plays, average seconds watched, reactions/comments/shares.
    Facebook keeps renaming its metrics, so all metrics it returns are read and the known names picked."""
    raw, curve = {}, None
    r = requests.get(f"{FB_API}/{video_id}/video_insights", params={"access_token": token}, timeout=60)
    for m in (r.json().get("data") or []) if r.ok else []:
        vals = m.get("values") or [{}]
        if "retention_graph" in m.get("name", "") and isinstance(vals[-1].get("value"), dict):
            # share of viewers still watching at 41 points through the video (0 = start, 40 = end)
            g = vals[-1]["value"]
            curve = [round(100 * float(g[k])) for k in sorted(g, key=lambda x: int(x))]
            continue
        val = _num(vals[-1].get("value"))
        if val is not None:
            raw[m.get("name", "")] = val
    out = {}
    for k in _FB_VIEW_KEYS:
        if raw.get(k):
            out["views"] = int(raw[k])
            break
    else:
        cand = [v for k, v in raw.items() if ("view" in k or "play" in k) and "time" not in k and "unique" not in k]
        if cand:
            out["views"] = int(max(cand))
    for k, v in raw.items():
        if "avg_time_watched" in k:
            out["avg_sec"] = round(v / 1000, 1)  # Facebook gives milliseconds
        if "social_actions" in k or k in ("post_video_likes_by_reaction_type",):
            out["engage"] = int(out.get("engage", 0) + v)
        if "followers" in k:
            out["follows"] = int(v)
    try:
        r = requests.get(f"{FB_API}/{video_id}", params={
            "fields": "comments.summary(true).limit(0),likes.summary(true).limit(0)", "access_token": token},
            timeout=60)
        if r.ok:
            j = r.json()
            out["comments"] = int(j.get("comments", {}).get("summary", {}).get("total_count", 0))
            out["likes"] = int(j.get("likes", {}).get("summary", {}).get("total_count", 0))
    except Exception:
        pass
    if curve and len(curve) > 2:
        out["curve"] = curve
    out["_raw"] = sorted(raw)
    return out


def keep_points(fb, length):
    """From the Facebook watch curves (weighted by views): % of viewers still watching right after the
    opening hook, at 10 s, at half and at the end. This shows exactly WHERE people leave."""
    curves = [(f.get("views", 0) or 1, f["curve"]) for f in fb if f.get("curve")]
    if not curves or not length:
        return None
    w = sum(v for v, _ in curves)

    def at(sec):
        out = 0.0
        for v, c in curves:
            i = min(len(c) - 1, max(0, round(sec / length * (len(c) - 1))))
            out += v * c[i]
        return round(out / w)
    hook = float(CFG.get("hook_seconds", 3))
    return {"after_hook_%ds" % (hook + 2): at(hook + 2), "at_10s": at(10) if length > 12 else None,
            "at_half": at(length / 2), "at_end": at(length)}


# ---------- collecting ----------
def clip_seconds(seg):
    try:
        from render import keep_ranges
        return round(sum(b - a for a, b in keep_ranges(seg["start_s"], seg["end_s"], seg.get("cuts"))), 1)
    except Exception:
        return round(float(seg.get("end_s", 0)) - float(seg.get("start_s", 0)), 1)


def collect(state, drive=None):
    """Read the newest numbers of every clip posted in the last TRACK_DAYS days into state["stats"]."""
    import publish as pub
    pub.FB_STATE = state
    stats = state.setdefault("stats", {})
    now = time.time()
    posted = {cid: c for cid, c in state["clips"].items()
              if c["status"] == "posted" and now - c.get("posted_at", now) < TRACK_DAYS * 86400}
    problems = []
    ids = {}
    for cid, c in posted.items():
        if c.get("links", {}).get("YouTube"):
            ids[yt_id(c["links"]["YouTube"])] = cid
    try:
        yt, probs = youtube_numbers(analytics_creds(drive), list(ids))
        problems += probs
    except Exception as e:
        yt = {}
        problems.append(f"google_login: {str(e)[:200]}")
    pages = pub.page_ids()
    for cid, c in posted.items():
        s = stats.setdefault(cid, {})
        s["at"] = now
        y = yt.get(yt_id(c.get("links", {}).get("YouTube", "x")), {})
        if y:
            s["yt"] = y
        fb = []
        for name, link in c.get("links", {}).items():
            if not name.startswith("Facebook"):
                continue
            idx = 0 if name == "Facebook" else int(name.split()[-1]) - 1
            if idx >= len(pages):
                continue
            try:
                f = facebook_numbers(pub.page_token(state, pages[idx]), yt_id(link))
                f.pop("_raw", None)
                fb.append(f)
            except Exception as e:
                problems.append(f"facebook: {str(e)[:150]}")
        if fb:
            s["fb"] = fb
        for name, (mid, page) in (c.get("ig_media") or {}).items():
            try:
                n = pub.instagram_numbers(mid, page)
                if n:
                    s["ig"] = n
            except Exception as e:
                problems.append(f"instagram: {str(e)[:150]}")
        total = total_views(s)
        hist = s.setdefault("hist", [])
        hist.append([round((now - c.get("posted_at", now)) / 3600), total])
        del hist[:-30]
    state["stats_problems"] = sorted(set(p.split(":")[0] for p in problems))
    for p in problems[:5]:
        log(f"insights: {p}")
    return posted


def total_views(s):
    return (s.get("yt", {}).get("views", 0) + sum(f.get("views", 0) for f in s.get("fb", []))
            + int(s.get("ig", {}).get("views", 0) or 0))


def views_at(s, hours):
    """Total views when the clip was about `hours` old (from the daily readings), so old and new clips
    are compared fairly. None if we have no reading that old yet."""
    older = [v for h, v in s.get("hist", []) if h >= hours]
    return older[0] if older else None


def table(state, posted):
    """One row per posted clip, for Gemini."""
    rows = []
    for cid, c in sorted(posted.items(), key=lambda x: x[1].get("posted_at", 0)):
        seg, s = c["seg"], state.get("stats", {}).get(cid, {})
        t = dt.datetime.fromtimestamp(c.get("posted_at", 0), BD)
        length = clip_seconds(seg)
        fb = s.get("fb", [])
        fb_avg = [f["avg_sec"] for f in fb if f.get("avg_sec")]
        rows.append({
            "id": cid, "posted_bd": t.strftime("%a %d %b %H:%M"), "age_days": round((time.time() - c.get("posted_at", 0)) / 86400, 1),
            "kind": seg.get("kind"), "seconds": length, "testimonial": bool(seg.get("is_testimonial")),
            "before_after": bool(seg.get("progress")), "language": seg.get("language_spoken"),
            "speaker": seg.get("speaker"), "what_happens": seg.get("what_is_said_bn", "")[:220],
            "hook": seg.get("hook_bn"), "overlay_title": seg.get("overlay_title_bn"), "title": seg.get("seo_title"),
            "thumb_text": seg.get("thumb_text_bn") if seg.get("kind") == "long" else None,
            "cuts": len(seg.get("cuts") or []), "our_score": seg.get("quality_score"),
            "review_interest": (seg.get("review") or {}).get("interest_score"),
            "requested_by_teacher": bool(c.get("requested")),
            "teacher_own_video": bool(seg.get("talking")) and not seg.get("student_video"),
            "student_phone_video": bool(seg.get("student_video")) or None, "highlight_of_own_video": bool(seg.get("highlight")),
            "topic": seg.get("topic_bn") or None, "islamic_with_nasheed": bool(seg.get("is_islamic")) or None,
            "repost_with_new_hook": bool(c.get("repost_of")), "urgent": bool(c.get("urgent")) or None,
            "platforms": sorted(c.get("links", {}).keys()), "instagram": s.get("ig") or None,
            "yt": s.get("yt", {}), "fb_pages": [{k: v for k, v in f.items() if k != "curve"} for f in fb],
            "fb_avg_watch_pct": round(100 * sum(fb_avg) / len(fb_avg) / length, 1) if fb_avg and length else None,
            "fb_still_watching_pct": keep_points(fb, length),
            "total_views": total_views(s), "views_at_48h": views_at(s, 48),
        })
    return rows


def per_day(r):
    """Fair views number: views at 48 h if we have it, else views per day of age (first week)."""
    if r.get("views_at_48h") is not None:
        return r["views_at_48h"] / 2
    return r["total_views"] / max(1.0, min(r["age_days"], 7))


def summary(rows):
    """Averages per group (short/long, praise/class, language, posting time, page), so Gemini (and the
    teacher) see real comparisons instead of guessing from a long list."""
    def avg(xs):
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / len(xs), 1) if xs else None

    def keep(r, k):
        return (r.get("fb_still_watching_pct") or {}).get(k)

    hook_key = "after_hook_%ds" % (float(CFG.get("hook_seconds", 3)) + 2)
    groups = {}
    for r in rows:
        if r["age_days"] < 1:
            continue
        keys = [f"kind={r['kind']}", f"testimonial={r['testimonial']}", f"language={r['language']}",
                f"posted_at={r['posted_bd'][-5:]}", f"{r['kind']}_seconds={'<=35' if r['seconds'] <= 35 else '36-60' if r['seconds'] <= 60 else '61-180' if r['seconds'] <= 180 else '>180'}"]
        for k in keys:
            groups.setdefault(k, []).append(r)
    out = {}
    for k, rs in sorted(groups.items()):
        out[k] = {"clips": len(rs), "views_per_day": avg(per_day(r) for r in rs),
                  "still_watching_after_hook_pct": avg(keep(r, hook_key) for r in rs),
                  "still_watching_at_end_pct": avg(keep(r, "at_end") for r in rs),
                  "fb_avg_seconds_watched": avg(avg(f.get("avg_sec") for f in r["fb_pages"]) for r in rs),
                  "likes": avg(sum(f.get("likes", 0) for f in r["fb_pages"]) + r["yt"].get("likes", 0) for r in rs)}
    pages = {}
    for r in rows:
        for i, f in enumerate(r["fb_pages"]):
            pages.setdefault(f"facebook_page_{i + 1}", []).append(f.get("views", 0))
    for k, v in pages.items():
        out[k] = {"clips": len(v), "avg_views": avg(v)}
    return out


# ---------- learning ----------
LEARN_PROMPT = """You are the growth analyst and senior video editor of HELAL'S English Centre: a Bangladeshi
spoken-English school. Our clips are REAL class recordings (social proof): students really speaking in a live
online class, teacher corrections, and student praise. Audience: Bangladeshi expatriates (প্রবাসী) on mobile,
YouTube + 2 Facebook pages. Goal: people watch, trust the centre, and message WhatsApp to join the free class.

There are also the TEACHER'S OWN VIDEOS (teacher_own_video true): the founder speaking to his iPhone camera
(announcements, tips, Islamic topics), edited with a hook from his own words, captions and cards. Judge them as
their own group too. Videos also go to Instagram Reels (instagram numbers) and TikTok when connected.

Here are ALL clips we posted recently with their numbers (yt = YouTube: views, likes, comments, avg_pct =
average % of the video watched, avg_sec = average seconds watched, shares, subs = new subscribers;
fb_pages = each Facebook page: views/plays, avg_sec watched, engage = reactions/shares, comments;
fb_still_watching_pct = % of Facebook viewers still watching just after the opening hook text, at 10 s, at half
and at the end: this shows exactly where people leave. Every clip opens with a {hook}-second big hook text).
Missing numbers mean the platform did not tell us yet (very new clips or no access) - do not treat them as 0.
{rows}

Averages per group (views_per_day is fair across old and new clips; base your comparisons on these numbers and
quote them in simple words):
{summary}

What we learned before (keep a lesson unless the new numbers clearly contradict it):
{previous}

Thumbnail A/B tests on YouTube (two thumbnail texts on the same video, views per hour while each was shown):
{ab}

Clips approved and waiting to be posted (choose the order):
{queue}

Think like a careful analyst: compare clips of the same kind (short vs long) and of similar age, look at WHY
some clips keep people watching (retention avg_pct / avg_sec) and get views, likes, comments, shares,
subscribers; and why others lose people in the first seconds. Look at: testimonial vs class practice, English vs
Bangla, length, hook wording, title wording, what happens in the clip, posting time, YouTube vs Facebook.
With few clips or little data, say so honestly and keep conclusions modest (confidence "low"). Never invent numbers.

Return JSON:
- confidence: "low", "medium" or "high"
- report_bn: 3-5 very short simple Bangla bullet lines for the teacher (non-technical; give real numbers in
  simple words, e.g. "ছাত্রের প্রশংসার ভিডিওগুলো গড়ে ২ গুণ বেশি দেখা হয়েছে"). What works, what does not.
- weakness_bn: 1-2 short Bangla lines: our biggest weakness right now, plainly.
- teacher_tips_bn: 0-2 short Bangla lines: something the teacher can do IN CLASS that would make better videos
  (e.g. ask the student to speak a bit longer, ask happy students to share their experience). [] if none.
- changes_bn: 1-3 short Bangla lines: what the editing system will now do differently.
- editor_rules: up to 8 short concrete English rules for the AI editor that picks, cuts and titles new clips,
  each based on these numbers (e.g. "Shorts that start with the student already speaking English keep viewers
  longer than ones that start with the teacher talking: start shorts on the student's first English sentence.").
  They must never ask for anything untrue: titles and hooks always stay 100% true to what is said.
- talk_rules: up to 6 short concrete English rules only for editing the TEACHER'S OWN videos (hook wording, how
  much to cut, captions, cards, length, titles, topics that work), based on these numbers; [] if no data yet.
- post_times_bd: the best 3 posting times (Bangladesh time "HH:MM") for this audience if the numbers clearly show
  it (compare posted_bd times), else [] (keep the current times).
- short_seconds_min, short_seconds_max: best Shorts length range by the data, within {smin}-{smax};
  give {smin} and {smax} if the data does not show a clear answer.
- queue_order: the ids of the waiting clips, best first (the one most likely to do well goes out first).
All Bangla: simple spoken Bangla, respectful, never the word "ভাই". The centre's name in Bangla is exactly
"হেলাল'স ইংলিশ সেন্টার".
"""


def learn(state, rows):
    from pydantic import BaseModel
    from typing import List
    from google import genai
    from google.genai import types

    class Learn(BaseModel):
        confidence: str
        report_bn: List[str]
        weakness_bn: List[str]
        teacher_tips_bn: List[str]
        changes_bn: List[str]
        editor_rules: List[str]
        talk_rules: List[str]
        post_times_bd: List[str]
        short_seconds_min: int
        short_seconds_max: int
        queue_order: List[str]

    waiting = sorted([(cid, c) for cid, c in state["clips"].items() if c["status"] == "approved"],
                     key=lambda x: x[1].get("approved_at", 0))
    q = [{"id": cid, "kind": c["seg"].get("kind"), "seconds": clip_seconds(c["seg"]),
          "testimonial": bool(c["seg"].get("is_testimonial")), "hook": c["seg"].get("hook_bn"),
          "title": c["seg"].get("seo_title"), "what_happens": c["seg"].get("what_is_said_bn", "")[:200]}
         for cid, c in waiting]
    prev = state.get("learnings", {})
    prompt = LEARN_PROMPT.format(
        rows=json.dumps(rows, ensure_ascii=False), summary=json.dumps(summary(rows), ensure_ascii=False, indent=0),
        queue=json.dumps(q, ensure_ascii=False) if q else "(none)",
        previous=json.dumps(prev.get("editor_rules", []), ensure_ascii=False) if prev else "(nothing yet)",
        smin=CFG["short_min_seconds"], smax=CFG["short_max_seconds"], hook=int(CFG.get("hook_seconds", 3)),
        ab=json.dumps(state.get("ab_results", [])[-10:], ensure_ascii=False) or "(none yet)")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    models = CFG.get("insight_models") or ["gemini-flash-latest", "gemini-flash-lite-latest"]
    for m in [x for x in models for _ in (0, 1)]:  # each model gets a second try (busy servers)
        try:
            resp = client.models.generate_content(
                model=m, contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Learn, temperature=0.2))
            out = json.loads(resp.text)
            lo, hi = CFG["short_min_seconds"], CFG["short_max_seconds"]
            a = min(max(int(out.get("short_seconds_min") or lo), lo), hi)
            b = min(max(int(out.get("short_seconds_max") or hi), lo), hi)
            if b - a < 15:  # never squeeze Shorts into a tiny window
                a, b = lo, hi
            out["short_seconds_min"], out["short_seconds_max"] = a, b
            ids = {cid for cid, _ in waiting}
            out["queue_order"] = [i for i in out.get("queue_order", []) if i in ids]
            out["editor_rules"] = [r.strip() for r in out.get("editor_rules", []) if r.strip()][:8]
            out["talk_rules"] = [r.strip() for r in out.get("talk_rules", []) if r.strip()][:6]
            import re as _re
            times = [t for t in out.get("post_times_bd", []) if _re.fullmatch(r"\d{2}:\d{2}", t or "")]
            out["post_times_bd"] = sorted(set(times))[:3] if len(set(times)) == 3 else []
            out["at"] = time.time()
            out["clips_seen"] = len(rows)
            return out
        except Exception as e:
            log(f"insights: learn with {m} failed: {str(e)[:150]}")
            time.sleep(20 if "503" in str(e) or "UNAVAILABLE" in str(e) else 2)
    return None


# ---------- used by the rest of the pipeline ----------
def editor_notes(state):
    """Text added to the editor prompts in analyze.py (empty until we have real lessons)."""
    rules = (state.get("learnings") or {}).get("editor_rules") or []
    if not rules:
        return ""
    return ("\nLESSONS FROM OUR OWN AUDIENCE NUMBERS (YouTube + Facebook analytics of our past clips). Use them "
            "when choosing parts, where to start and end, and how to word hooks and titles. The honesty rules "
            "above ALWAYS win: never say anything that is not really said or done in the part.\n"
            + "\n".join(f"- {r}" for r in rules) + "\n")


def short_limits(state):
    L = state.get("learnings") or {}
    if L.get("confidence") in ("medium", "high") and L.get("short_seconds_min"):
        return int(L["short_seconds_min"]), int(L["short_seconds_max"])
    return CFG["short_min_seconds"], CFG["short_max_seconds"]


JUDGE_PROMPT = """You choose which videos of HELAL'S English Centre deserve one of only 3 posting times a day.
Audience: Bangladeshi workers abroad (Middle East, Malaysia, Singapore) on Facebook, YouTube and Instagram.
Goal: they stop scrolling, enjoy it, comment or share, and start to trust the centre. The videos are real moments
from live classes. The teacher's rule: fewer videos, only the best ones.

How our posted videos did (views 48 hours after posting; many things besides the video itself also play a part):
{evidence}

Already judged before, as a yardstick (may be empty):
{anchors}

Judge each of these waiting videos from its description. score 1-10:
 9-10: a stranger would stop and watch to the end: a moving or joyful moment, laughter, a shy student finding
       courage, clear progress, warm praise, or minutes of really good English from a student
 7-8:  a clear, interesting point: a useful everyday sentence with a real exchange, a friendly funny correction
 5-6:  correct but ordinary practice, one of many like it
 1-4:  dull, confusing without the class, mostly drilling or grammar, or nothing happens
Be strict and use the whole scale: most ordinary class practice is 5 or 6, and at most a quarter should get 8 or
more. When several videos show nearly the same thing, only the best one keeps a high score. A long video needs a
stronger reason to be watched than a short one. Judge only what the description says; never assume more.
why_bn: the reason in one short simple Bangla sentence, without any person's name.

{clips}
"""


def judge_line(state):
    """Give every waiting clip that has none yet a score (c["line_score"]) for how much it deserves a posting time."""
    from pydantic import BaseModel
    from typing import List
    from google import genai
    from google.genai import types

    class Score(BaseModel):
        id: str
        score: int
        why_bn: str

    class Scores(BaseModel):
        scores: List[Score]

    def brief(cid, c):
        s = c["seg"]
        return {"id": cid, "kind": s.get("kind"), "seconds": clip_seconds(s), "praise": bool(s.get("is_testimonial")),
                "language": s.get("language_spoken"), "speaker": s.get("speaker"), "title": s.get("seo_title"),
                "hook": s.get("hook_bn"), "what_happens": (s.get("what_is_said_bn") or "")[:400]}

    def is_class(c):  # the teacher's own videos and students' phone videos have their own places in the line
        return not c["seg"].get("talking")

    todo = {cid: c for cid, c in state["clips"].items()
            if c["status"] == "approved" and is_class(c) and not c.get("line_score")}
    if not todo:
        return 0
    seen = [(views_at(state.get("stats", {}).get(cid, {}), 48), c) for cid, c in state["clips"].items()
            if c["status"] == "posted" and is_class(c)]
    seen = sorted([x for x in seen if x[0] is not None], key=lambda x: -x[0])
    ends = seen[:12] + seen[12:][-12:]
    evidence = [{"views_48h": v, "kind": c["seg"].get("kind"), "seconds": clip_seconds(c["seg"]),
                 "praise": bool(c["seg"].get("is_testimonial")), "title": c["seg"].get("seo_title")} for v, c in ends]
    judged = sorted([(cid, c) for cid, c in state["clips"].items() if c.get("line_score")],
                    key=lambda x: x[1].get("created", ""))[-15:]
    anchors = [{**brief(cid, c), "score": c["line_score"]} for cid, c in judged]
    prompt = JUDGE_PROMPT.format(evidence=json.dumps(evidence, ensure_ascii=False),
                                 anchors=json.dumps(anchors, ensure_ascii=False),
                                 clips=json.dumps([brief(cid, c) for cid, c in todo.items()], ensure_ascii=False))
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                          http_options=types.HttpOptions(api_version="v1beta", timeout=600000))
    for m in CFG.get("insight_models") or ["gemini-flash-latest", "gemini-flash-lite-latest"]:
        try:
            resp = client.models.generate_content(
                model=m, contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json",
                                                   response_schema=Scores, temperature=0.1))
            n = 0
            for x in json.loads(resp.text).get("scores", []):
                c = todo.get(x.get("id"))
                if c and 1 <= int(x.get("score") or 0) <= 10:
                    c["line_score"], c["line_why"] = int(x["score"]), (x.get("why_bn") or "")[:200]
                    n += 1
            log(f"insights: {n} of {len(todo)} waiting clips scored for the line ({m})")
            return n
        except Exception as e:
            log(f"insights: scoring the line with {m} failed: {str(e)[:150]}")
    return 0


def queue_rank(state):
    """{clip id: position} from the last lesson; clips not ranked keep their place after the ranked ones."""
    order = (state.get("learnings") or {}).get("queue_order") or []
    return {cid: n for n, cid in enumerate(order)}


# ---------- the daily Telegram report ----------
def _bn(x):
    return str(x).translate(BN_DIGITS)


def _short_title(c, n=55):
    t = c["seg"].get("seo_title", "")
    return html.escape(t if len(t) <= n else t[:n - 1] + "…")


def access_note(state):
    p = set(state.get("stats_problems", []))
    if "youtube_data" in p or "youtube_analytics" in p:
        return ("🔑 YouTube-এর পুরো হিসাব (কে কতক্ষণ দেখেছে) পড়ার অনুমতি এখনো নেই। Claude-কে বললে "
                "একবার অনুমতি নিয়ে দেবে, তারপর থেকে নিজে নিজে আসবে।")
    if "facebook" in p:
        return "🔑 Facebook-এর হিসাব পড়া যায়নি (চাবির অনুমতি কম)। Claude-কে জানান।"
    return ""


def daily(drive, state, send, save):
    """Once a day after 10 AM BD: read the numbers and learn (silently). Friday: a 3-line note on Telegram."""
    now = dt.datetime.now(BD)
    today = now.strftime("%Y-%m-%d")
    if now.hour < REPORT_HOUR_BD or state.get("insight_day") == today:
        return
    posted = collect(state, drive)
    state["insight_day"] = today
    if not posted:
        save(drive, state)
        return
    stats = state.setdefault("stats", {})
    # views in the last day = today's totals minus yesterday's
    totals = state.setdefault("insight_totals", {})
    yt_now = sum(stats.get(cid, {}).get("yt", {}).get("views", 0) for cid in posted)
    fb_now = sum(f.get("views", 0) for cid in posted for f in stats.get(cid, {}).get("fb", []))
    prev = totals.get("last") or {}
    totals["last"] = {"day": today, "yt": yt_now, "fb": fb_now}

    rows = table(state, posted)
    L = learn(state, rows) if len(rows) >= 3 else None
    if L:
        old = state.get("learnings") or {}
        state.setdefault("learning_log", []).append({"day": today, "rules": L["editor_rules"],
                                                    "confidence": L["confidence"]})
        del state["learning_log"][:-30]
        L["new_rules"] = [r for r in L["editor_rules"] if r not in (old.get("editor_rules") or [])]
        state["learnings"] = L
    if CFG.get("best_first"):
        judge_line(state)

    # The teacher's rule (2026-12-04): no daily report. Learning runs silently every day; Telegram gets only
    # a 3-line weekly note (Friday), plus a message when the teacher must do something.
    week = now.strftime("%G-W%V")
    if (now.weekday() == 4 or FORCE_WEEKLY) and state.get("insight_week") != week:
        send(weekly_note(state, posted, rows))
        state["insight_week"] = week
    note = access_note(state)
    if note and time.time() - state.get("access_note_at", 0) > 7 * 86400:
        send(note)
        state["access_note_at"] = time.time()
    save(drive, state)


FORCE_WEEKLY = False


def weekly_note(state, posted, rows):
    """At most 3 short lines: views this week, the best video, what the system changed."""
    week_ago = time.time() - 7 * 86400
    stats = state.get("stats", {})
    this_week = [cid for cid, c in posted.items() if c.get("posted_at", 0) >= week_ago]
    yt = sum(stats.get(cid, {}).get("yt", {}).get("views", 0) for cid in this_week)
    fb = sum(f.get("views", 0) for cid in this_week for f in stats.get(cid, {}).get("fb", []))
    lines = [f"📊 এই সপ্তাহের {_bn(len(this_week))}টি ভিডিও: YouTube-এ {_bn(yt)} বার, Facebook-এ {_bn(fb)} বার দেখা হয়েছে"]
    cand = [r for r in rows if r["id"] in this_week and r["age_days"] >= 1] or [r for r in rows if r["age_days"] >= 1]
    if cand:
        best = max(cand, key=per_day)
        lines.append(f"🏆 সেরা: {_short_title(posted[best['id']], 60)}")
    L = state.get("learnings") or {}
    change = (L.get("changes_bn") or [""])[0] if L.get("at", 0) > week_ago else ""
    lines.append(f"🔧 বদলেছি: {html.escape(change)}" if change else "🔧 এই সপ্তাহে বড় কোনো বদল দরকার হয়নি")
    return "\n".join(lines)


# ---------- probe ----------
def probe():
    from drive import Drive
    import publish as pub
    drive = Drive()
    _, state = drive.read_state()
    creds = analytics_creds(drive)
    print("Google scopes:", " ".join(s.rsplit("/", 1)[-1] for s in granted_scopes(creds)))
    posted = sorted([c for c in state.get("clips", {}).values() if c["status"] == "posted"],
                    key=lambda c: c.get("posted_at", 0))
    print("Posted clips:", len(posted))
    ids = [yt_id(c["links"]["YouTube"]) for c in posted if c.get("links", {}).get("YouTube")][-5:]
    yt, probs = youtube_numbers(creds, ids)
    print("YouTube sample:", json.dumps(yt)[:600])
    print("YouTube problems:", probs)
    tok = os.environ.get("FB_PAGE_TOKEN", "")
    try:
        r = requests.get(f"{FB_API}/me/permissions", params={"access_token": tok}, timeout=60)
        print("FB permissions:", [p["permission"] for p in r.json().get("data", []) if p.get("status") == "granted"],
              r.json().get("error", {}).get("message", ""))
    except Exception as e:
        print("FB permissions failed:", e)
    pub.FB_STATE = state
    pages = pub.page_ids()
    for c in posted[-3:]:
        for name, link in c.get("links", {}).items():
            if name.startswith("Facebook"):
                idx = 0 if name == "Facebook" else int(name.split()[-1]) - 1
                try:
                    tokp = pub.page_token(state, pages[idx])
                    r = requests.get(f"{FB_API}/{yt_id(link)}/video_insights", params={"access_token": tokp},
                                     timeout=60)
                    print(name, c["seg"]["kind"], "status", r.status_code,
                          "metrics:", [(m.get("name"), (m.get("values") or [{}])[-1].get("value"))
                                       for m in r.json().get("data", [])][:25],
                          r.json().get("error", {}).get("message", "")[:200])
                    print("   parsed:", facebook_numbers(tokp, yt_id(link)))
                except Exception as e:
                    print(name, "failed:", str(e)[:200])


def dry_run():
    """Make today's report from the real numbers but only PRINT it (nothing saved, nothing sent)."""
    global REPORT_HOUR_BD, FORCE_WEEKLY
    from drive import Drive
    drive = Drive()
    _, state = drive.read_state()
    from run import use_drive_gemini_key
    use_drive_gemini_key(drive)
    state.pop("insight_day", None)
    state.pop("insight_week", None)
    REPORT_HOUR_BD = 0
    FORCE_WEEKLY = True
    daily(drive, state, print, lambda d, s: None)
    print("LEARNINGS:", json.dumps(state.get("learnings"), ensure_ascii=False, indent=1))
    print("EDITOR NOTES:", editor_notes(state))
    print("SHORT LIMITS:", short_limits(state))


if __name__ == "__main__":
    if "--probe" in sys.argv:
        probe()
    if "--dry" in sys.argv:
        dry_run()
