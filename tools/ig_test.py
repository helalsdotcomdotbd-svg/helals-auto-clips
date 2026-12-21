"""Why does Instagram refuse some long clips? Uploads clips to Instagram WITHOUT publishing them (an unpublished
upload is never visible and expires by itself) and prints which versions Instagram accepts.
Posts nothing, saves nothing, sends nothing. Usage: python tools/ig_test.py CLIP_ID [CLIP_ID ...]"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import requests  # noqa: E402

import publish as pub  # noqa: E402
from common import WORK  # noqa: E402
from drive import Drive  # noqa: E402


def probe(p):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                   "format=duration,bit_rate:stream=codec_name,width,height,r_frame_rate,bit_rate,"
                                   "profile,pix_fmt,sample_rate,duration", "-of", "json", str(p)],
                                  capture_output=True, text=True).stdout)
    return " / ".join(",".join(f"{k}={v}" for k, v in s.items()) for s in j["streams"])


def encode(src, name, side, crf, maxrate):
    out = src.with_name(f"{src.stem}_{name}.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf",
                    f"scale='if(gt(iw,ih),min({side},iw),-2)':'if(gt(iw,ih),-2,min({side},ih))',fps=30,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-crf", str(crf),
                    "-maxrate", f"{maxrate}k", "-bufsize", f"{maxrate * 2}k", "-g", "60",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                    str(out)], check=True)
    return out


def try_upload(video, page, ig):
    """Upload only. There is deliberately no media_publish call here."""
    token = pub.page_token(pub.FB_STATE, page)
    r = requests.post(f"{pub.FB_API}/{ig}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                        "caption": "test", "access_token": token}, timeout=60)
    if not r.ok:
        return f"container refused {r.status_code}"
    cont = r.json()["id"]
    t = time.time()
    with open(video, "rb") as f:
        r = requests.post(f"https://rupload.facebook.com/ig-api-upload/v21.0/{cont}",
                          headers={"Authorization": f"OAuth {token}", "offset": "0",
                                   "file_size": str(video.stat().st_size)}, data=f, timeout=600)
    took = f"{time.time() - t:.0f} s"
    if not r.ok:
        return f"UPLOAD FAILED {r.status_code} after {took}: {r.text[:200]}"
    for _ in range(30):
        st = requests.get(f"{pub.FB_API}/{cont}", params={"fields": "status_code,status", "access_token": token},
                          timeout=60).json()
        if st.get("status_code") != "IN_PROGRESS":
            break
        time.sleep(10)
    return f"upload ok in {took}, status {st.get('status_code')}"


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    drive = Drive()
    _, state = drive.read_state()
    pub.FB_STATE = state
    page, ig = next(iter(pub.instagram_accounts(state).items()))
    for cid in sys.argv[1:]:
        c = state["clips"].get(cid)
        if not c:
            print(cid, "not in state")
            continue
        try:
            src = drive.download(c["file_id"], WORK / f"igtest_{cid}.mp4")
        except Exception as e:
            print(cid, "not in Drive:", type(e).__name__)
            continue
        print(f"== {cid} {c['seg']['kind']} {src.stat().st_size / 1e6:.1f} MB {probe(src)}", flush=True)
        versions = [("original", src), ("original again", src),
                    ("1920 re-encoded", encode(src, "a", 1920, 23, 5000)),
                    ("1280 small", encode(src, "b", 1280, 24, 2000)), ("original 3rd", src)]
        for name, v in versions:
            try:
                res = try_upload(v, page, ig)
            except Exception as e:  # never print the error text: it can hold a link with the login in it
                res = f"error {type(e).__name__}"
            print(f"   {name}: {v.stat().st_size / 1e6:.1f} MB -> {res}", flush=True)


if __name__ == "__main__":
    main()
