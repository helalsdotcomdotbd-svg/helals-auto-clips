"""One-time, on the teacher's laptop: give the cloud system READ-ONLY permission to see the YouTube
channel's numbers (views, how long people watch). A browser opens: choose the channel's Google account and
press Allow. The new login is saved in Google Drive "HELAL Auto Clips/analytics_login.json" (private, only
the teacher's Drive), where the daily report finds it. Nothing has to be pasted anywhere.

Usage:  python youtube_analytics_login.py        (APP_SECRETS.txt must be in the same folder)
"""
import io, json, sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

HERE = Path(__file__).resolve().parent
SCOPES = ["https://www.googleapis.com/auth/drive",
          "https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
ROOT = "HELAL Auto Clips"
NAME = "analytics_login.json"

s = json.loads((HERE / "APP_SECRETS.txt").read_text(encoding="utf-8"))
cfg = {"installed": {"client_id": s["GOOGLE_CLIENT_ID"], "client_secret": s["GOOGLE_CLIENT_SECRET"],
                     "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                     "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}
creds = InstalledAppFlow.from_client_config(cfg, SCOPES).run_local_server(
    port=0, access_type="offline", prompt="consent",
    success_message="OK! You can close this tab. / হয়ে গেছে, এই ট্যাবটা বন্ধ করতে পারেন।")
missing = [x for x in SCOPES if x not in (creds.granted_scopes or SCOPES)]
if missing:
    print("Some permissions were not ticked:", missing)
drive = build("drive", "v3", credentials=creds, cache_discovery=False)
q = f"name = '{ROOT}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false and 'root' in parents"
folders = drive.files().list(q=q, fields="files(id)").execute().get("files", [])
if not folders:
    sys.exit("Drive folder 'HELAL Auto Clips' not found: was the right Google account chosen?")
root = folders[0]["id"]
body = io.BytesIO(json.dumps({"GOOGLE_REFRESH_TOKEN": creds.refresh_token}).encode())
media = MediaIoBaseUpload(body, mimetype="application/json")
old = drive.files().list(q=f"name = '{NAME}' and '{root}' in parents and trashed = false",
                         fields="files(id)").execute().get("files", [])
if old:
    drive.files().update(fileId=old[0]["id"], media_body=media).execute()
else:
    drive.files().create(body={"name": NAME, "parents": [root]}, media_body=media).execute()
yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
ch = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
print("DONE. Channel:", ch[0]["snippet"]["title"] if ch else "(none found)")
