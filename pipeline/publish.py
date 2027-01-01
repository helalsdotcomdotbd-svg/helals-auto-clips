"""Publish one approved video to YouTube and the Facebook Page.
Short (vertical) -> YouTube Short + Facebook Reel. Long (landscape) -> normal YouTube video + Facebook video."""
import base64
import datetime
import json
import os
import urllib.parse
from pathlib import Path

import requests
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from common import CFG, google_creds, log

FB_API = "https://graph.facebook.com/v21.0"


LAST_YT = {"privacy": "", "thumb_error": ""}


def _seconds(video: Path) -> float:
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(video)], capture_output=True, text=True).stdout
        return float(out.strip() or 0)
    except Exception:
        return 0.0
THUMB = {"path": None}  # thumbnail for the long video being published


def youtube(video: Path, kind: str, title: str, description: str, tags):
    yt = build("youtube", "v3", credentials=google_creds(), cache_discovery=False)
    if kind == "short" and _seconds(video) <= 180 and "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": tags, "categoryId": "27", "defaultLanguage": "bn", "defaultAudioLanguage": "bn"},
        "status": {"privacyStatus": CFG.get("youtube_privacy", "public"), "selfDeclaredMadeForKids": False},
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), chunksize=16 * 1024 * 1024, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    LAST_YT["privacy"] = LAST_YT["thumb_error"] = ""
    if kind == "long" and THUMB.get("path"):
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(THUMB["path"]), mimetype="image/jpeg")).execute()
        except Exception as e:  # e.g. the channel is not phone-verified yet
            LAST_YT["thumb_error"] = str(e)[:300]
    try:  # unaudited Google projects get uploads locked to Private: find out, so the teacher can be told
        st = yt.videos().list(part="status", id=vid).execute()["items"][0]["status"]
        LAST_YT["privacy"] = st.get("privacyStatus", "")
    except Exception:
        pass
    return f"https://youtube.com/shorts/{vid}" if kind == "short" else f"https://youtu.be/{vid}"


def page_token(state: dict, page: str):
    """FB_PAGE_TOKEN is a long-lived user token (or a page token). A page token made from a
    long-lived user token never expires, so it is saved in the bot state and reused."""
    saved = state.setdefault("fb_page_tokens", {})
    for tok in (saved.get(page), os.environ.get("FB_PAGE_TOKEN")):
        if not tok:
            continue
        r = requests.get(f"{FB_API}/{page}", params={"fields": "access_token", "access_token": tok}, timeout=60)
        if r.ok and r.json().get("access_token"):
            saved[page] = r.json()["access_token"]
            return saved[page]
        r = requests.get(f"{FB_API}/me", params={"fields": "id", "access_token": tok}, timeout=60)
        if r.ok and r.json().get("id") == page:  # already this page's token
            saved[page] = tok
            return tok
    raise RuntimeError(f"Facebook token not valid for page {page}: make a new FB_PAGE_TOKEN")


def page_ids():
    ids = CFG.get("facebook_page_ids") or []
    if os.environ.get("FB_PAGE_ID"):
        ids = [i.strip() for i in os.environ["FB_PAGE_ID"].split(",") if i.strip()]
    return ids


FB_STATE = {}


