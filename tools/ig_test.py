"""Does Instagram accept these clips? Runs the real upload steps of the system but WITHOUT publishing (an unpublished
upload is never visible and expires by itself). Posts nothing, saves nothing, sends nothing.
Usage: python tools/ig_test.py CLIP_ID [CLIP_ID ...]   (or push the ids in .ig_test_trigger on a claude/** branch)"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import publish as pub  # noqa: E402
from common import WORK  # noqa: E402
from drive import Drive  # noqa: E402

WORK.mkdir(parents=True, exist_ok=True)
drive = Drive()
_, state = drive.read_state()
pub.FB_STATE = state
page, ig = next(iter(pub.instagram_accounts(state).items()))
bad = 0
for cid in sys.argv[1:]:
    t = time.time()
    try:
        src = drive.download(state["clips"][cid]["file_id"], WORK / f"igtest_{cid}.mp4")
        print(f"== {cid}: {pub._seconds(src):.0f} s, {src.stat().st_size / 1e6:.1f} MB", flush=True)
        pub._ig_upload_any(src, "test", page, ig)
        print(f"   ACCEPTED after {time.time() - t:.0f} s (not published)", flush=True)
    except Exception as e:  # never print the error text: it can hold a link with the login in it
        bad += 1
        print(f"   FAILED: {type(e).__name__}", flush=True)
sys.exit(1 if bad else 0)
