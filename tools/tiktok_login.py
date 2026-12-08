"""One-time TikTok login. The TikTok app's keys are in Drive "HELAL Auto Clips/tiktok_app.json"
({"client_key", "client_secret", "redirect_uri"}). Run with the ?code=... value TikTok put in the address bar
after the teacher pressed Authorize: it is exchanged for a refresh token, saved as Drive tiktok_login.json
(read by the pipeline). Without a code it prints the authorize link to open."""
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests  # noqa: E402

from common import WORK  # noqa: E402
from drive import Drive  # noqa: E402

drive = Drive()
app_id, app = drive.read_state("tiktok_app.json")
if os.environ.get("TT_APP", "").strip():  # one-time: app keys passed in, saved to Drive (never printed)
    import json
    app = json.loads(os.environ["TT_APP"])
    drive.write_state(app_id, app, WORK / "tt_app.json", name="tiktok_app.json")
    print("Saved tiktok_app.json")
if not app.get("client_key"):
    sys.exit("Drive tiktok_app.json missing")
code = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("TT_CODE", "")).strip()
if not code:
    print("https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode({
        "client_key": app["client_key"], "response_type": "code", "scope": "user.info.basic,video.upload,video.publish",
        "redirect_uri": app["redirect_uri"], "state": "helal"}))
    sys.exit(0)
code = urllib.parse.unquote(code)
r = requests.post("https://open.tiktokapis.com/v2/oauth/token/", data={
    "client_key": app["client_key"], "client_secret": app["client_secret"], "code": code,
    "grant_type": "authorization_code", "redirect_uri": app["redirect_uri"]},
    headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=60)
d = r.json()
if not d.get("refresh_token"):
    sys.exit(f"TikTok answered: {str(d)[:300]}")
fid, _ = drive.read_state("tiktok_login.json")
drive.write_state(fid, {"client_key": app["client_key"], "client_secret": app["client_secret"],
                        "refresh_token": d["refresh_token"], "scope": d.get("scope", ""),
                        "open_id": d.get("open_id", "")}, WORK / "tt_login.json", name="tiktok_login.json")
print("Saved TikTok login. Scopes:", d.get("scope"))