def facebook(video: Path, kind: str, title: str, description: str, tags=None, page: str = "", publish_at: int = 0):
    """publish_at (unix time, 0 = now): Facebook publishes the post itself at that time."""
    token = page_token(FB_STATE, page)
    if kind == "short" and _seconds(video) > 90:  # Facebook Reels take at most 90 s: a longer vertical video
        kind, thumb_off = "long", True                  # goes as a normal page video (no landscape thumbnail)
    else:
        thumb_off = False
    if kind == "short":
        r = requests.post(f"{FB_API}/{page}/video_reels",
                          data={"upload_phase": "start", "access_token": token}, timeout=60)
        r.raise_for_status()
        video_id = r.json()["video_id"]
        with open(video, "rb") as f:
            r = requests.post(f"https://rupload.facebook.com/video-upload/v21.0/{video_id}",
                              headers={"Authorization": f"OAuth {token}", "offset": "0",
                                       "file_size": str(video.stat().st_size)}, data=f, timeout=900)
        r.raise_for_status()
        r = requests.post(f"{FB_API}/{page}/video_reels",
                          data={"upload_phase": "finish", "video_id": video_id,
                                "video_state": "SCHEDULED" if publish_at else "PUBLISHED",
                                **({"scheduled_publish_time": publish_at} if publish_at else {}),
                                "description": title + "\n\n" + description, "access_token": token}, timeout=60)
        r.raise_for_status()
        return f"https://facebook.com/reel/{video_id}"
    # long video: big files must go up in pieces (one request over ~100 MB gets "413 Request Entity Too Large")
    if video.stat().st_size > 90 * 1024 * 1024:
        return _facebook_resumable(video, title, description, page, token, publish_at)
    thumb = None if thumb_off else THUMB.get("path")
    with open(video, "rb") as f, (open(thumb, "rb") if thumb else open(os.devnull, "rb")) as tf:
        files = {"source": (video.name, f, "video/mp4")}
        if thumb:
            files["thumb"] = (Path(thumb).name, tf, "image/jpeg")
        r = requests.post(f"https://graph-video.facebook.com/v21.0/{page}/videos",
                          data={"title": title, "description": description, "access_token": token,
                                **({"published": "false", "scheduled_publish_time": publish_at} if publish_at else {})},
                          files=files, timeout=3600)
    r.raise_for_status()
    return f"https://facebook.com/{page}/videos/{r.json()['id']}"


def _facebook_resumable(video: Path, title: str, description: str, page: str, token: str, publish_at: int = 0):
    """Facebook's chunked upload (start / transfer / finish) for big page videos."""
    url = f"https://graph-video.facebook.com/v21.0/{page}/videos"
    size = video.stat().st_size
    r = requests.post(url, data={"upload_phase": "start", "file_size": str(size), "access_token": token}, timeout=120)
    r.raise_for_status()
    j = r.json()
    session, video_id = j["upload_session_id"], j["video_id"]
    start, end = int(j["start_offset"]), int(j["end_offset"])
    with open(video, "rb") as f:
        while start < end:
            f.seek(start)
            chunk = f.read(end - start)
            for attempt in range(3):
                try:
                    r = requests.post(url, data={"upload_phase": "transfer", "upload_session_id": session,
                                                 "start_offset": str(start), "access_token": token},
                                      files={"video_file_chunk": ("chunk", chunk, "application/octet-stream")},
                                      timeout=600)
                    r.raise_for_status()
                    break
                except requests.RequestException:
                    if attempt == 2:
                        raise
            j = r.json()
            start, end = int(j["start_offset"]), int(j["end_offset"])
    data = {"upload_phase": "finish", "upload_session_id": session, "title": title,
            "description": description, "access_token": token}
    if publish_at:
        data.update({"published": "false", "scheduled_publish_time": str(publish_at)})
    r = requests.post(url, data=data, timeout=300)
    r.raise_for_status()
    return f"https://facebook.com/{page}/videos/{video_id}"

def youtube_views(video_ids):
    """{video_id: views} for our YouTube videos (used by the weekly report)."""
    if not video_ids:
        return {}
    yt = build("youtube", "v3", credentials=google_creds(), cache_discovery=False)
    out = {}
    ids = list(video_ids)
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            out[it["id"]] = int(it.get("statistics", {}).get("viewCount", 0))
    return out


def facebook_views(page, video_id):
    """Views of one Facebook video/reel, or None if Facebook does not tell."""
    try:
        token = page_token(FB_STATE, page)
        r = requests.get(f"{FB_API}/{video_id}/video_insights",
                         params={"metric": "total_video_views", "access_token": token}, timeout=60)
        data = r.json().get("data") or []
        return int(data[0]["values"][0]["value"]) if data else None
    except Exception:
        return None


