"""Publish one approved video to YouTube and the Facebook Page.
Short (vertical) -> YouTube Short + Facebook Reel. Long (landscape) -> normal YouTube video + Facebook video."""
import os
from pathlib import Path

import requests
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from common import CFG, google_creds

FB_API = "https://graph.facebook.com/v21.0"


LAST_YT = {"privacy": "", "thumb_error": ""}
THUMB = {"path": None}  # thumbnail for the long video being published


def youtube(video: Path, kind: str, title: str, description: str, tags):
    yt = build("youtube", "v3", credentials=google_creds(), cache_discovery=False)
    if kind == "short" and "#shorts" not in title.lower():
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
    thumb = THUMB.get("path")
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
