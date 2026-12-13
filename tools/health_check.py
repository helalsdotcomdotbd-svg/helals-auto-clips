"""Read-only health check of the whole system (class clips + own videos): every login/API, the queue and
the inbox. Sends nothing, posts nothing, saves nothing. Prints a report for Claude to read."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests  # noqa: E402

from common import CFG, WORK  # noqa: E402

OUT = []


def say(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    OUT.append(line)


def check(name, fn):
    try:
        r = fn()
        say(f"OK   {name}: {r}")
    except Exception as e:
        say(f"FAIL {name}: {str(e)[:400]}")


def ago(ts):
    if not ts:
        return "never"
    return f"{(time.time() - ts) / 3600:.1f} h ago"


WORK.mkdir(parents=True, exist_ok=True)
drive = None


def drive_check():
    global drive
    from drive import Drive
    drive = Drive()
    about = drive.svc.about().get(fields="storageQuota,user(displayName)").execute()
    q = about["storageQuota"]
    used, lim = int(q.get("usage", 0)), int(q.get("limit", 0) or 0)
    return f"storage {used / 1e9:.1f} / {lim / 1e9:.1f} GB ({100 * used / max(lim, 1):.0f}%)"


check("Google Drive login", drive_check)

state = {}
if drive:
    for key in sorted(drive.ids):
        def lst(key=key):
            fs = drive.list(key)
            newest = max((f["createdTime"] for f in fs), default="-")
            return f"{len(fs)} files, newest {newest}: " + ", ".join(f["name"][:50] for f in fs[-6:])
        check(f"Drive folder {key} ({CFG.get(key)})", lst)

    def st():
        global state
        _, state = drive.read_state()
        return f"{len(state.get('clips', {}))} clips in state"
    check("bot_state.json", st)

    for name in ("gemini_key.json", "analytics_login.json", "tiktok_login.json", "laptop_kick.json"):
        def exists(name=name):
            fid, d = drive.read_state(name)
            return "present (keys: " + ", ".join(sorted(d)[:8]) + ")" if fid else "MISSING"
        check(f"Drive {name}", exists)

# ---------- queue / state ----------
if state:
    clips = state.get("clips", {})
    counts = {}
    for c in clips.values():
        counts[c.get("status")] = counts.get(c.get("status"), 0) + 1
    say("STATE clip counts:", counts)
    appr = [(cid, c) for cid, c in clips.items() if c.get("status") == "approved"]
    for cid, c in sorted(appr, key=lambda x: x[1].get("approved_at", 0)):
        s = c["seg"]
        say(f"  queued {cid} kind={s.get('kind')} talking={bool(s.get('talking'))} imported={bool(c.get('imported'))}"
            f" post_now={bool(s.get('post_now'))} now={bool(c.get('now'))} priority={bool(c.get('priority'))}"
            f" approved {ago(c.get('approved_at'))} title={s.get('title_bn', '')[:60]}")
    pend = [(cid, c) for cid, c in clips.items() if c.get("status") == "pending"]
    say(f"  waiting for teacher's button: {len(pend)}")
    posted = sorted((c.get("posted_at", 0), cid, c) for cid, c in clips.items() if c.get("status") == "posted")
    for t, cid, c in posted[-5:]:
        say(f"  posted {cid} {ago(t)} links={json.dumps(c.get('links', {}), ensure_ascii=False)[:300]}"
            f" errors={json.dumps(c.get('errors', ''), ensure_ascii=False)[:200]}")
    for k in ("last_slot", "gemini_wait_until", "talk_started", "last_check", "inbox_failures", "failed_sources"):
        if k in state:
            say(f"  state {k} = {json.dumps(state[k], ensure_ascii=False)[:300]}")
    al = state.get("alerts", {})
    recent = sorted(((v if isinstance(v, (int, float)) else 0), k) for k, v in al.items())[-10:]
    say("  recent alerts:", [(k, ago(v)) for v, k in recent])
    say("  state keys:", sorted(state)[:80])
    L = state.get("learnings") or {}
    say(f"  learnings confidence={L.get('confidence')} post_times_bd={L.get('post_times_bd')}")
    posted_all = sorted((c.get("posted_at", 0), cid, c) for cid, c in clips.items() if c.get("status") == "posted")
    for t, cid, c in posted_all[-14:]:
        say(f"  posted-at {time.strftime('%Y-%m-%d %H:%M', time.gmtime(t + 6 * 3600))} BD {cid} kind={c['seg'].get('kind')}"
            f" talking={bool(c['seg'].get('talking'))} errors={json.dumps(c.get('errors', ''), ensure_ascii=False)[:160]}")
    for cid, c in clips.items():
        if c["seg"].get("talking") and c.get("status") != "posted":
            say(f"  own video {cid} status={c.get('status')} title={c['seg'].get('title_bn', '')[:50]}")

# ---------- inbox videos: can ffmpeg read them? ----------
if drive:
    for key in ("drive_inbox", "drive_talk_inbox", "drive_urgent", "drive_ready"):
        if key not in drive.ids:
            continue
        for f in drive.list(key, video_only=True)[:6]:
            def probe(f=f):
                size = int(f.get("size", 0))
                if size > 600e6:
                    return f"{size / 1e6:.0f} MB (too big to probe here)"
                p = drive.download(f["id"], WORK / ("probe_" + f["id"] + Path(f["name"]).suffix))
                info = json.loads(subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries",
                     "format=duration,start_time,format_name:stream=codec_type,codec_name,width,height,"
                     "r_frame_rate,avg_frame_rate,duration,nb_frames,start_time,time_base",
                     "-of", "json", str(p)], capture_output=True, text=True, timeout=120).stdout or "{}")
                t0 = time.time()
                dec = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(p), "-f", "null", "-"],
                                     capture_output=True, text=True, timeout=900)
                p.unlink(missing_ok=True)
                return (f"{size / 1e6:.0f} MB {json.dumps(info)[:700]} | full decode {time.time() - t0:.0f}s"
                        f" rc={dec.returncode} {dec.stderr[-300:]}")
            check(f"probe {key}/{f['name'][:60]}", probe)

# ---------- Gemini ----------
def gemini_keys():
    keys = []
    if drive:
        try:
            _, k = drive.read_state("gemini_key.json")
            keys += [k.get("GEMINI_API_KEY", "")] + list(k.get("BACKUP_KEYS", []))
        except Exception:
            pass
    keys += os.environ.get("GEMINI_BACKUP_KEY", "").split(",") + [os.environ.get("GEMINI_API_KEY", "")]
    return list(dict.fromkeys(x.strip() for x in keys if x and x.strip()))


for i, key in enumerate(gemini_keys(), 1):
    for model in CFG.get("gemini_models", ["gemini-flash-latest"])[:1] + ["gemini-flash-lite-latest"]:
        def gem(key=key, model=model):
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              params={"key": key}, timeout=60,
                              json={"contents": [{"parts": [{"text": "Reply with the single word OK"}]}]})
            if not r.ok:
                raise RuntimeError(f"{r.status_code} {r.text[:250]}")
            return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()[:20]
        check(f"Gemini key {i} ...{key[-4:]} {model}", gem)

# ---------- YouTube ----------
def yt_upload_login():
    from googleapiclient.discovery import build
    from common import google_creds
    yt = build("youtube", "v3", credentials=google_creds(), cache_discovery=False)
    ch = yt.channels().list(part="snippet,statistics,status", mine=True).execute()["items"][0]
    return (f"{ch['snippet']['title']} subs={ch['statistics'].get('subscriberCount')} "
            f"videos={ch['statistics'].get('videoCount')} longUploads={ch['status'].get('longUploadsStatus')}")


check("YouTube upload login", yt_upload_login)


def yt_analytics():
    from googleapiclient.discovery import build
    from insights import analytics_creds
    creds = analytics_creds(drive)
    ya = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
    end = datetime.now(timezone.utc).date()
    r = ya.reports().query(ids="channel==MINE", startDate=str(end.replace(day=1)), endDate=str(end),
                           metrics="views,estimatedMinutesWatched").execute()
    return f"this month {r.get('rows')}"


check("YouTube Analytics login", yt_analytics)

# ---------- Facebook / Instagram ----------
FB = "https://graph.facebook.com/v21.0"
tok = os.environ.get("FB_PAGE_TOKEN", "")


def fb_token():
    r = requests.get(f"{FB}/debug_token", params={"input_token": tok, "access_token": tok}, timeout=60).json()
    d = r.get("data", r)
    exp = d.get("expires_at")
    return (f"valid={d.get('is_valid')} type={d.get('type')} expires="
            f"{'never' if not exp else datetime.fromtimestamp(exp, timezone.utc).date()} "
            f"scopes={d.get('scopes')}")


check("Facebook token", fb_token)

from publish import page_ids, page_token  # noqa: E402

for page in page_ids():
    def fbp(page=page):
        pt = page_token({}, page)
        r = requests.get(f"{FB}/{page}", params={"fields": "name,followers_count,fan_count,instagram_business_account",
                                                  "access_token": pt}, timeout=60).json()
        if "error" in r:
            raise RuntimeError(r["error"].get("message"))
        v = requests.get(f"{FB}/{page}/videos", params={"limit": 1, "fields": "created_time,title",
                                                         "access_token": pt}, timeout=60).json()
        last = (v.get("data") or [{}])[0].get("created_time", v.get("error", {}).get("message", "-"))
        ig = (r.get("instagram_business_account") or {}).get("id")
        return (f"{r.get('name')} followers={r.get('followers_count')} last video {last} "
                f"instagram={'linked ' + ig if ig else 'NOT linked'}")
    check(f"Facebook page {page}", fbp)

# ---------- Telegram + relay ----------
def tgcall(m):
    r = requests.get(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{m}", timeout=60).json()
    if not r.get("ok"):
        raise RuntimeError(r)
    return r["result"]


check("Telegram bot", lambda: "@" + tgcall("getMe")["username"])


def hook():
    w = tgcall("getWebhookInfo")
    err = w.get("last_error_message")
    return (f"url={w.get('url', '')[:60]} pending={w.get('pending_update_count')} "
            f"last_error={err} at {ago(w.get('last_error_date'))}" if err else
            f"url={w.get('url', '')[:60]} pending={w.get('pending_update_count')} no errors")


check("Telegram webhook", hook)


def relay():
    r = requests.get(CFG["relay_url"], timeout=30)
    return f"{r.status_code} {r.text[:200]}"


check("Button relay (Cloudflare)", relay)


def kick_ua():
    """The laptop's "start now" kick got 403: is it the key or Cloudflare refusing Python's default name?
    A wrong key is sent on purpose, so nothing starts: the worker answers "forbidden", Cloudflare a 1010 page."""
    import urllib.request, urllib.error
    out = []
    for ua in (None, "HELAL-laptop-uploader/1.0"):
        h = {"Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": "wrong"}
        if ua:
            h["User-Agent"] = ua
        req = urllib.request.Request(CFG["relay_url"] + "/tg", data=b'{"update_id":0}', headers=h, method="POST")
        try:
            r = urllib.request.urlopen(req, timeout=30)
            out.append(f"{ua or 'default'}: {r.status} {r.read()[:80]}")
        except urllib.error.HTTPError as e:
            out.append(f"{ua or 'default'}: {e.code} {e.read()[:120]}")
    return " | ".join(out)


check("Laptop kick through relay (wrong key on purpose)", kick_ua)

# ---------- TikTok ----------
if drive:
    def tt():
        fid, d = drive.read_state("tiktok_login.json")
        if not fid:
            return "not set up yet (no tiktok_login.json)"
        return "login file present (not refreshed here: refreshing would change the saved login)"
    check("TikTok", tt)

say("DONE")