# ---------- Instagram (Reels through the Facebook Page it is linked to) ----------
def instagram_accounts(state):
    """{page_id: instagram_business_account_id} for our pages that have an Instagram professional account linked.
    Asked again once a day (so linking Instagram later starts working by itself)."""
    import time
    cache = state.setdefault("ig_accounts", {})
    if time.time() - cache.get("_at", 0) < 86400:
        return {k: v for k, v in cache.items() if not k.startswith("_") and v}
    found = {}
    for page in page_ids():
        try:
            tok = page_token(state, page)
            r = requests.get(f"{FB_API}/{page}", params={"fields": "instagram_business_account",
                                                          "access_token": tok}, timeout=60)
            ig = (r.json().get("instagram_business_account") or {}).get("id")
            cache[page] = ig or ""
            if ig:
                found[page] = ig
            elif not r.ok:
                cache["_error"] = r.text[:300]
        except Exception as e:
            cache["_error"] = str(e)[:300]
    cache["_at"] = time.time()
    return found


LAST_IG = {"id": ""}


def instagram_numbers(media_id, page):
    """Views, reach, likes, comments, shares, saves and average watch time of one Instagram Reel (best effort)."""
    token = page_token(FB_STATE, page)
    out = {}
    for metrics in ("views,reach,likes,comments,shares,saved,ig_reels_avg_watch_time", "reach,likes,comments,shares,saved"):
        r = requests.get(f"{FB_API}/{media_id}/insights", params={"metric": metrics, "access_token": token}, timeout=60)
        if r.ok:
            for d in r.json().get("data", []):
                v = (d.get("values") or [{}])[0].get("value", d.get("total_value", {}).get("value"))
                if isinstance(v, (int, float)):
                    out[d["name"]] = v
            break
    if "ig_reels_avg_watch_time" in out:
        out["avg_sec"] = round(out.pop("ig_reels_avg_watch_time") / 1000, 1)
    return out


def _ig_copy(video: Path) -> Path:
    """Instagram refuses big files ("ProcessingFailedError" for our long class videos and the 298 MB Quran video).
    A video over 100 MB gets a smaller Instagram-only copy: H.264 + AAC 48 kHz, max 1920 px, 30 fps, under ~200 MB."""
    import subprocess
    size = video.stat().st_size
    if size <= 100 * 1024 * 1024:
        return video
    secs = max(_seconds(video), 1.0)
    vk = int(max(1200, min(6000, 200 * 8 * 1024 / secs - 128)))  # kbit/s that keeps the file near 200 MB
    out = video.with_name(video.stem + "_ig.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video),
                    "-vf", "scale='if(gt(iw,ih),min(1920,iw),-2)':'if(gt(iw,ih),-2,min(1920,ih))',fps=30,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-b:v", f"{vk}k",
                    "-maxrate", f"{int(vk * 1.5)}k", "-bufsize", f"{vk * 2}k",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                    str(out)], check=True)
    return out


# Instagram processes the upload while we wait and gives up after about 30 seconds (ProcessingFailedError). Longer
# full-HD class clips hit that limit whatever their file size (tested 2026-12-21 with tools/ig_test.py: 141 s at
# 1920 px failed 4 of 4, at 854 px it passed). So a refused video is tried again with a smaller picture.
IG_SMALLER = [(1280, 2000), (854, 1200), (640, 800), (480, 500), (360, 300)]  # longest side in px, max video kbit/s


class InstagramRefused(RuntimeError):
    """The upload was refused, so nothing is published and trying another version is safe."""


def _ig_smaller(video: Path, side: int, kbps: int) -> Path:
    import subprocess
    out = video.with_name(f"{video.stem}_ig{side}.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video),
                    "-vf", f"scale='if(gt(iw,ih),min({side},iw),-2)':'if(gt(iw,ih),-2,min({side},ih))',"
                           "fps=30,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-crf", "24",
                    "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-g", "60",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                    str(out)], check=True)
    return out


