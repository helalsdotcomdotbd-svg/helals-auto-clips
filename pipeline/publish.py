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


def facebook(video: Path, kind: str, title: str, description: str, tags=None):
    page, token = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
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
