"""Read-only list of ALL old content on YouTube, both Facebook pages and Instagram, for the teacher's
clean-up review. Changes nothing anywhere. Writes audit/audit.json + small thumbnails in audit/thumbs/."""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests  # noqa: E402

from common import WORK  # noqa: E402

OUT = Path("audit")
TH = OUT / "thumbs"
TH.mkdir(parents=True, exist_ok=True)
WORK.mkdir(parents=True, exist_ok=True)
items, errors = [], []
FB = "https://graph.facebook.com/v21.0"
PHONE = re.compile(r"(?:\+?88)?0?1[3-9]\d{2}[\s-]?\d{3}[\s-]?\d{3}")


def phones(text):
    return sorted({re.sub(r"\D", "", m)[-10:] for m in PHONE.findall(text or "")})


def thumb(key, url):
    if not url:
        return ""
    try:
        r = requests.get(url, timeout=30)
        if r.ok and len(r.content) < 3_000_000:
            p = TH / (re.sub(r"[^A-Za-z0-9_]", "_", key) + ".jpg")
            p.write_bytes(r.content)
            return p.name
    except Exception as e:
        errors.append(f"thumb {key}: {e}")
    return ""


def add(**kw):
    kw["phones"] = phones((kw.get("title") or "") + " " + (kw.get("text") or ""))
    items.append(kw)


drive = None
try:
    from drive import Drive
    drive = Drive()
except Exception as e:
    errors.append(f"drive: {e}")

# ---------- YouTube ----------
try:
    from googleapiclient.discovery import build
    from insights import analytics_creds
    yt = build("youtube", "v3", credentials=analytics_creds(drive), cache_discovery=False)
    ch = yt.channels().list(part="contentDetails,snippet,statistics", mine=True).execute()["items"][0]
    print("YouTube channel", ch["snippet"]["title"], ch["statistics"], flush=True)
    up = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, tok = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=up, maxResults=50, pageToken=tok).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        tok = r.get("nextPageToken")
        if not tok:
            break
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,contentDetails,status", id=",".join(ids[i:i + 50])).execute()
        for v in r["items"]:
            sn, stt = v["snippet"], v.get("statistics", {})
            th = sn.get("thumbnails", {})
            url = (th.get("medium") or th.get("default") or {}).get("url", "")
            add(platform="youtube", id=v["id"], url=f"https://www.youtube.com/watch?v={v['id']}",
                date=sn["publishedAt"], title=sn.get("title", ""), text=sn.get("description", "")[:1500],
                views=int(stt.get("viewCount", 0)), likes=int(stt.get("likeCount", 0)),
                comments=int(stt.get("commentCount", 0)), duration=v["contentDetails"].get("duration"),
                privacy=v["status"].get("privacyStatus"), thumb=thumb("yt_" + v["id"], url))
    print("YouTube videos:", len(ids), flush=True)
except Exception as e:
    errors.append(f"youtube: {e}")

# ---------- Facebook ----------
from publish import page_ids, page_token  # noqa: E402


def fb_all(path, params, pt, limit=2000):
    out, url, p = [], f"{FB}/{path}", dict(params, access_token=pt, limit=100)
    while url and len(out) < limit:
        r = requests.get(url, params=p, timeout=90).json()
        if "error" in r:
            raise RuntimeError(json.dumps(r["error"])[:400])
        out += r.get("data", [])
        url, p = r.get("paging", {}).get("next"), {}
    return out


