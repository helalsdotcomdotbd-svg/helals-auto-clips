"""Hide weak old content the teacher approved (2026-12-09). Reversible only: YouTube -> unlisted/private,
Facebook post -> hidden from page. Never deletes. Reads cleanup_actions.json, prints a report."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests  # noqa: E402

A = json.loads(Path("cleanup_actions.json").read_text())
FB = "https://graph.facebook.com/v21.0"


def yt_set(yt, vid, privacy):
    v = yt.videos().list(part="status", id=vid).execute()["items"]
    if not v:
        return "not found"
    st = v[0]["status"]
    if st.get("privacyStatus") == privacy:
        return "already " + privacy
    body = {"id": vid, "status": {k: st[k] for k in ("embeddable", "license", "publicStatsViewable",
                                                     "selfDeclaredMadeForKids") if k in st}}
    body["status"]["privacyStatus"] = privacy
    yt.videos().update(part="status", body=body).execute()
    return "now " + privacy


try:
    from googleapiclient.discovery import build
    from common import google_creds
    creds = google_creds()
    try:
        r = requests.get("https://oauth2.googleapis.com/tokeninfo",
                         params={"access_token": (creds.refresh(__import__("google.auth.transport.requests",
                                 fromlist=["Request"]).Request()) or creds.token)}, timeout=30).json()
        print("YouTube login scopes:", r.get("scope"))
    except Exception as e:
        print("scope check failed", e)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    for privacy in ([] if os.environ.get("SKIP_YT") else ["unlisted", "private"]):
        for vid in A.get(f"youtube_{privacy}", []):
            try:
                print(f"YT {vid}: {yt_set(yt, vid, privacy)}", flush=True)
            except Exception as e:
                print(f"YT {vid}: FAIL {str(e)[:300]}", flush=True)
except Exception as e:
    print("YouTube: FAIL", str(e)[:300])

from publish import page_token  # noqa: E402
for pid in A.get("facebook_hide", []):
    try:
        pt = page_token({}, pid.split("_")[0])
        r = requests.post(f"{FB}/{pid}", data={"is_published": "false", "access_token": pt}, timeout=60).json()
        print(f"FB {pid}: {r}")
    except Exception as e:
        print(f"FB {pid}: FAIL {e}")
print("DONE")
