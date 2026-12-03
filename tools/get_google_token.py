"""One-time: sign in with the Google account that owns the YouTube channel
and the Drive folder. Writes APP_SECRETS.txt: copy ALL of it into a GitHub
secret named APP_SECRETS, then delete the file.

Usage:  python get_google_token.py path\\to\\client_secret.json
"""
import json, os, sys
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/drive",
          "https://www.googleapis.com/auth/youtube.upload",
          # read-only, for the daily analytics report (views, how long people watch)
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1] if len(sys.argv) > 1 else "client_secret.json", SCOPES)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
data = {"GOOGLE_CLIENT_ID": creds.client_id, "GOOGLE_CLIENT_SECRET": creds.client_secret,
        "GOOGLE_REFRESH_TOKEN": creds.refresh_token}
out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")), "APP_SECRETS.txt")
with open(out, "w", encoding="utf-8") as f:
    f.write(json.dumps(data))
print("Saved:", out)
