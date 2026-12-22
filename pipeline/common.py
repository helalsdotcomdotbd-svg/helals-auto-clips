import json, os, socket, time

socket.setdefaulttimeout(300)  # a stuck Google/Telegram connection must never hang the whole run
START = time.time()

import subprocess as _sp
_sp_run = _sp.run


BUSY_HOOK = None  # set by run.py: posts a video whose posting time came while a long render is running


def _run_with_timeout(cmd, *a, **kw):
    """2026-12-07: one ffmpeg hung for 3 hours and blocked every other job (posting too). Any ffmpeg/ffprobe
    call without its own time limit now stops after 40 minutes, so that clip fails and the run goes on.
    2026-12-19: while a long ffmpeg render runs, BUSY_HOOK is called every minute, so a posting time that comes
    during the render is kept (before, the 12:00 video went out at 15:44 behind a long edit)."""
    is_ff = isinstance(cmd, (list, tuple)) and cmd and os.path.basename(str(cmd[0])) in ("ffmpeg", "ffprobe")
    if is_ff and "timeout" not in kw:
        kw["timeout"] = 2400
    if not (is_ff and BUSY_HOOK and not a and "input" not in kw and os.path.basename(str(cmd[0])) == "ffmpeg"):
        return _sp_run(cmd, *a, **kw)
    timeout, check = kw.pop("timeout"), kw.pop("check", False)
    if kw.pop("capture_output", False):
        kw["stdout"], kw["stderr"] = _sp.PIPE, _sp.PIPE
    end = time.time() + timeout
    with _sp.Popen(cmd, **kw) as p:
        while True:
            try:
                out, err = p.communicate(timeout=max(1, min(60, end - time.time())))
                break
            except _sp.TimeoutExpired:
                if time.time() >= end:
                    p.kill()
                    p.communicate()
                    raise _sp.TimeoutExpired(cmd, timeout)
                try:
                    BUSY_HOOK()
                except Exception as e:
                    print(f"busy hook failed: {e}", flush=True)
    res = _sp.CompletedProcess(cmd, p.returncode, out, err)
    if check:
        res.check_returncode()
    return res


_sp.run = _run_with_timeout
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
BRAND_BN = "হেলাল'স ইংলিশ সেন্টার"   # approved by the teacher 2026-11-29
_BN_SUFFIX = {"এ": "-এ", "ে": "-এ", "র": "-এর", "ের": "-এর", "এর": "-এর", "কে": "-কে"}
_BN_SUFFIX_BN = {"এ": "ে", "ে": "ে", "র": "ের", "ের": "ের", "এর": "ের", "কে": "কে"}
_EN = _re.compile(r"(?i)(?<![#\w])hel+al[\s'’`ʼ]*s?\s*[-–]?\s*english\s*cent(?:re|er)\b(?:\s*[-–]\s*(এর|এ|র|কে|ের|ে))?")
_BN = _re.compile(r"হেলা?ল[\s'’`ʼ]*(?:স|সের|এর|ের)?\s*(?:ইংলিশ|ইংলিস|ইংরেজি)\s*(?:সেন্টার|সেন্টর|সেন্টা র)(\s?এর|ের|এ|ে|র|কে)?")
_TAG = _re.compile(r"(?i)#hel+al'?s?english(?:centre|center)\b")
_HAS_BN = _re.compile(r"[\u0980-\u09FF]")


def fix_brand(text):
    """Write the centre's name one correct way: Bangla text gets the approved Bangla spelling,
    English text gets "HELAL'S English Centre", hashtags stay #HELALSEnglishCentre."""
    if not isinstance(text, str) or not text:
        return text
    text = _TAG.sub("#HELALSEnglishCentre", text)
    if _HAS_BN.search(text):
        sub = lambda m: BRAND_BN + _BN_SUFFIX_BN.get((m.group(1) or "").strip(), "")
        text = _EN.sub(sub, text)
        text = _BN.sub(sub, text)
    else:
        text = _EN.sub(lambda m: BRAND, text)
    return text


def fix_brand_seg(seg):
    for k, v in list(seg.items()):
        if isinstance(v, str):
            seg[k] = fix_brand(v)
        elif isinstance(v, list) and all(isinstance(x, str) for x in v):
            seg[k] = [fix_brand(x) for x in v]
    for k in ("tags", "hashtags"):  # only Bangla or English: the AI once added a Hindi (Devanagari) tag
        if isinstance(seg.get(k), list):
            seg[k] = [x for x in seg[k] if isinstance(x, str) and not _OTHER_SCRIPT.search(x)]
    return seg


def foreign_letters(x):
    """Letters that are not Bangla, English or Arabic (Quran words) in a text or a list of texts."""
    if isinstance(x, (list, tuple)):
        return any(foreign_letters(i) for i in x)
    return any(ch.isalpha() and ord(ch) > 0x24F and not 0x980 <= ord(ch) <= 0x9FF and not 0x600 <= ord(ch) <= 0x6FF
               and ord(ch) < 0x1F000 for ch in x or "")


_OTHER_SCRIPT = _re.compile(r"[^\u0000-\u024F\u0980-\u09FF\u2000-\u206F\u200c\u200d\s]")
