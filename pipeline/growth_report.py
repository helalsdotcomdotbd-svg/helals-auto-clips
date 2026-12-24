"""Read-only: where followers and subscribers come from (whole year). Changes nothing, prints counts and post titles only."""
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor

import requests

import insights as ins
import mix_report as mix
import publish as pub
from drive import Drive


def page_days(tok, page):
    end = dt.date.today()
    for metric in ("page_daily_follows_unique", "page_daily_unfollows_unique", "page_follows", "page_fan_adds",
                   "page_video_views_paid", "page_video_views_organic", "page_impressions_organic_unique_v2",
                   "page_media_view", "page_total_media_view_unique"):
        rows = {}
        for k in range(3):
            u = end - dt.timedelta(days=88 * k)
            r = requests.get(f"{ins.FB_API}/{page}/insights", params={
                "metric": metric, "period": "day", "since": str(u - dt.timedelta(days=88)), "until": str(u),
                "access_token": tok}, timeout=60)
            if not r.ok:
                print("PG", metric, "status", r.status_code, r.json().get("error", {}).get("code"))
                break
            for d in r.json().get("data", []):
                for v in d.get("values", []):
                    rows[v["end_time"][:10]] = v.get("value")
        if rows:
            print("PG", metric, json.dumps(dict(sorted(rows.items()))))


def youtube(creds):
    from googleapiclient.discovery import build
    ya = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    base = dict(ids="channel==MINE", startDate="2025-08-01", endDate=str(dt.date.today()))
    for name, kw in {
        "month": dict(dimensions="month", metrics="views,subscribersGained,subscribersLost,estimatedMinutesWatched"),
        "type": dict(dimensions="creatorContentType", metrics="views,subscribersGained,estimatedMinutesWatched"),
        "source": dict(dimensions="insightTrafficSourceType", metrics="views,estimatedMinutesWatched"),
        "country": dict(dimensions="country", metrics="views,subscribersGained", sort="-views", maxResults=12),
        "video": dict(dimensions="video", metrics="views,subscribersGained,averageViewPercentage,shares",
                      sort="-subscribersGained", maxResults=30),
    }.items():
        try:
            rows = ya.reports().query(**base, **kw).execute().get("rows", [])
        except Exception as e:
            print("YA", name, "failed", type(e).__name__)
            continue
        if name == "video" and rows:
            t = {i["id"]: i["snippet"]["title"][:60] for i in yt.videos().list(
                part="snippet", id=",".join(r[0] for r in rows)).execute().get("items", [])}
            rows = [r + [t.get(r[0], "")] for r in rows]
        print("YA", name, json.dumps(rows, ensure_ascii=False))


def main():
    drive = Drive()
    _, state = drive.read_state()
    pub.FB_STATE = state
    try:
        youtube(ins.analytics_creds(drive))
    except Exception as e:
        print("YA failed", type(e).__name__)
    page = pub.page_ids()[0]
    tok = pub.page_token(state, page)
    try:
        page_days(tok, page)
    except Exception as e:
        print("PG failed", type(e).__name__)
    mix.DAYS = 420
    vids = mix.page_videos(tok, page)

    def one(vt):
        try:
            return ins.facebook_numbers(tok, vt[0]["id"])
        except Exception as e:
            return {"err": type(e).__name__}
    with ThreadPoolExecutor(8) as ex:
        nums = list(ex.map(one, vids))
    for (v, t), n in zip(vids, nums):
        n.pop("_raw", None)
        n.pop("curve", None)
        print("FBV", t.strftime("%Y-%m-%d"), round(v.get("length") or 0), json.dumps(n),
              (v.get("description") or "")[:70].replace("\n", " "))


if __name__ == "__main__":
    main()