ig_ids = []
for page in page_ids():
    try:
        pt = page_token({}, page)
        info = requests.get(f"{FB}/{page}", params={"fields": "name,instagram_business_account",
                                                     "access_token": pt}, timeout=60).json()
        name = info.get("name", page)
        if (info.get("instagram_business_account") or {}).get("id"):
            ig_ids.append((info["instagram_business_account"]["id"], pt))
        vids = {}
        try:
            for v in fb_all(f"{page}/videos", {"fields": "id,title,description,created_time,permalink_url,length,"
                                                "picture,views,post_id"}, pt):
                vids[v["id"]] = v
        except Exception as e:
            errors.append(f"fb videos {page}: {e}")
            for v in fb_all(f"{page}/videos", {"fields": "id,title,description,created_time,permalink_url,length,"
                                                "picture"}, pt):
                vids[v["id"]] = v
        seen_vid = set()
        posts = fb_all(f"{page}/posts", {"fields": "id,message,created_time,permalink_url,status_type,full_picture,"
                                         "attachments{media_type,title,target},shares,"
                                         "reactions.summary(true).limit(0),comments.summary(true).limit(0)"}, pt)
        for p in posts:
            att = ((p.get("attachments") or {}).get("data") or [{}])[0]
            vid = (att.get("target") or {}).get("id") if att.get("media_type") == "video" else None
            v = vids.get(vid) if vid else None
            if v:
                seen_vid.add(vid)
            add(platform="facebook", page=name, id=p["id"], url=p.get("permalink_url", ""), date=p["created_time"],
                type=att.get("media_type") or p.get("status_type"), title=(v or {}).get("title") or att.get("title", ""),
                text=(p.get("message") or (v or {}).get("description") or "")[:1500],
                views=(v or {}).get("views"), length=(v or {}).get("length"),
                reactions=(p.get("reactions") or {}).get("summary", {}).get("total_count"),
                comments=(p.get("comments") or {}).get("summary", {}).get("total_count"),
                shares=(p.get("shares") or {}).get("count", 0),
                thumb=thumb("fb_" + p["id"], p.get("full_picture") or (v or {}).get("picture")))
        for vid, v in vids.items():
            if vid in seen_vid:
                continue
            add(platform="facebook", page=name, id=vid, url="https://www.facebook.com" + v.get("permalink_url", "")
                if v.get("permalink_url", "").startswith("/") else v.get("permalink_url", ""),
                date=v["created_time"], type="video/reel", title=v.get("title", ""),
                text=(v.get("description") or "")[:1500], views=v.get("views"), length=v.get("length"),
                thumb=thumb("fbv_" + vid, v.get("picture")))
        print(f"Facebook {name}: {len(posts)} posts, {len(vids)} videos", flush=True)
    except Exception as e:
        errors.append(f"facebook {page}: {e}")

# ---------- Instagram ----------
for ig, pt in ig_ids:
    try:
        media = fb_all(f"{ig}/media", {"fields": "id,caption,media_type,media_product_type,permalink,timestamp,"
                                       "like_count,comments_count,thumbnail_url,media_url"}, pt)
        for m in media:
            views = None
            try:
                r = requests.get(f"{FB}/{m['id']}/insights", params={"metric": "views", "access_token": pt},
                                 timeout=60).json()
                views = r["data"][0]["values"][0]["value"]
            except Exception:
                pass
            add(platform="instagram", id=m["id"], url=m.get("permalink", ""), date=m["timestamp"],
                type=f"{m.get('media_product_type')}/{m.get('media_type')}", title="",
                text=(m.get("caption") or "")[:1500], views=views, likes=m.get("like_count"),
                comments=m.get("comments_count"),
                thumb=thumb("ig_" + m["id"], m.get("thumbnail_url") or (m.get("media_url") if m.get("media_type")
                                                                       == "IMAGE" else "")))
        print(f"Instagram {ig}: {len(media)} items", flush=True)
    except Exception as e:
        errors.append(f"instagram {ig}: {e}")

# ---------- which items the automatic system posted ----------
auto = []
if drive:
    try:
        _, state = drive.read_state()
        for c in state.get("clips", {}).values():
            if c.get("status") == "posted":
                auto.append(json.dumps(c.get("links", {})))
    except Exception as e:
        errors.append(f"state: {e}")
blob = " ".join(auto)
for it in items:
    it["auto_posted"] = bool(it["id"] and (it["id"] in blob or it["id"].split("_")[-1] in blob))

(OUT / "audit.json").write_text(json.dumps({"made": time.time(), "items": items, "errors": errors},
                                           ensure_ascii=False, indent=1), encoding="utf-8")
print("items", len(items), "errors", errors)
