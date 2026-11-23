"""Publish one approved video to YouTube and the Facebook Page.
Short (vertical) -> YouTube Short + Facebook Reel. Long (landscape) -> normal YouTube video + Facebook video."""
import os
from pathlib import Path

import requests
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from common import CFG, google_creds

FB_API = "https://graph.facebook.com/v21.0"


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
    return f"https://youtube.com/shorts/{vid}" if kind == "short" else f"https://youtu.be/{vid}"


def page_token(state: dict):
    """FB_PAGE_TOKEN may be a (long-lived) user token or a page token. A page token made from a
    long-lived user token never expires, so it is saved in the bot state and reused."""
    page = os.environ.get("FB_PAGE_ID") or str(CFG.get("facebook_page_id", ""))
    for tok in (state.get("fb_page_token"), os.environ.get("FB_PAGE_TOKEN")):
        if not tok:
            continue
        r = requests.get(f"{FB_API}/me/accounts", params={"fields": "id,name,access_token",
                                                           "access_token": tok, "limit": 100}, timeout=60)
        if r.ok:  # user token: pick the page
            pages = r.json().get("data", [])
            match = [p for p in pages if p["id"] == page] or (pages if not page else [])
            if match:
                state["fb_page_token"], state["fb_page_id"] = match[0]["access_token"], match[0]["id"]
                return match[0]["id"], match[0]["access_token"]
        r = requests.get(f"{FB_API}/me", params={"fields": "id", "access_token": tok}, timeout=60)
        if r.ok and (not page or r.json().get("id") == page):  # already a page token
            state["fb_page_token"], state["fb_page_id"] = tok, r.json()["id"]
            return r.json()["id"], tok
    raise RuntimeError("Facebook token not valid any more: make a new FB_PAGE_TOKEN")


FB_STATE = {}


def facebook(video: Path, kind: str, title: str, description: str, tags=None):
    page, token = page_token(FB_STATE)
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
                          data={"upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                                "description": title + "\n\n" + description, "access_token": token}, timeout=60)
        r.raise_for_status()
        return f"https://facebook.com/reel/{video_id}"
    # long landscape video
    with open(video, "rb") as f:
        r = requests.post(f"https://graph-video.facebook.com/v21.0/{page}/videos",
                          data={"title": title, "description": description, "access_token": token},
                          files={"source": (video.name, f, "video/mp4")}, timeout=3600)
    r.raise_for_status()
    return f"https://facebook.com/{page}/videos/{r.json()['id']}"
