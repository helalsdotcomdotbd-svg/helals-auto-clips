import json, os, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))
# All keys can come from one GitHub secret APP_SECRETS (JSON), or from separate secrets.
if os.environ.get("APP_SECRETS"):
    for _k, _v in json.loads(os.environ["APP_SECRETS"]).items():
        if _v and not os.environ.get(_k):
            os.environ[_k] = str(_v)

WORK = Path(os.environ.get("WORK_DIR", ROOT / "work"))
WORK.mkdir(parents=True, exist_ok=True)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/youtube.upload",
]


def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def google_creds():
    """Google login (Drive + YouTube) from a saved refresh token in env secrets."""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=GOOGLE_SCOPES,
    )
    creds.refresh(Request())
    return creds
