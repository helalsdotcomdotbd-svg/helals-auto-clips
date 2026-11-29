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


# ---------- the centre's name: always one exact spelling ----------
import re as _re

BRAND = "HELAL'S English Centre"
_BN_SUFFIX = {"এ": "-এ", "ে": "-এ", "র": "-এর", "ের": "-এর", "এর": "-এর", "কে": "-কে"}
_EN = _re.compile(r"(?i)(?<![#\w])hel+al[\s'’`ʼ]*s?\s*[-–]?\s*english\s*cent(?:re|er)\b")
_BN = _re.compile(r"হেলা?ল[\s'’`ʼ]*(?:স|সের|এর|ের)?\s*(?:ইংলিশ|ইংলিস|ইংরেজি)\s*(?:সেন্টার|সেন্টর|সেন্টা র)(ের|এর|এ|ে|র|কে)?")
_TAG = _re.compile(r"(?i)#hel+al'?s?english(?:centre|center)\b")


def fix_brand(text):
    """Replace every spelling of the centre's name (English or Bangla) with the one correct form."""
    if not isinstance(text, str) or not text:
        return text
    text = _TAG.sub("#HELALSEnglishCentre", text)
    text = _EN.sub(BRAND, text)
    text = _BN.sub(lambda m: BRAND + _BN_SUFFIX.get(m.group(1) or "", ""), text)
    return text


def fix_brand_seg(seg):
    for k, v in list(seg.items()):
        if isinstance(v, str):
            seg[k] = fix_brand(v)
        elif isinstance(v, list) and all(isinstance(x, str) for x in v):
            seg[k] = [fix_brand(x) for x in v]
    return seg
