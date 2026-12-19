"""Runs on the teacher's laptop (Windows Task Scheduler, every 30 minutes and at log-on).
Sends NEW videos from the watched folders to Google Drive "HELAL Auto Clips", where the cloud system picks them up:
  - class recordings (OBS folder)              -> 1_Upload_Videos_Here
  - the teacher's own iPhone videos            -> 9_My_Own_Videos
  - URGENT own videos (the "জরুরি" sub-folder)  -> 10_Urgent_Videos  (checked every minute, edited first)
  - students' WhatsApp practice videos ("ছাত্রদের ভিডিও" sub-folder) -> 12_Student_Videos
Finished urgent videos are downloaded back into "জরুরি\\এডিট করা".
After an upload the cloud is told to start at once (a tiny signed "kick" through the relay).

Folders come from upload_folders.json next to this script (if it exists), plus any folder given on the command line
(those count as class folders). Usage: pythonw auto_upload.py "D:\\OBS\\my editing videos"
Needs APP_SECRETS.txt (from get_google_token.py) in the same folder as this script.
The first time a folder is watched, the videos already in it are only remembered (NOT uploaded).
"""
import json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEEN = HERE / "uploaded.json"
INIT = HERE / "watched_folders.json"
CONF = HERE / "upload_folders.json"
LOG = HERE / "auto_upload.log"
VIDEO = {".mp4", ".mkv", ".mov", ".m4v"}
SETTLE_MIN = 10  # a file must be unchanged this long (recording / copying finished)
SKIP_WORDS = ("sample", "voice_only", "_preview", "এডিট", "edited")  # our own finished files, never re-sent
WATCH_URGENT_MIN = 27  # keep looking at the urgent folder every minute until the next scheduled start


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


def watched():
    out = []
    if CONF.exists():
        try:
            out = json.loads(CONF.read_text(encoding="utf-8"))
        except Exception as e:
            log(f"upload_folders.json unreadable: {e}")
    paths = {str(Path(x["path"])).lower() for x in out}
    for p in sys.argv[1:]:
        if str(Path(p)).lower() not in paths:
            out.append({"path": p, "drive": "1_Upload_Videos_Here"})
    if not out:
        out = [{"path": r"D:\OBS", "drive": "1_Upload_Videos_Here"}]
    return out


def videos(d: Path):
    if not d.is_dir():
        return []
    return [f for f in d.iterdir() if f.is_file() and f.suffix.lower() in VIDEO
            and not f.name.startswith(("~", "."))
            and not any(w in f.name.lower() for w in SKIP_WORDS)]


