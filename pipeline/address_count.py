"""Read-only: count public posts/videos that mention the old office address. Prints counts only."""
import os, re, requests
from publish import page_ids, page_token, FB_API, CFG

OLD = re.compile("মনিকা|চাকধ|মণিকা|Monika|Monica Villa|Chakdh", re.I)


def walk(url, params):
    while url:
        r = requests.get(url, params=params, timeout=60)
        if not r.ok:
            print("  read error", r.status_code, r.json().get("error", {}).get("code"))
            return
        j = r.json()
        yield from j.get("data", [])
        url, params = j.get("paging", {}).get("next"), None


for n, page in enumerate(page_ids(), 1):
    try:
        tok = page_token({}, page)
    except Exception:
        print("page", n, "no token")
        continue
    info = requests.get(f"{FB_API}/{page}", params={"fields": "single_line_address,location", "access_token": tok}, timeout=60).json()
    loc = info.get("location") or {}
    print("page", n, "address now:", info.get("single_line_address"), "| pin:", "latitude" in loc)
    for edge, field in (("published_posts", "message"), ("videos", "description"), ("video_reels", "description")):
        total = hit = 0
        for item in walk(f"{FB_API}/{page}/{edge}", {"fields": field, "limit": 50, "access_token": tok}):
            total += 1
            hit += bool(OLD.search(item.get(field) or ""))
        print("page", n, edge, "total", total, "with old address", hit)

try:
    tok = page_token({}, page_ids()[0])
    total = hit = 0
    for item in walk(f"{FB_API}/17841462826579165/media", {"fields": "caption", "limit": 50, "access_token": tok}):
        total += 1
        hit += bool(OLD.search(item.get("caption") or ""))
    print("instagram total", total, "with old address", hit)
except Exception as e:
    print("instagram read error", type(e).__name__)
