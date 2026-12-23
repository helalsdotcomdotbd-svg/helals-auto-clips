"""Read-only: numbers of every recent post by kind and time, to decide the daily mix. Changes nothing.
Prints only public facts (post id, time, length, views) and counts of the waiting line, never names or tokens."""
import collections
import datetime as dt
import json
import time
from concurrent.futures import ThreadPoolExecutor

import requests

import insights as ins
import publish as pub
from drive import Drive

BD = dt.timezone(dt.timedelta(hours=6))
DAYS = 50


def group(c):
    s = c["seg"]
    if s.get("talking") or c.get("talk"):
        return "own"
    return ("praise" if s.get("is_testimonial") else "class") + "-" + s.get("kind", "?")


def page_videos(token, page):
    """Every video/reel of the page in the last DAYS days, also the ones posted by hand."""
    out, url = [], f"{ins.FB_API}/{page}/videos"
    par = {"fields": "id,created_time,length,description", "type": "uploaded", "limit": 50, "access_token": token}
    old = time.time() - DAYS * 86400
    while url and len(out) < 500:
        r = requests.get(url, params=par, timeout=60)
        if not r.ok:
            print("page list status", r.status_code)
            break
        j = r.json()
        for v in j.get("data", []):
            t = dt.datetime.strptime(v["created_time"], "%Y-%m-%dT%H:%M:%S%z")
            if t.timestamp() < old:
                return out
            out.append((v, t.astimezone(BD)))
        url, par = j.get("paging", {}).get("next"), None
    return out


def main():
    drive = Drive()
    _, state = drive.read_state()
    pub.FB_STATE = state
    clips = state["clips"]
    wait = collections.Counter((c["status"], group(c)) for c in clips.values() if c["status"] not in ("posted",))
    print("WAIT", json.dumps({f"{a}/{b}": n for (a, b), n in wait.items()}))
    posted = {k: c for k, c in clips.items() if c["status"] == "posted"}
    byfb, byyt = {}, {}
    for c in posted.values():
        for n, link in c.get("links", {}).items():
            (byfb if n.startswith("Facebook") else byyt if n == "YouTube" else {})[ins.yt_id(link)] = c
    yt, probs = ins.youtube_numbers(ins.analytics_creds(drive), list(byyt))
    print("YTPROB", len(probs))
    for i, n in yt.items():
        c = byyt[i]
        t = dt.datetime.fromtimestamp(c.get("posted_at", 0), BD)
        print("YT", t.strftime("%m-%d %H:%M"), group(c), ins.clip_seconds(c["seg"]), json.dumps(n))
    for p, page in enumerate(pub.page_ids(), 1):
        try:
            tok = pub.page_token(state, page)
            r = requests.get(f"{ins.FB_API}/{page}", params={"fields": "followers_count", "access_token": tok}, timeout=60)
            print("PAGE", p, "followers", r.json().get("followers_count"))
            vids = page_videos(tok, page)

            def one(vt):
                try:
                    return ins.facebook_numbers(tok, vt[0]["id"])
                except Exception as e:
                    return {"err": type(e).__name__}
            with ThreadPoolExecutor(8) as ex:
                nums = list(ex.map(one, vids))
            for (v, t), n in zip(vids, nums):
                n.pop("_raw", None)
                c = byfb.get(v["id"])
                n["curve"] = (n.get("curve") or [])[:41]
                print("FB", p, t.strftime("%m-%d %H:%M"), group(c) if c else "hand", round(v.get("length") or 0),
                      json.dumps(n), "" if c else (v.get("description") or "")[:50].replace("\n", " "))
        except Exception as e:
            print("PAGE", p, "failed", type(e).__name__)


if __name__ == "__main__":
    main()
