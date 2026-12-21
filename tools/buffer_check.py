"""Checks TikTok posting through Buffer without publishing anything: finds the TikTok channel, uploads a made-up
test clip, puts it in Buffer's line five days ahead, reads its status and deletes it again."""
import datetime
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import publish as pub  # noqa: E402

clip = Path("/tmp/buffer_test.mp4")
# noise at a high bitrate: bigger than one upload part (50 MB), so the upload in parts is checked too
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30,noise=alls=60:allf=t",
                "-f", "lavfi", "-i", "sine=440", "-t", "20", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "26M",
                "-minrate", "26M", "-maxrate", "26M", "-bufsize", "26M", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(clip)], check=True)
print("test clip MB:", round(clip.stat().st_size / 1e6, 1))
org, channel = pub.buffer_tiktok_channel()
print("TikTok channel found")
asset = pub.buffer_upload(clip, org)
print("upload OK")
due = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=5)
post = pub.buffer_schedule(channel, asset, 'সিস্টেম পরীক্ষা "test"\n\n#test', due)
print("scheduled OK")
try:
    print("status:", pub.buffer_post_status(post))
finally:
    print("deleted:", pub.buffer_query("mutation { deletePost(input: { id: %s }) { __typename } }" % json.dumps(post)))
