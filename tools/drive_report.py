"""Read-only report: what is using the Google Drive space. Run from the pipeline folder."""
import sys
sys.path.insert(0, ".")
from common import CFG
from drive import Drive

MB = 1024 * 1024
d = Drive()
q = d.svc.about().get(fields="storageQuota,user(emailAddress)").execute()["storageQuota"]
lim, use = int(q.get("limit", 0) or 0), int(q.get("usage", 0))
ind, trash = int(q.get("usageInDrive", 0)), int(q.get("usageInDriveTrash", 0))
print(f"TOTAL used {use / MB / 1024:.2f} GB of {lim / MB / 1024:.2f} GB ({use * 100 // max(lim, 1)}%)")
print(f"  Drive files {ind / MB / 1024:.2f} GB (of which trash {trash / MB / 1024:.2f} GB)")
print(f"  Gmail + Google Photos {(use - ind) / MB / 1024:.2f} GB")


def all_files(q, fields="id,name,size,createdTime,parents,mimeType,trashed"):
    out, tok = [], None
    while True:
        r = d.svc.files().list(q=q, fields=f"nextPageToken,files({fields})", pageSize=1000, pageToken=tok,
                               spaces="drive").execute()
        out += r.get("files", [])
        tok = r.get("nextPageToken")
        if not tok:
            return out


print("\nOUR FOLDERS")
for key, fid in d.ids.items():
    fs = d.list(key, video_only=True)
    size = sum(int(f.get("size", 0)) for f in fs)
    old = min((f.get("createdTime", "") for f in fs), default="-")
    print(f"  {CFG[key]:32s} {len(fs):4d} videos {size / MB:9.0f} MB  oldest {old[:10]}")

mine = all_files("'me' in owners and trashed = false")
names = {f["id"]: f["name"] for f in all_files("mimeType = 'application/vnd.google-apps.folder' and trashed = false",
                                               "id,name")}
tot = sum(int(f.get("size", 0)) for f in mine)
print(f"\nALL MY DRIVE FILES: {len(mine)} files, {tot / MB / 1024:.2f} GB")
by = {}
for f in mine:
    p = names.get((f.get("parents") or [""])[0], "(top level / other)")
    by.setdefault(p, [0, 0])
    by[p][0] += 1
    by[p][1] += int(f.get("size", 0))
print("BY FOLDER (biggest first)")
for p, (n, s) in sorted(by.items(), key=lambda x: -x[1][1])[:25]:
    print(f"  {s / MB:9.0f} MB  {n:5d} files  {p}")
print("BIGGEST FILES")
for f in sorted(mine, key=lambda f: -int(f.get("size", 0)))[:25]:
    print(f"  {int(f.get('size', 0)) / MB:8.0f} MB  {f['createdTime'][:10]}  {names.get((f.get('parents') or [''])[0], '?')} / {f['name']}")
tr = all_files("trashed = true and 'me' in owners")
print(f"\nTRASH: {len(tr)} files, {sum(int(f.get('size', 0)) for f in tr) / MB:.0f} MB")

# posting queue
_, st = d.read_state()
from collections import Counter
cnt = Counter(c["status"] for c in st.get("clips", {}).values())
appr = [c for c in st.get("clips", {}).values() if c["status"] == "approved"]
print("\nCLIPS BY STATUS:", dict(cnt))
print("APPROVED QUEUE:", len(appr), "(short:", sum(c["seg"]["kind"] == "short" for c in appr),
      "long:", sum(c["seg"]["kind"] == "long" for c in appr), ") posts/day:", len(CFG.get("post_times_bd", [])))
print("last_slot:", st.get("last_slot"))
print("ERROR CLIPS:")
for cid, c in sorted(st.get("clips", {}).items()):
    if c["status"] == "error":
        print(" ", cid, c.get("created"), c["seg"].get("kind"), "file" if c.get("file_id") else "NO-FILE",
              "msg" if c.get("msg_id") else "NO-MSG", "links:", ",".join((c.get("links") or {}).keys()))
