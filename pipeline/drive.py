"""Google Drive folders used as the inbox and the clip queue."""
import io, json, time
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from common import CFG, google_creds, log

FOLDER = "application/vnd.google-apps.folder"


class Drive:
    def __init__(self):
        self.svc = build("drive", "v3", credentials=google_creds(), cache_discovery=False)
        self.root = self._folder(CFG["drive_root_folder"], None)
        self._rename_old_folders()
        self.ids = {k: self._folder(CFG[k], self.root)
                    for k in ("drive_inbox", "drive_clips", "drive_posted", "drive_rejected", "drive_processed",
                          "drive_moments", "drive_edit_copies", "drive_talk_inbox", "drive_urgent",
                          "drive_urgent_ready", "drive_student_inbox") if k in CFG}
        if CFG.get("drive_ready"):
            self.ids["drive_ready"] = self._folder(CFG["drive_ready"], self.root)
        self._sweep_old_folders()

    def _find(self, name, parent):
        safe = name.replace("'", "\\'")
        return self._q(f"name = '{safe}' and mimeType = '{FOLDER}' and trashed = false and '{parent}' in parents")

    def _rename_old_folders(self):
        """The inbox folders got clear Bangla names (the teacher also uploads from the phone's Drive app).
        The first run renames the old English folder, so its id and contents stay."""
        for key, old in CFG.get("drive_old_names", {}).items():
            if key in CFG and not self._find(CFG[key], self.root):
                found = self._find(old, self.root)
                if found:
                    log(f"Renaming Drive folder {old} -> {CFG[key]}")
                    self.svc.files().update(fileId=found[0]["id"], body={"name": CFG[key]}, fields="id").execute()

    def _sweep_old_folders(self):
        """An old uploader (laptop) may still create a folder with the old name: move what it put there into
        the new folder and remove the empty old one."""
        for key, old in CFG.get("drive_old_names", {}).items():
            if key not in self.ids:
                continue
            for f in self._find(old, self.root):
                for item in self._q(f"'{f['id']}' in parents and trashed = false"):
                    self.svc.files().update(fileId=item["id"], addParents=self.ids[key],
                                            removeParents=f["id"], fields="id").execute()
                    log(f"Moved {item['name']} from old folder {old} -> {CFG[key]}")
                self.svc.files().update(fileId=f["id"], body={"trashed": True}, fields="id").execute()

    def _q(self, q, order="createdTime"):
        out, token = [], None
        while True:
            r = self.svc.files().list(q=q, orderBy=order, pageToken=token, pageSize=100,
                                      fields="nextPageToken, files(id,name,mimeType,size,createdTime)").execute()
            out += r.get("files", [])
            token = r.get("nextPageToken")
            if not token:
                return out

    def _folder(self, name, parent):
        safe = name.replace("'", "\\'")
        q = f"name = '{safe}' and mimeType = '{FOLDER}' and trashed = false"
        q += f" and '{parent}' in parents" if parent else " and 'root' in parents"
        found = self._q(q)
        if found:
            return found[0]["id"]
        meta = {"name": name, "mimeType": FOLDER, "parents": [parent] if parent else ["root"]}
        log(f"Creating Drive folder: {name}")
        return self.svc.files().create(body=meta, fields="id").execute()["id"]

    def list(self, key, video_only=False):
        """Files in a folder. For videos, sub-folders are searched too (Zoom saves each
        meeting in its own folder), oldest first."""
        parents, out = [self.ids[key]], []
        while parents:
            pid = parents.pop()
            q = f"'{pid}' in parents and trashed = false"
            if not video_only:
                return self._q(q)
            for f in self._q(q):
                if f["mimeType"] == FOLDER:
                    parents.append(f["id"])
                elif f["mimeType"].startswith("video/"):
                    out.append(f)
        return sorted(out, key=lambda f: f.get("createdTime", ""))

    def download(self, file_id, dest: Path):
        req = self.svc.files().get_media(fileId=file_id)
        with open(dest, "wb") as f:
            dl = MediaIoBaseDownload(f, req, chunksize=64 * 1024 * 1024)
            done = False
            while not done:
                _, done = dl.next_chunk()
        return dest

    def upload(self, path: Path, key, mime):
        media = MediaFileUpload(str(path), mimetype=mime, resumable=True)
        body = {"name": path.name, "parents": [self.ids[key]]}
        return self.svc.files().create(body=body, media_body=media, fields="id").execute()["id"]

    def move(self, file_id, to_key):
        parents = self.svc.files().get(fileId=file_id, fields="parents").execute().get("parents", [])
        self.svc.files().update(fileId=file_id, addParents=self.ids[to_key],
                                removeParents=",".join(parents), fields="id").execute()

    def read_state(self, name="bot_state.json"):
        safe = name.replace("'", "\\'")
        found = self._q(f"name = '{safe}' and '{self.root}' in parents and trashed = false")
        if not found:
            return None, {}
        fid = found[0]["id"]
        buf = io.BytesIO()
        dl = MediaIoBaseDownload(buf, self.svc.files().get_media(fileId=fid))
        done = False
        while not done:
            _, done = dl.next_chunk()
        return fid, json.loads(buf.getvalue().decode("utf-8") or "{}")

    def write_state(self, fid, data, tmp: Path, name="bot_state.json"):
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        media = MediaFileUpload(str(tmp), mimetype="application/json")
        if fid:
            for attempt in range(4):  # Drive sometimes answers 500 for a moment
                try:
                    self.svc.files().update(fileId=fid, media_body=media).execute()
                    return fid
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(5 * (attempt + 1))
        return self.svc.files().create(body={"name": name, "parents": [self.root]},
                                       media_body=media, fields="id").execute()["id"]

    def delete(self, file_id):
        """Delete for good (Drive's trash would still use storage). Only used on files this system made
        or that were already turned into clips."""
        self.svc.files().delete(fileId=file_id).execute()

    def storage(self):
        """(used, limit) in bytes; limit 0 = unlimited."""
        q = self.svc.about().get(fields="storageQuota").execute()["storageQuota"]
        return int(q.get("usage", 0)), int(q.get("limit", 0) or 0)
