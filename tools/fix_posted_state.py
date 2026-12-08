"""One-off repair (2026-12-08): the 7 PM BD post of clip 2611242013r6 went out on every platform, but a
Telegram connection reset stopped run.py before it saved the state, so the clip still looked approved.
Mark it posted with its links so it is never posted twice."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
from common import WORK  # noqa: E402
from drive import Drive  # noqa: E402

CID = "2611242013r6"
LINKS = {"YouTube": "https://youtube.com/shorts/sCe_WPlvvNQ",
         "Facebook": "https://facebook.com/reel/1445932767703466",
         "Facebook 2": "https://facebook.com/reel/1123049274034140",
         "Instagram": "https://www.instagram.com/reel/DgsIvF2Sw6Y/",
         "TikTok": "tiktok:v_inbox_file~v2.7716927959895132181"}
drive = Drive()
sid, state = drive.read_state()
c = state["clips"].get(CID)
if not c:
    sys.exit("clip not found")
print("before:", c.get("status"), c.get("links"), state.get("last_slot"))
if c.get("status") != "posted":
    c["status"] = "posted"
    c["posted_at"] = time.time()
    c.pop("now", None)
    c.setdefault("links", {}).update(LINKS)
    if (state.get("last_slot") or "") < "2026-12-08 19:00":
        state["last_slot"] = "2026-12-08 19:00"
    drive.write_state(sid, state, WORK / "state.json")
    print("fixed: marked posted")
else:
    print("already posted, nothing to do")