class Uploader:
    def __init__(self):
        self.svc = None
        self.ids = {}
        self.first_run = not SEEN.exists()
        self.seen = set(json.loads(SEEN.read_text(encoding="utf-8"))) if not self.first_run else set()
        if INIT.exists():
            self.init = set(json.loads(INIT.read_text(encoding="utf-8")))
        else:  # updating from the old uploader: the class folder(s) were already being watched
            self.init = set() if self.first_run else {str(Path(p)).lower() for p in sys.argv[1:]}
        self.kicked = False

    def drive(self):
        if self.svc is None:
            from googleapiclient.discovery import build
            self.svc = build("drive", "v3", credentials=creds(), cache_discovery=False)
            self.root = folder(self.svc, "HELAL Auto Clips", "root")
        return self.svc

    def dfolder(self, name):
        if name not in self.ids:
            self.ids[name] = folder(self.drive(), name, self.root)
        return self.ids[name]

    def save(self):
        SEEN.write_text(json.dumps(sorted(self.seen), ensure_ascii=False), encoding="utf-8")
        INIT.write_text(json.dumps(sorted(self.init), ensure_ascii=False), encoding="utf-8")

    def scan(self, folders, urgent_only=False):
        now, uploaded = time.time(), False
        for w in folders:
            if urgent_only and not w.get("urgent"):
                continue
            d = Path(w["path"])
            if w.get("urgent"):
                d.mkdir(parents=True, exist_ok=True)
            files = videos(d)
            key = str(d).lower()
            if self.first_run or key not in self.init:  # a newly watched folder: remember what is already there
                self.seen |= {str(f) for f in files}
                self.init.add(key)
                self.save()
                log(f"Watching {d}: {len(files)} old videos remembered (not uploaded).")
                continue
            settle = float(w.get("settle_min", SETTLE_MIN)) * 60
            todo = [f for f in files if str(f) not in self.seen and now - f.stat().st_mtime > settle]
            for f in sorted(todo, key=lambda p: p.stat().st_mtime):
                if self.upload(f, w["drive"]):
                    uploaded = True
                else:
                    break
        self.first_run = False
        return uploaded

    def upload(self, f: Path, drive_folder):
        from googleapiclient.http import MediaFileUpload
        try:
            req = self.drive().files().create(body={"name": f.name, "parents": [self.dfolder(drive_folder)]},
                                              fields="id", media_body=MediaFileUpload(
                                                  str(f), chunksize=32 * 1024 * 1024, resumable=True))
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            self.seen.add(str(f))
            self.save()
            log(f"Uploaded {f.name} ({f.stat().st_size // 1048576} MB) -> {drive_folder}")
            self.kick()
            return True
        except Exception as e:
            log(f"Upload failed {f.name}: {e}")
            return False

    def kick(self):
        """Tell the cloud to start now (instead of waiting for its timer)."""
        import io, urllib.request
        from googleapiclient.http import MediaIoBaseDownload
        try:
            q = f"name = 'laptop_kick.json' and '{self.root}' in parents and trashed = false"
            found = self.drive().files().list(q=q, fields="files(id)").execute().get("files", [])
            if not found:
                return
            buf = io.BytesIO()
            dl = MediaIoBaseDownload(buf, self.drive().files().get_media(fileId=found[0]["id"]))
            done = False
            while not done:
                _, done = dl.next_chunk()
            k = json.loads(buf.getvalue().decode("utf-8"))
            req = urllib.request.Request(k["url"], data=json.dumps({"update_id": 0, "kick": "upload"}).encode(),
                                         headers={"Content-Type": "application/json",
                                                  # Cloudflare refuses Python's default "Python-urllib" name (403)
                                                  "User-Agent": "HELAL-laptop-uploader/1.0",
                                                  "X-Telegram-Bot-Api-Secret-Token": k["key"]}, method="POST")
            urllib.request.urlopen(req, timeout=30).read()
            log("Cloud told to start now")
        except Exception as e:
            log(f"Kick failed (the cloud timer will pick it up): {e}")

    def fetch_ready(self, folders):
        """Finished urgent videos -> "<urgent folder>\\এডিট করা" on the laptop, then removed from Drive."""
        from googleapiclient.http import MediaIoBaseDownload
        urgent = [w for w in folders if w.get("urgent")]
        if not urgent:
            return
        try:
            fid = self.dfolder("11_Urgent_Edited_For_Laptop")
            files = self.drive().files().list(q=f"'{fid}' in parents and trashed = false",
                                              fields="files(id,name)").execute().get("files", [])
        except Exception as e:
            log(f"Ready check failed: {e}")
            return
        out_dir = Path(urgent[0]["path"]) / "এডিট করা"
        for f in files:
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / f["name"]
                with open(dest, "wb") as fh:
                    dl = MediaIoBaseDownload(fh, self.drive().files().get_media(fileId=f["id"]),
                                             chunksize=32 * 1024 * 1024)
                    done = False
                    while not done:
                        _, done = dl.next_chunk()
                self.drive().files().delete(fileId=f["id"]).execute()
                log(f"Edited urgent video saved: {dest}")
            except Exception as e:
                log(f"Download of {f['name']} failed: {e}")


def upload_once(up):
    """upload_once.json next to this script: [[file path, Drive folder name], ...] uploaded one time, then the
    list is removed (used by Claude for tests and for videos the teacher asks to send by hand)."""
    p = HERE / "upload_once.json"
    if not p.exists():
        return
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        p.unlink()
        for path, drive_folder in items:
            f = Path(path)
            if f.is_file():
                up.upload(f, drive_folder)
    except Exception as e:
        log(f"upload_once failed: {e}")


def main():
    start = time.time()
    folders = watched()
    up = Uploader()
    upload_once(up)
    up.scan(folders)
    up.fetch_ready(folders)
    if not any(w.get("urgent") for w in folders):
        return
    while time.time() - start < WATCH_URGENT_MIN * 60:  # urgent videos: picked up within about a minute
        time.sleep(60)
        try:
            up.scan(folders, urgent_only=True)
            if int(time.time() - start) % 300 < 60:
                up.fetch_ready(folders)
        except Exception as e:
            log(f"Urgent check error: {e}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"Error: {e}")