def instagram(video: Path, kind: str, title: str, description: str, tags=None, page: str = "", ig: str = ""):
    """Post a Reel. Resumable upload of the local file, then publish when Instagram is ready."""
    cont = _ig_upload_any(video, (title + "\n\n" + description)[:2150], page, ig)
    return _ig_publish(cont, page, ig)


def _ig_upload_any(video: Path, caption: str, page: str, ig: str) -> str:
    """Upload the video, with a smaller picture each time Instagram refuses it. Returns the unpublished upload's id."""
    first = _ig_copy(video)
    try:
        for step in [None, *IG_SMALLER]:
            v = _ig_smaller(video, *step) if step else first
            try:
                cont = _ig_upload(v, caption, page, ig)
                if step:
                    log(f"Instagram accepted the {step[0]} px copy")
                return cont
            except InstagramRefused as e:
                last = e
                log(f"Instagram refused the {f'{step[0]} px copy' if step else 'video'}: {str(e)[:160]}")
            finally:
                if v not in (video, first):
                    v.unlink(missing_ok=True)
        raise last
    finally:
        if first != video:
            first.unlink(missing_ok=True)


def _ig_upload(video: Path, caption: str, page: str, ig: str) -> str:
    import time
    token = page_token(FB_STATE, page)
    r = requests.post(f"{FB_API}/{ig}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                    "caption": caption, "share_to_feed": "true",
                                                    "access_token": token}, timeout=60)
    r.raise_for_status()
    cont = r.json()["id"]
    with open(video, "rb") as f:
        r = requests.post(f"https://rupload.facebook.com/ig-api-upload/v21.0/{cont}",
                          headers={"Authorization": f"OAuth {token}", "offset": "0",
                                   "file_size": str(video.stat().st_size)}, data=f, timeout=1800)
    if r.status_code == 400 and "ProcessingFailedError" in r.text:
        raise InstagramRefused(f"ProcessingFailedError {r.text[:200]}")
    r.raise_for_status()
    for _ in range(90):  # Instagram processes the video (usually under 2 minutes)
        st = requests.get(f"{FB_API}/{cont}", params={"fields": "status_code,status", "access_token": token},
                          timeout=60).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise InstagramRefused(f"Instagram could not process the video: {st.get('status')}")
        time.sleep(10)
    return cont


def _ig_publish(cont: str, page: str, ig: str):
    token = page_token(FB_STATE, page)
    r = requests.post(f"{FB_API}/{ig}/media_publish", data={"creation_id": cont, "access_token": token}, timeout=120)
    r.raise_for_status()
    mid = r.json()["id"]
    LAST_IG["id"] = mid
    try:
        link = requests.get(f"{FB_API}/{mid}", params={"fields": "permalink", "access_token": token},
                            timeout=60).json().get("permalink")
    except Exception:
        link = None
    return link or f"instagram:{mid}"


def instagram_photo(image_url: str, caption: str, page: str, ig: str):
    token = page_token(FB_STATE, page)
    r = requests.post(f"{FB_API}/{ig}/media", data={"image_url": image_url, "caption": caption[:2150],
                                                    "access_token": token}, timeout=120)
    r.raise_for_status()
    r = requests.post(f"{FB_API}/{ig}/media_publish", data={"creation_id": r.json()["id"], "access_token": token},
                      timeout=120)
    r.raise_for_status()
    return r.json()["id"]


# ---------- Facebook photo posts (quote cards) ----------
def facebook_photo(image: Path, message: str, page: str, publish_at: int = 0):
    """Returns (post_id, image_url) - the URL is used to post the same picture on Instagram."""
    token = page_token(FB_STATE, page)
    with open(image, "rb") as f:
        r = requests.post(f"{FB_API}/{page}/photos", files={"source": (image.name, f, "image/jpeg")},
                          data={"message": message, "access_token": token,
                                **({"published": "false", "scheduled_publish_time": publish_at} if publish_at else {})},
                          timeout=300)
    r.raise_for_status()
    pid = r.json()["id"]
    url = ""
    try:
        imgs = requests.get(f"{FB_API}/{pid}", params={"fields": "images", "access_token": token},
                            timeout=60).json().get("images") or []
        url = imgs[0]["source"] if imgs else ""
    except Exception:
        pass
    return pid, url


