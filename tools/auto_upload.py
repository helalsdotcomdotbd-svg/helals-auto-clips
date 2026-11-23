"""Runs on the teacher's laptop (Windows Task Scheduler, every 30 minutes).
Sends NEW class recordings from the OBS folder(s) to Google Drive
"HELAL Auto Clips/1_Upload_Videos_Here", where the cloud system picks them up.

Usage: pythonw auto_upload.py "D:\\OBS" [more folders...]
Needs APP_SECRETS.txt (from get_google_token.py) in the same folder as this script.
On the very first run it only remembers the recordings that already exist (they are NOT uploaded).
"""
import json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEEN = HERE / "uploaded.json"
LOG = HERE / "auto_upload.log"
VIDEO = {".mp4", ".mkv", ".mov"}
SETTLE_MIN = 10  # a file must be unchanged this long (recording finished)


def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M ") + msg + "\n")


def creds():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    s = json.loads((HERE / "APP_SECRETS.txt").read_text(encoding="utf-8"))
    c = Credentials(None, refresh_token=s["GOOGLE_REFRESH_TOKEN"], client_id=s["GOOGLE_CLIENT_ID"],
                    client_secret=s["GOOGLE_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token",
                    scopes=["https://www.googleapis.com/auth/drive"])
    c.refresh(Request())
    return c


def folder(svc, name, parent):
    q = (f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
         f" and '{parent}' in parents")
    found = svc.files().list(q=q, fields="files(id)").execute().get("files", [])
    if found:
        return found[0]["id"]
    return svc.files().create(body={"name": name, "mimeType": "application/vnd.google-apps.folder",
                                    "parents": [parent]}, fields="id").execute()["id"]


def main():
    folders = [Path(p) for p in sys.argv[1:]] or [Path(r"D:\OBS")]
    files = [f for d in folders if d.is_dir() for f in d.iterdir()
             if f.is_file() and f.suffix.lower() in VIDEO]
    first_run = not SEEN.exists()
    seen = set(json.loads(SEEN.read_text(encoding="utf-8"))) if not first_run else set()
    if first_run:
        SEEN.write_text(json.dumps(sorted(str(f) for f in files), ensure_ascii=False), encoding="utf-8")
        log(f"First run: remembered {len(files)} old recordings (not uploaded).")
        return
    now = time.time()
    todo = [f for f in files if str(f) not in seen and now - f.stat().st_mtime > SETTLE_MIN * 60]
    if not todo:
        return
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    svc = build("drive", "v3", credentials=creds(), cache_discovery=False)
    inbox = folder(svc, "1_Upload_Videos_Here", folder(svc, "HELAL Auto Clips", "root"))
    for f in sorted(todo, key=lambda p: p.stat().st_mtime):
        try:
            req = svc.files().create(body={"name": f.name, "parents": [inbox]}, fields="id",
                                     media_body=MediaFileUpload(str(f), chunksize=32 * 1024 * 1024,
                                                                resumable=True))
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            seen.add(str(f))
            SEEN.write_text(json.dumps(sorted(seen), ensure_ascii=False), encoding="utf-8")
            log(f"Uploaded {f.name} ({f.stat().st_size // 1048576} MB)")
        except Exception as e:
            log(f"Upload failed {f.name}: {e}")
            break


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"Error: {e}")
