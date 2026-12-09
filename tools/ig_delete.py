"""Delete the Instagram posts the teacher chose to delete (2026-12-09 decision card). Reads cleanup_actions.json."""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests
from publish import page_token
A = json.loads(Path("cleanup_actions.json").read_text())
pt = page_token({}, "762856780236227")
items = A["instagram"][: int(os.environ.get("IG_LIMIT", "999"))]
for it in items:
    r = requests.delete(f"https://graph.facebook.com/v21.0/{it['id']}", params={"access_token": pt}, timeout=60)
    print(it["code"], it["id"], r.status_code, r.text[:200], flush=True)
    if not r.ok and it is items[0]:
        break
    time.sleep(1)
print("DONE")