# ---------- TikTok (Content Posting API; needs the teacher's TikTok login saved in Drive) ----------
TT_API = "https://open.tiktokapis.com/v2"
TIKTOK = {}  # {"client_key", "client_secret", "refresh_token", ...} read from Drive tiktok_login.json by run.py


def tiktok_token():
    r = requests.post(f"{TT_API}/oauth/token/", data={
        "client_key": TIKTOK["client_key"], "client_secret": TIKTOK["client_secret"],
        "grant_type": "refresh_token", "refresh_token": TIKTOK["refresh_token"]},
        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=60)
    r.raise_for_status()
    d = r.json()
    if d.get("refresh_token"):
        TIKTOK["refresh_token"] = d["refresh_token"]
        TIKTOK["_changed"] = True
    return d["access_token"]


def tiktok(video: Path, kind: str, title: str, description: str, tags=None):
    """mode "direct" (needs TikTok's app audit for public posts; before that TikTok keeps them private) or
    "inbox" (the video waits in the TikTok app's inbox; the teacher taps Post)."""
    tok = tiktok_token()
    h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"}
    size = video.stat().st_size
    if size <= 64 * 1024 * 1024:
        chunk, count = size, 1
    else:
        chunk = 10 * 1024 * 1024
        count = size // chunk
    src = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
    mode = CFG.get("tiktok_mode", "inbox")
    if mode == "direct":
        info = requests.post(f"{TT_API}/post/publish/creator_info/query/", headers=h, timeout=60).json()
        levels = (info.get("data") or {}).get("privacy_level_options") or ["SELF_ONLY"]
        privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in levels else levels[0]
        body = {"post_info": {"title": (title + "\n" + description)[:2100], "privacy_level": privacy,
                              "disable_comment": False, "disable_duet": False, "disable_stitch": False},
                "source_info": src}
        url = f"{TT_API}/post/publish/video/init/"
    else:
        body = {"source_info": src}
        url = f"{TT_API}/post/publish/inbox/video/init/"
    r = requests.post(url, headers=h, json=body, timeout=60)
    d = r.json()
    if (d.get("error") or {}).get("code", "ok") != "ok":
        raise RuntimeError(f"TikTok: {d['error'].get('code')} {d['error'].get('message', '')[:200]}")
    up, pid = d["data"]["upload_url"], d["data"]["publish_id"]
    with open(video, "rb") as f:
        for n in range(count):
            start = n * chunk
            end = size - 1 if n == count - 1 else start + chunk - 1
            f.seek(start)
            data = f.read(end - start + 1)
            r = requests.put(up, data=data, timeout=900, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(data)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            r.raise_for_status()
    return f"tiktok:{pid}" + (" (TikTok অ্যাপের ইনবক্সে, Post চাপুন)" if mode != "direct" else "")


# ---------- TikTok through Buffer (free plan): Buffer's own TikTok app may post publicly, ours may not ----------
BUFFER_API = "https://api.buffer.com"
BUFFER_UPLOAD = "https://uploads.buffer.com/uploads"
BUFFER_PART = 50 * 1024 * 1024  # Buffer takes at most 100 MB in one request
BUFFER_LAST = {"id": ""}  # Buffer post id of the last video sent, so a later run can check that it really went out


def buffer_on() -> bool:
    return CFG.get("tiktok_mode") == "buffer" and bool(os.environ.get("BUFFER_API_KEY"))


def _buffer_headers():
    return {"Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}"}


def buffer_query(query: str, variables=None):
    r = requests.post(BUFFER_API, headers=_buffer_headers(), json={"query": query, "variables": variables or {}},
                      timeout=90)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if d.get("errors"):
        raise RuntimeError(f"Buffer: {d['errors'][0].get('message', '')[:200]}")
    r.raise_for_status()
    return d["data"]


def buffer_tiktok_channel():
    """(organization id, channel id) of the TikTok account connected in Buffer."""
    for org in buffer_query("query { account { organizations { id } } }")["account"]["organizations"]:
        channels = buffer_query("query { channels(input: { organizationId: %s }) { id service isDisconnected } }"
                                % json.dumps(org["id"]))["channels"]
        for ch in channels:
            if str(ch["service"]).lower() == "tiktok":
                if ch.get("isDisconnected"):
                    raise RuntimeError("Buffer: TikTok channel disconnected")
                return org["id"], ch["id"]
    raise RuntimeError("Buffer: no TikTok channel connected")


def buffer_upload(video: Path, org: str) -> str:
    """Send the file to Buffer (resumable "tus" upload) and return its asset id."""
    size = video.stat().st_size
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    r = requests.post(BUFFER_UPLOAD, timeout=120, headers={
        **_buffer_headers(), "Tus-Resumable": "1.0.0", "Upload-Length": str(size),
        "Upload-Metadata": f"filename {b64('video.mp4')},organizationId {b64(org)}"})
    r.raise_for_status()
    url = urllib.parse.urljoin(BUFFER_UPLOAD, r.headers["Location"])
    if urllib.parse.urlparse(url).hostname != "uploads.buffer.com":  # the key goes to Buffer only
        raise RuntimeError("Buffer: unexpected upload address")
    sent = 0
    with open(video, "rb") as f:
        while sent < size:
            part = f.read(BUFFER_PART)
            r = requests.patch(url, data=part, timeout=900, headers={
                **_buffer_headers(), "Tus-Resumable": "1.0.0", "Upload-Offset": str(sent),
                "Content-Type": "application/offset+octet-stream"})
            r.raise_for_status()
            sent += len(part)
    return r.json()["id"]


def buffer_schedule(channel: str, asset: str, text: str, due: datetime.datetime) -> str:
    """Put an uploaded video in Buffer's line for the given time (UTC); Buffer publishes it itself. Returns the post id."""
    fields = {"text": text[:2100], "channelId": channel, "id": asset, "dueAt": due.strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    f = {k: json.dumps(v, ensure_ascii=False) for k, v in fields.items()}  # JSON strings are valid GraphQL strings
    d = buffer_query("mutation { createPost(input: { text: %(text)s, channelId: %(channelId)s, "
                     "schedulingType: automatic, mode: customScheduled, dueAt: %(dueAt)s, "
                     "assets: [{ video: { id: %(id)s } }] }) "
                     "{ ... on PostActionSuccess { post { id } } ... on MutationError { message } } }" % f)["createPost"]
    if not d.get("post"):
        raise RuntimeError(f"Buffer: {d.get('message', '')[:200]}")
    return d["post"]["id"]


def tiktok_buffer(video: Path, kind: str, title: str, description: str, tags=None):
    """Post to TikTok through Buffer: goes public by itself about two minutes later, nobody has to tap Post."""
    BUFFER_LAST["id"] = ""
    org, channel = buffer_tiktok_channel()
    asset = buffer_upload(video, org)
    due = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=2)
    BUFFER_LAST["id"] = buffer_schedule(channel, asset, f"{title}\n\n{description}", due)
    return f"buffer:{BUFFER_LAST['id']} (২ মিনিটের মধ্যে নিজে পোস্ট হবে)"


def buffer_post_status(post_id: str):
    """(status in small letters, link on TikTok)"""
    p = buffer_query("query { post(input: { id: %s }) { status externalLink } }" % json.dumps(post_id))["post"]
    return str(p["status"]).lower(), p.get("externalLink") or ""
