"""The teacher's own talking videos (iPhone, face to camera): sound, picture and graphics in the style the
teacher approved on 2026-12-07 ("sample v4" + the additions approved the same day):
  - AI voice isolation (DeepFilterNet3) removes ALL background noise BEFORE any gain, then the voice is made a bit
    louder (highpass -> gain -> gate -> compressor -> limiter)
  - 3-5 s hook from the teacher's own words with big moving Bangla text, then a short brand intro
  - jump cuts (pauses, fillers, restarts removed), light zooms that change at cuts
  - light background blur behind the speaker
  - full Bangla captions with gold key words, lower third "হেলাল উদ্দিন · Founder, HELAL'S English Centre"
  - pop-up cards (tick cards, badges, animated English sentences), WhatsApp end screen
  - Islamic / Quran topics: a low, vocal-only nasheed under the voice (never instrument music)
Everything is System B (Deep Green, Brand Green, Gold only for accents/CTA, Noto Sans Bengali, reverse logo).
"""
import json, math, re, subprocess, wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common import CFG, ROOT, WORK, log

W, H, FPS = 1080, 1920, 30
SR = 48000
A = ROOT / "assets"
FB = str(A / "fonts" / "NotoSansBengali-Bold.ttf")
FS = str(A / "fonts" / "NotoSansBengali-SemiBold.ttf")
FE = str(A / "fonts" / "NotoSans-Bold.ttf")
DG, BG, GOLD, WHITE = (20, 63, 36), (26, 95, 50), (244, 198, 77), (255, 255, 255)
INTRO, END = 1.8, 3.0
NASHEED = A / "audio" / "nasheed.mp3"
LATIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’.,?!:\-]*(?:\s+[A-Za-z0-9][A-Za-z0-9'’.,?!:\-]*)*")


def run(cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


# ======================================================================= sound
def _wav_read(p):
    with wave.open(str(p)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        return a.reshape(-1, w.getnchannels()).mean(1) if w.getnchannels() > 1 else a


def _wav_write(p, a, ch=1):
    with wave.open(str(p), "w") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())


def loudness(p):
    """Integrated loudness (LUFS) of a sound file."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    return float(m[-1]) if m else -30.0


def denoise(raw_wav: Path, out_wav: Path):
    """DeepFilterNet3 voice isolation (the only method the teacher accepted: 'no background noise at all')."""
    import torch
    from df.enhance import enhance, init_df
    model, st, _ = init_df()  # DeepFilterNet3 (downloaded once into ~/.cache/DeepFilterNet)
    a = _wav_read(raw_wav)
    assert st.sr() == SR
    piece, ov = 30 * SR, SR // 2  # 30 s pieces with a 0.5 s cross-fade keep memory small
    out = np.zeros_like(a)
    pos = 0
    fade = np.linspace(0, 1, ov, dtype=np.float32)
    while pos < len(a):
        lo = max(0, pos - ov)
        x = torch.from_numpy(a[lo:pos + piece].copy())[None]
        y = enhance(model, st, x).squeeze(0).numpy()
        if lo < pos:  # cross-fade the overlap with what is already there
            n = min(ov, len(y))
            out[lo:lo + n] = out[lo:lo + n] * (1 - fade[:n]) + y[:n] * fade[:n]
            out[lo + n:lo + len(y)] = y[n:]
        else:
            out[lo:lo + len(y)] = y
        pos += piece
    _wav_write(out_wav, out)
    return out_wav


def clean_voice(src: Path, out_wav: Path):
    """iPhone sound -> clean, a little louder voice (v4 chain: DeepFilterNet BEFORE gain, then gate)."""
    raw = WORK / "talk_raw.wav"
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-vn", "-ac", "1", "-ar", SR, raw])
    dfw = WORK / "talk_df.wav"
    log("  voice: AI noise removal (DeepFilterNet3)")
    denoise(raw, dfw)
    raw.unlink(missing_ok=True)
    gain = max(0.0, min(30.0, float(CFG.get("talk_voice_lufs", -15)) - loudness(dfw)))
    chain = (f"highpass=f=100:p=2,highpass=f=100:p=2,volume={gain:.1f}dB,"
             "agate=threshold=0.02:ratio=6:range=0.003:attack=4:release=180:knee=4,"
             "acompressor=threshold=-22dB:ratio=3:attack=8:release=150:makeup=4,alimiter=limit=0.89:level=false")
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", dfw, "-af", chain, "-ar", SR, "-ac", 1, out_wav])
    dfw.unlink(missing_ok=True)
    log(f"  voice: +{gain:.0f} dB, now {loudness(out_wav):.1f} LUFS")
    return out_wav


def speech_chunks(voice_wav: Path, max_len=4.0):
    """Speech pieces (start, end) between pauses, long ones split at their quietest moment."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(voice_wav), "-af",
                        "silencedetect=noise=-40dB:d=0.22", "-f", "null", "-"], capture_output=True, text=True)
    st = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", p.stderr)]
    en = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", p.stderr)]
    a = _wav_read(voice_wav)
    total = len(a) / SR
    pauses = list(zip(st, en + [total] * (len(st) - len(en))))
    speech, t = [], 0.0
    for s, e in pauses:
        if s - t > 0.15:
            speech.append([t, s])
        t = e
    if total - t > 0.15:
        speech.append([t, total])
    hop = int(0.05 * SR)
    out = []
    for s, e in speech:
        while e - s > max_len:  # split at the quietest 50 ms between 1.5 s and (len - 1.0 s)
            lo, hi = int((s + 1.5) * SR), int((min(e - 1.0, s + max_len)) * SR)
            if hi - lo < hop * 2:
                break
            seg = a[lo:hi]
            n = len(seg) // hop
            en_ = (seg[:n * hop].reshape(n, hop) ** 2).mean(1)
            cut = s + 1.5 + int(np.argmin(en_)) * 0.05 + 0.025
            out.append([round(s, 3), round(cut, 3)])
            s = cut
        out.append([round(s, 3), round(e, 3)])
    return out


def chunk_audio(voice_wav: Path, chunks, folder: Path):
    """Each speech piece as its own small mp3 (Gemini hears each piece separately, so times are exact)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, (s, e) in enumerate(chunks):
        p = folder / f"c{i:03d}.mp3"
        run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, s - 0.05):.3f}",
             "-to", f"{e + 0.08:.3f}", "-i", voice_wav, "-ac", 1, "-ar", 16000, "-b:a", "32k", p])
        paths.append(p)
    return paths


# ======================================================================= picture
def color_filter(src: Path):
    """iPhone records HDR (HLG / Dolby Vision): convert to normal (SDR) colours so faces do not look grey."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=color_transfer,color_primaries", "-of", "json", str(src)], capture_output=True, text=True)
    s = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
    tr = s.get("color_transfer", "")
    if tr in ("arib-std-b67", "smpte2084"):
        return (f"zscale=tin={tr}:pin=bt2020:min=bt2020nc:t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")
    return ""


def _segmenter():
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    model = WORK / "selfie_segmenter.tflite"
    if not model.exists():
        import requests
        model.write_bytes(requests.get(Blur.MODEL_URL, timeout=120).content)
    opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=str(model)),
                                        output_confidence_masks=True, running_mode=vision.RunningMode.IMAGE)
    return mp, vision.ImageSegmenter.create_from_options(opts)


def scene(src: Path, samples=9):
    """What kind of video is this? The teacher (2026-12-13): a class recording (students, a shared PDF/screen) must
    NEVER be blurred - the blur hid the students, the PDF and his own face. Only a real talking-head shot (one person
    big in the picture) gets the background blur, the slow zoom and the 9:16 crop; anything else is shown whole
    (fitted into the 9:16 frame on the brand background), sharp, without zoom.
    Returns {"talking_head": bool, "person": median share of the 9:16 picture that is a person, "landscape": bool}."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(src)],
                       capture_output=True, text=True)
    info = json.loads(r.stdout or "{}")
    st = (info.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    rot = abs(int(float(((st.get("side_data_list") or [{}])[0]).get("rotation", 0) or 0)))
    if rot in (90, 270):
        w, h = h, w
    landscape = w > h
    dur = float((info.get("format") or {}).get("duration") or 0)
    out = {"talking_head": not landscape, "person": None, "landscape": landscape}
    if not dur or not w:
        return out
    try:
        mp, seg = _segmenter()
    except Exception as e:
        log(f"  scene check: no person detector ({e}); {'portrait' if not landscape else 'landscape'} -> "
            f"{'talking head' if not landscape else 'shown whole, no blur'}")
        return out
    import cv2
    shares = []
    for k in range(samples):
        t = dur * (k + 0.5) / samples
        fr = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
                             "-vf", "scale=360:-2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            capture_output=True, timeout=300).stdout
        if not fr:
            continue
        sw = 360
        sh = len(fr) // (sw * 3)
        if sh <= 0:
            continue
        img = np.frombuffer(fr[:sw * sh * 3], np.uint8).reshape(sh, sw, 3)
        cw = min(sw, int(sh * 9 / 16))  # the part a 9:16 crop would show
        x0 = (sw - cw) // 2
        crop = np.ascontiguousarray(img[:, x0:x0 + cw])
        crop = cv2.resize(crop, (256, 456), interpolation=cv2.INTER_AREA)
        m = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop)).confidence_masks[0].numpy_view()
        m = m[..., 0] if m.ndim == 3 else m
        shares.append(float((m > 0.5).mean()))
    try:
        seg.close()
    except Exception:
        pass
    if shares:
        out["person"] = round(float(np.median(shares)), 3)
        out["talking_head"] = out["person"] >= float(CFG.get("talk_head_min_person", 0.18))
    log(f"  scene check: person share {out['person']} landscape={landscape} -> "
        f"{'talking head (blur + zoom)' if out['talking_head'] else 'class/screen video: shown whole, no blur, no zoom'}")
    return out


def prepare(src: Path, voice_wav: Path, out: Path, fit=False):
    """Full-length 1080x1920 30 fps copy with the clean voice. Everything else is made from this file
    (it is also kept in Drive for re-edits and re-posts). fit=True: the whole picture is kept (no crop),
    centred on the brand background (class recordings, screen shares)."""
    bg = CFG.get("colors", {}).get("background", "#143F24").lstrip("#")
    frame = ("scale=1080:1920:force_original_aspect_ratio=decrease:flags=bicubic,"
             f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x{bg}" if fit else
             "scale=1080:1920:force_original_aspect_ratio=increase:flags=bicubic,crop=1080:1920")
    vf = (color_filter(src) + "fps=30," + frame +
          ",eq=contrast=1.04:saturation=1.07:brightness=0.01,setsar=1,format=yuv420p")
    try:
        run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-i", voice_wav, "-map", "0:v:0",
             "-map", "1:a:0", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", 19, "-c:a", "aac",
             "-b:a", "192k", "-shortest", out], timeout=4 * 3600)
    except subprocess.CalledProcessError:  # no zscale in this FFmpeg: plain conversion
        vf = vf.split("format=yuv420p,", 1)[-1] if "zscale" in vf else vf
        run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-i", voice_wav, "-map", "0:v:0",
             "-map", "1:a:0", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", 19, "-c:a", "aac",
             "-b:a", "192k", "-shortest", out], timeout=4 * 3600)
    return out


class Blur:
    """Light background blur behind the speaker (MediaPipe selfie segmentation). If MediaPipe is not
    available the picture is left sharp (never fails the video)."""
    MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/"
                 "float16/latest/selfie_segmenter.tflite")

    def __init__(self):
        self.seg, self.prev = None, None
        if not CFG.get("talk_background_blur", True):
            return
        try:
            import cv2  # noqa
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions, vision
            model = WORK / "selfie_segmenter.tflite"
            if not model.exists():
                import requests
                model.write_bytes(requests.get(self.MODEL_URL, timeout=120).content)
            opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=str(model)),
                                                output_confidence_masks=True,
                                                running_mode=vision.RunningMode.IMAGE)
            self.seg = vision.ImageSegmenter.create_from_options(opts)
            self.mp = mp
        except Exception as e:
            log(f"  background blur off: {e}")

    def reset(self):
        self.prev = None

    def __call__(self, frame):
        if self.seg is None:
            return frame
        import cv2
        small = cv2.resize(frame, (256, 456), interpolation=cv2.INTER_AREA)
        img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(small))
        m = self.seg.segment(img).confidence_masks[0].numpy_view().astype(np.float32)
        m = m[..., 0] if m.ndim == 3 else m
        # same numbers as the approved Quran video: threshold (m-0.35)/0.4, soft edge, temporal 0.6/0.4,
        # background blur ~sigma 9 at full size and 8% darker
        m = cv2.GaussianBlur(np.clip((m - 0.35) / 0.4, 0, 1), (0, 0), 1.5)
        self.prev = m if self.prev is None else m * 0.6 + self.prev * 0.4  # no flicker
        # fast 8-bit blending (cv2) - the same picture as float maths, ~5x quicker
        m8 = cv2.resize((self.prev * 255).astype(np.uint8), (W, H), interpolation=cv2.INTER_LINEAR)
        m3 = cv2.merge([m8, m8, m8])
        q = cv2.resize(frame, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
        q = cv2.convertScaleAbs(cv2.GaussianBlur(q, (0, 0), float(CFG.get("talk_blur_sigma", 2.25))), alpha=0.92)
        bg = cv2.resize(q, (W, H), interpolation=cv2.INTER_LINEAR)
        return cv2.add(cv2.multiply(frame, m3, scale=1 / 255), cv2.multiply(bg, 255 - m3, scale=1 / 255))


def zoom_frame(frame, z, cx=0.5, cy=0.45):
    if z <= 1.001:
        return frame
    import cv2
    w, h = int(W / z), int(H / z)
    x0 = int(min(max(cx * W - w / 2, 0), W - w))
    y0 = int(min(max(cy * H - h / 2, 0), H - h))
    return cv2.resize(frame[y0:y0 + h, x0:x0 + w], (W, H), interpolation=cv2.INTER_LINEAR)


class Reader:
    """Frames of the prepared video, read forward only (rgb24)."""

    def __init__(self, path, start=0.0):
        self.p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-i",
                                   str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL)
        self.idx = int(round(start * FPS)) - 1
        self.last = np.zeros((H, W, 3), np.uint8)

    def get(self, idx):
        while self.idx < idx:
            buf = self.p.stdout.read(W * H * 3)
            self.idx += 1
            if len(buf) < W * H * 3:  # end of file: repeat the last picture
                self.idx = idx
                break
            self.last = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        return self.last

    def close(self):
        try:
            self.p.stdout.close()
            self.p.kill()
        except Exception:
            pass


# ======================================================================= keep text off the face
CAP_Y, CAP_LOW, LOWER_Y = 1330, 1560, 1560  # usual caption centre, lowest caption centre, name card top


FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/"
                  "float16/latest/blaze_face_short_range.tflite")


def face_zone(prep: Path, pieces, samples=16):
    """(forehead top, chin) of the speaker in the 1080x1920 picture, or None when no face is found."""
    try:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        model = WORK / "blaze_face_short_range.tflite"
        if not model.exists():
            import requests
            r = requests.get(FACE_MODEL_URL, timeout=120)
            r.raise_for_status()
            model.write_bytes(r.content)
        det = vision.FaceDetector.create_from_options(vision.FaceDetectorOptions(
            base_options=BaseOptions(model_asset_path=str(model)), running_mode=vision.RunningMode.IMAGE))
        total = sum(n for _, n, _ in pieces)
        found = []
        for k in range(samples):
            want = total * (k + 0.5) / samples
            for a, n, _ in pieces:
                if want < n:
                    break
                want -= n
            fr = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{(a + want) / FPS:.2f}", "-i", str(prep),
                                 "-frames:v", "1", "-vf", "scale=540:960", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                capture_output=True, timeout=300).stdout
            if len(fr) < 540 * 960 * 3:
                continue
            img = np.frombuffer(fr[:540 * 960 * 3], np.uint8).reshape(960, 540, 3).copy()
            faces = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=img)).detections
            if faces:
                box = max((f.bounding_box for f in faces), key=lambda b: b.width * b.height)
                found.append(((box.origin_y - 0.3 * box.height) * 2, (box.origin_y + 1.08 * box.height) * 2))
        det.close()
        if len(found) < max(3, samples // 4):
            return None
        tops, chins = zip(*found)
        return (float(np.percentile(tops, 20)), float(np.percentile(chins, 80)))
    except Exception as e:  # never fail a video because of this
        log(f"  face check off: {e}")
        return None


def face_layout(face):
    """(how far to move the picture up, face top and chin after that). A close-up is moved up so that the
    captions get their own band under the chin instead of covering the mouth."""
    if not face:
        return 0, None
    top, chin = face
    dy = int(max(0, min(chin - 1380, top - 220, 520)))
    return dy - dy % 2, (top - dy, chin - dy)


def move_up(frame, dy):
    if not dy:
        return frame
    out = np.empty_like(frame)
    out[:H - dy] = frame[dy:]
    out[H - dy:] = DG
    return out


# ======================================================================= timeline
def build_timeline(chunks, keep, hook):
    """chunks: [[s, e]] speech pieces of the source; keep: set of chunk ids kept; hook: (first, last) ids or None.
    Returns pieces [(src_start, src_end, zoom)] for the hook and for the main part, and caption timing helpers."""
    def runs(ids, gap_keep=0.35):
        out = []
        for i in ids:
            s, e = chunks[i][0] - 0.10, chunks[i][1] + 0.14
            if out and s - out[-1][1] <= gap_keep and i == out[-1][3] + 1:
                out[-1][1] = e
                out[-1][3] = i
            else:
                out.append([max(0.0, s), e, i, i])
        for r in out:  # neighbours must not overlap
            pass
        for a, b in zip(out, out[1:]):
            if b[0] < a[1]:
                m = (a[1] + b[0]) / 2
                a[1], b[0] = m, m
        return out
    zooms = [1.0, 1.12, 1.05, 1.16]  # approved cycle; the zoom changes at a cut after ~9 s of video
    main, zi, since = [], -1, 99.0
    for s, e, i0, i1 in runs(sorted(keep)):
        if since >= 9.0:
            zi += 1
            since = 0.0
        main.append((s, e, zooms[zi % len(zooms)]))
        since += e - s
    hook_pieces = []
    if hook:
        hook_pieces = [(s, e, 1.22) for s, e, _, _ in runs(range(hook[0], hook[1] + 1), 0.5)]
    return hook_pieces, main


def frames_of(pieces):
    """[(src_frame_index_start, n_frames, zoom)] quantized to whole frames (sound uses the same numbers)."""
    out = []
    for s, e, z in pieces:
        a = int(round(s * FPS))
        n = max(1, int(round(e * FPS)) - a)
        out.append((a, n, z))
    return out


def out_time_map(pieces, offset):
    """Function source time -> output time for the main part (None if that moment was cut)."""
    fr = frames_of(pieces)
    starts, t = [], offset
    for a, n, _ in fr:
        starts.append(t)
        t += n / FPS

    def o(src, snap=True):
        best = None
        for (a, n, _), st in zip(fr, starts):
            if a / FPS - 0.01 <= src <= (a + n) / FPS + 0.01:
                return st + src - a / FPS
            if snap and a / FPS > src and best is None:
                best = st
        return best
    return o, t


def mix_audio(voice_wav: Path, hook_fr, main_fr, total_s, intro_at, intro_len, end_at, music: bool, out: Path):
    v = _wav_read(voice_wav)
    spf = SR / FPS
    fade = int(0.006 * SR)

    def take(fr):
        parts = []
        for a, n, _ in fr:
            x = v[int(a * spf):int((a + n) * spf)].copy()
            x = np.pad(x, (0, max(0, int(n * spf) - len(x))))
            if len(x) > 2 * fade:
                x[:fade] *= np.linspace(0, 1, fade)
                x[-fade:] *= np.linspace(1, 0, fade)
            parts.append(x)
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)
    total = int(total_s * SR)
    voice = np.zeros(total, np.float32)
    h = take(hook_fr)
    voice[:len(h)] = h[:total]
    m = take(main_fr)
    st = int((intro_at + intro_len) * SR)
    voice[st:st + len(m)] = m[:max(0, total - st)]
    vw = WORK / "talk_voice_timeline.wav"
    _wav_write(vw, voice)
    if music and NASHEED.exists():
        # exactly the approved mix: nasheed at -0.5 dB, ducked under the voice (sidechain), soft fades
        fc = (f"[0:a]aformat=sample_rates={SR}:channel_layouts=stereo,asplit[vo][key];"
              f"[1:a]atrim=0:{total_s:.3f},asetpts=PTS-STARTPTS,aresample={SR},aformat=channel_layouts=stereo,"
              f"volume={CFG.get('talk_nasheed_db', -0.5)}dB,afade=t=in:d=0.6,afade=t=out:st={max(0, total_s - 1.2):.3f}:d=1.2[hm];"
              "[hm][key]sidechaincompress=threshold=0.03:ratio=4:attack=60:release=400[hd];"
              "[vo][hd]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.9[a]")
        run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", vw, "-stream_loop", -1, "-i", NASHEED,
             "-filter_complex", fc, "-map", "[a]", "-t", f"{total_s:.3f}", "-ar", SR, out])
    else:
        run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", vw, "-ac", 2, "-ar", SR, out])
    vw.unlink(missing_ok=True)
    return out


# ======================================================================= graphics
_F = {}


def font(path, size):
    k = (path, size)
    if k not in _F:
        _F[k] = ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)
    return _F[k]


ease = lambda x: 1 - (1 - max(0.0, min(1.0, x))) ** 3


def back(x):
    x = max(0.0, min(1.0, x))
    c = 1.70158
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


def runs_of(text):
    """'আমি *ইংলিশ* শিখি' -> [(text, gold?, latin?)] so key words are gold and English is drawn in a Latin font."""
    out = []
    for n, part in enumerate(re.split(r"\*", text)):
        if not part:
            continue
        pos = 0
        for m in LATIN.finditer(part):
            if m.start() > pos:
                out.append((part[pos:m.start()], n % 2 == 1, False))
            out.append((m.group(0), n % 2 == 1, True))
            pos = m.end()
        if pos < len(part):
            out.append((part[pos:], n % 2 == 1, False))
    return out


def text_w(runs, bn, en):
    return sum((en if lat else bn).getlength(t) for t, _, lat in runs)


def draw_runs(d, x, y, runs, bn, en, white=WHITE, gold=GOLD, alpha=255):
    for t, g, lat in runs:
        f = en if lat else bn
        d.text((x, y + (int(bn.size * 0.12) if lat else 0)), t, font=f, fill=(gold if g else white) + (alpha,))
        x += f.getlength(t)


def fit_text(txt, face, size, max_w=W - 120, min_size=None):
    """Biggest font (down to ~70%) that keeps the text inside the picture; if it still does not fit, the text
    is split into two lines. Returns (font, [lines])."""
    min_size = min_size or int(size * 0.7)
    for sz in range(size, min_size - 1, -2):
        f = font(face, sz)
        if f.getlength(txt) <= max_w:
            return f, [txt]
    words = txt.split()
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        w = max(font(face, size).getlength(a), font(face, size).getlength(b))
        if best is None or w < best[0]:
            best = (w, [a, b])
    lines = best[1] if best else [txt]
    for sz in range(size, 20, -2):
        f = font(face, sz)
        if max(f.getlength(x) for x in lines) <= max_w:
            return f, lines
    return font(face, 20), lines


def draw_centered(d, txt, face, size, col, y, max_w=W - 120):
    """Draws centred text that always fits; returns the extra height used by a second line."""
    f, lines = fit_text(txt, face, size, max_w)
    gap = int(f.size * 1.25)
    for n, line in enumerate(lines):
        d.text(((W - f.getlength(line)) / 2, y + n * gap), line, font=f, fill=col)
    return gap * (len(lines) - 1)


def wrap_runs(text, bn, en, max_w):
    """Split a caption into lines that fit max_w (by words)."""
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        test = (cur + " " + w_).strip()
        if cur and text_w(runs_of(test), bn, en) > max_w:
            lines.append(cur)
            cur = w_
        else:
            cur = test
    if cur:
        lines.append(cur)
    # keep *gold* marks balanced on every line
    fixed, open_ = [], False
    for ln in lines:
        s = ("*" if open_ else "") + ln
        if s.count("*") % 2:
            s += "*"
            open_ = True
        else:
            open_ = False
        fixed.append(s)
    return fixed


def rr(d, box, r, fill, outline=None, width=0):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)


def paste(base, img, cx, cy, s=1.0, alpha=1.0):
    if s <= 0.01 or alpha <= 0.01:
        return
    w, h = img.size
    im = img if abs(s - 1) < 0.005 else img.resize((max(1, int(w * s)), max(1, int(h * s))), Image.BILINEAR)
    if alpha < 0.99:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
    base.alpha_composite(im, (int(cx - im.width / 2), int(cy - im.height / 2)))


class Graphics:
    def __init__(self, plan, hook_len, content_start, content_end, caps, popups, face=None):
        self.plan, self.hook_len = plan, hook_len
        self.title_over_video = False  # no teaser: the hook title sits over the first seconds of the video
        self.face = face  # (top, chin) of the speaker, or None
        self.cs, self.ce = content_start, content_end
        self.total = content_end + END
        self.caps, self.popups = caps, popups
        self.logo = Image.open(A / "logo-b-reverse.png").convert("RGBA")
        lw = 800
        self.logo_big = self.logo.resize((lw, int(lw * self.logo.height / self.logo.width)), Image.LANCZOS)
        lw = 560
        self.logo_mid = self.logo.resize((lw, int(lw * self.logo.height / self.logo.width)), Image.LANCZOS)
        self.corner = Image.new("RGBA", (330, 110), (0, 0, 0, 0))
        ImageDraw.Draw(self.corner).rounded_rectangle((0, 0, 329, 109), 26, fill=DG + (225,))
        self.corner.alpha_composite(self.logo.resize((290, int(290 * self.logo.height / self.logo.width)),
                                                     Image.LANCZOS), (20, 11))
        self.pattern = self._pattern()
        self.cap_imgs = [self._caption(c["text"]) for c in caps]
        self.pop_imgs = [self._popup(p) for p in popups]
        self.lower = self._lower_third()
        self.hook_words = self._hook_words(plan.get("hook_text_bn") or "")
        self.cache = {}

    # ---------- pieces ----------
    def _pattern(self):
        im = Image.new("RGBA", (W, H + 135), (0, 0, 0, 0))
        d, s = ImageDraw.Draw(im), 135
        for gy in range(-1, (H + 135) // s + 2):
            for gx in range(-1, W // s + 2):
                cx, cy = gx * s + (s // 2 if gy % 2 else 0), gy * s
                for k in range(2):
                    pts = [(cx + 48 * math.cos(math.radians(45 * k + 90 * j)),
                            cy + 48 * math.sin(math.radians(45 * k + 90 * j))) for j in range(4)]
                    d.polygon(pts, outline=GOLD + (38,))
        return im

    def brand_bg(self, t):
        im = Image.new("RGBA", (W, H), DG + (255,))
        g = Image.new("L", (W, H), 0)
        ImageDraw.Draw(g).ellipse((W / 2 - 700, H * 0.42 - 700, W / 2 + 700, H * 0.42 + 700), fill=120)
        im.paste(Image.new("RGBA", (W, H), BG + (255,)), (0, 0), g.filter(ImageFilter.GaussianBlur(220)))
        sh = int((t * 18) % 135)
        im.alpha_composite(self.pattern.crop((0, sh, W, sh + H)))
        return im

    def _caption(self, text):
        bn, en = font(FB, 62), font(FE, 54)
        lines = wrap_runs(text, bn, en, 940)[:2]
        asc, desc = bn.getmetrics()
        lh = asc + desc + 6
        widths = [text_w(runs_of(l), bn, en) for l in lines]
        pad = 34
        im = Image.new("RGBA", (int(max(widths) + 2 * pad), lh * len(lines) + 30), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        rr(d, (0, 0, im.width - 1, im.height - 1), 24, DG + (225,))
        for n, (l, w_) in enumerate(zip(lines, widths)):
            draw_runs(d, (im.width - w_) / 2, 12 + n * lh, runs_of(l), bn, en)
        return im

    def _check(self, d, x, y, s, prog):
        p1, p2, p3 = (x, y + s * 0.5), (x + s * 0.38, y + s * 0.85), (x + s, y + s * 0.1)
        if prog > 0:
            k = min(1, prog * 2)
            d.line([p1, (p1[0] + (p2[0] - p1[0]) * k, p1[1] + (p2[1] - p1[1]) * k)], fill=GOLD, width=12)
        if prog > 0.5:
            k = (prog - 0.5) * 2
            d.line([p2, (p2[0] + (p3[0] - p2[0]) * k, p2[1] + (p3[1] - p2[1]) * k)], fill=GOLD, width=12)

    def _popup(self, p):
        style, text, sub = p.get("style", "check"), p.get("text", ""), p.get("sub_bn", "")
        if style == "english":  # an English sentence the teacher says/teaches, Bangla meaning under it
            en, bn = font(FE, 56), font(FS, 40)
            lines = wrap_runs(text, en, en, 860)[:3]
            lh = 74
            w_ = int(max([en.getlength(l) for l in lines] + [bn.getlength(sub)]) + 110)
            h_ = 70 + lh * len(lines) + (64 if sub else 0) + 20
            im = Image.new("RGBA", (w_, h_), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            rr(d, (0, 0, w_ - 1, h_ - 1), 30, WHITE + (248,))
            rr(d, (24, 18, 24 + bn.getlength("English") + 36, 62), 22, BG + (255,))
            d.text((42, 16), "English", font=bn, fill=WHITE)
            for n, l in enumerate(lines):
                d.text(((w_ - en.getlength(l)) / 2, 74 + n * lh), l, font=en, fill=DG)
            if sub:
                d.text(((w_ - bn.getlength(sub)) / 2, 80 + lh * len(lines)), sub, font=bn, fill=BG)
            return ("static", im)
        if style == "badge":
            f1, f2 = font(FS, 40), font(FB, 66)
            w_ = int(max(760, f2.getlength(text) + 100))
            im = Image.new("RGBA", (w_, 250), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            rr(d, (0, 0, w_ - 1, 249), 34, DG + (240,), outline=GOLD, width=6)
            label = sub or "জেনে রাখুন"
            tw = f1.getlength(label)
            rr(d, ((w_ - tw) / 2 - 28, 26, (w_ + tw) / 2 + 28, 92), 33, GOLD + (255,))
            d.text(((w_ - tw) / 2, 28), label, font=f1, fill=DG)
            d.text(((w_ - f2.getlength(text)) / 2, 112), text, font=f2, fill=WHITE)
            return ("static", im)
        return ("check", text, bool(p.get("gold")))

    def _check_card(self, text, prog, gold):
        f = font(FB, 54)
        w_ = int(f.getlength(text)) + 170
        im = Image.new("RGBA", (w_, 120), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        rr(d, (0, 0, w_ - 1, 119), 30, (GOLD if gold else WHITE) + (245,))
        d.ellipse((22, 22, 98, 98), fill=DG + (255,))
        self._check(d, 40, 40, 40, prog)
        d.text((120, 18), text, font=f, fill=DG)
        return im

    def _lower_third(self):
        f1, f2 = font(FB, 50), font(FE, 32)
        card = Image.new("RGBA", (760, 170), (0, 0, 0, 0))
        d = ImageDraw.Draw(card)
        rr(d, (0, 0, 759, 169), 22, DG + (238,))
        d.rectangle((0, 0, 12, 169), fill=GOLD)
        mark = self.logo.crop((0, 0, int(self.logo.width * 0.28), self.logo.height))
        mark = mark.resize((int(120 * mark.width / mark.height), 120), Image.LANCZOS)
        card.alpha_composite(mark, (34, 25))
        x = 46 + mark.width
        # a student's video names the student (or "আমাদের শিক্ষার্থী"), never the teacher
        d.text((x, 18), self.plan.get("lower_name_bn") or CFG.get("talk_name_bn", "হেলাল উদ্দিন"), font=f1, fill=WHITE)
        d.text((x, 102), self.plan.get("lower_role_en") or CFG.get("talk_role_en", "Founder, HELAL'S English Centre"),
               font=f2, fill=GOLD)
        return card

    def _hook_words(self, text):
        return [w_ for w_ in text.split() if w_]

    # ---------- phases ----------
    def hook_layer(self, t):
        """Big moving hook text: the words pop in one after another on a Deep Green panel with a gold bar."""
        words = self.hook_words
        if not words:
            return None, None
        bn, en = font(FB, 92), font(FE, 84)
        lines = wrap_runs(" ".join(words), bn, en, 900)[:3]
        n_words = len(words)
        per = min(0.22, 1.2 / max(1, n_words))
        shown = min(n_words, int(t / per) + 1)
        last_p = (t - (shown - 1) * per) / 0.25
        key = ("hook", shown, round(min(1, last_p) * 12), round(min(1, t / 0.3) * 10),
               round(max(0, t - (self.hook_len - 0.3)) * 10))
        if key in self.cache:
            return key, self.cache[key]
        asc, desc = bn.getmetrics()
        lh = asc + desc + 8
        ph = lh * len(lines) + 70
        pw = 980
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        panel = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        d = ImageDraw.Draw(panel)
        rr(d, (0, 0, pw - 1, ph - 1), 30, DG + (236,))
        bw = int(pw * ease(t / 0.35))
        d.rectangle(((pw - bw) // 2, 0, (pw + bw) // 2, 12), fill=GOLD)
        k = 0
        key_word = (self.plan.get("hook_key_bn") or "").strip()
        for n, line in enumerate(lines):
            ws = line.replace("*", "").split()
            total_w = text_w(runs_of(" ".join(ws)), bn, en)
            x = (pw - total_w) / 2
            y = 30 + n * lh
            for w_ in ws:
                f = en if LATIN.fullmatch(w_) else bn
                ww = f.getlength(w_ + " ")
                if k < shown:
                    p = 1.0 if k < shown - 1 else max(0.0, min(1.0, last_p))
                    s = 0.6 + 0.4 * back(p)
                    word = Image.new("RGBA", (int(ww + 20), lh + 20), (0, 0, 0, 0))
                    gold = key_word and (w_.strip("।,!?") in key_word or key_word in w_)
                    ImageDraw.Draw(word).text((10, 6), w_, font=f, fill=(GOLD if gold else WHITE) + (255,))
                    paste(panel, word, x + ww / 2, y + lh / 2 + 6 + (1 - ease(p)) * 30, s, ease(p * 1.5))
                x += ww
                k += 1
        a = ease(t / 0.25) * (1 - ease((t - (self.hook_len - 0.3)) / 0.3))
        cy = 470
        if self.face and 470 + ph / 2 > self.face[0]:  # it would cover the face
            cy = self.face[0] - ph / 2 - 20
            if cy - ph / 2 < 160:  # no room above the head: under the chin
                cy = min(self.face[1] + ph / 2 + 20, CAP_LOW + 80 - ph / 2)
        paste(im, panel, W / 2, cy, 0.92 + 0.08 * back(t / 0.3), a)
        self.cache = {key: im}
        return key, im

    def intro(self, t):
        im = self.brand_bg(t)
        d = ImageDraw.Draw(im)
        paste(im, self.logo_big, W / 2, 760, 0.6 + 0.4 * back(t / 0.55), ease(t / 0.3))
        bw = int(520 * ease((t - 0.45) / 0.4))
        if bw > 0:
            d.rectangle((W / 2 - bw / 2, 960, W / 2 + bw / 2, 970), fill=GOLD)
        a = int(255 * ease((t - 0.6) / 0.35))
        dy = int(30 * (1 - ease((t - 0.6) / 0.35)))
        if a > 0:
            for txt, f, col, y in ((self.plan.get("intro_title_bn", ""), font(FB, 72), WHITE, 1010),
                                   (self.plan.get("intro_sub_bn", ""), font(FS, 46), GOLD, 1115)):
                if txt:
                    draw_centered(d, txt, f.path, f.size, col + (a,), y + dy)
        if t > INTRO - 0.25:
            k = 1 - ease((t - (INTRO - 0.25)) / 0.25)
            im.putalpha(im.getchannel("A").point(lambda v: int(v * k)))
        return im

    def endcard(self, t):
        im = self.brand_bg(t + 5)
        d = ImageDraw.Draw(im)
        paste(im, self.logo_mid, W / 2, 430, 0.7 + 0.3 * back(t / 0.5), ease(t / 0.3))
        a = int(255 * ease((t - 0.2) / 0.4))
        dy = int(30 * (1 - ease((t - 0.2) / 0.4)))
        t1 = self.plan.get("end_title_bn") or "নতুন ব্যাচে ভর্তি চলছে"
        t2 = self.plan.get("end_sub_bn") or "আজই WhatsApp করুন"
        if a > 0:
            extra = draw_centered(d, t1, FB, 78, WHITE + (a,), 700 + dy)
            draw_centered(d, t2, FS, 48, GOLD + (a,), 815 + extra + dy)
        if t > 0.6:
            f = font(FB, 50)
            txt = "WhatsApp: +880 1305-447163"
            pill = Image.new("RGBA", (int(f.getlength(txt) + 90), 120), (0, 0, 0, 0))
            pd = ImageDraw.Draw(pill)
            rr(pd, (0, 0, pill.width - 1, 119), 60, GOLD + (255,))
            pd.text((45, 22), txt, font=f, fill=DG)
            paste(im, pill, W / 2, 1080, back((t - 0.6) / 0.45))
        a2 = int(255 * ease((t - 1.0) / 0.4))
        if a2 > 0:
            f = font(FS, 40)
            txt = "ফলো করুন, পরের ভিডিও মিস করবেন না"
            d.text(((W - f.getlength(txt)) / 2, 1230), txt, font=f, fill=WHITE + (a2,))
        if t < 0.25:
            k = ease(t / 0.25)
            im.putalpha(im.getchannel("A").point(lambda v: int(v * k)))
        return im

    def content_layer(self, t):
        """Corner logo, lower third, pop-ups and captions over the video. Returns (key, image); the key is the
        same while nothing moves, so the picture is made only once for that time."""
        parts = ["c"]
        title, title_low = None, False
        if self.title_over_video and t < self.cs + self.hook_len:
            tkey, title = self.hook_layer(t - self.cs)
            parts.append(tkey)
            if title is not None and self.face:
                box = title.getbbox()
                title_low = bool(box) and box[1] >= self.face[1] - 10  # under the chin, where captions go
        lt = t - self.cs - 0.6 - (self.hook_len if self.title_over_video else 0)
        if 0 <= lt <= 4.6:
            parts.append(("lt", round(min(lt, 0.45) * 30) if lt < 2.3 else round(max(0, lt - 4.15) * 30) + 100))
        act_pops = []
        for n, p in enumerate(self.popups):
            if p["t0"] <= t <= p["t1"] + 0.3:
                q = (t - p["t0"]) / 0.4
                out = (t - p["t1"]) / 0.3 if t > p["t1"] else 0
                chk = (t - p["t0"] - 0.25) / 0.4 if self.pop_imgs[n][0] == "check" else 1
                parts.append(("p", n, round(min(1, q) * 30), round(min(1, max(0, chk)) * 20), round(out * 20)))
                act_pops.append(n)
        cap = None
        for n, c in enumerate(self.caps):
            if c["t0"] <= t < c["t1"]:
                cap = n
                parts.append(("cap", n, round(min(1, (t - c["t0"]) / 0.18) * 10)))
                break
        key = tuple(parts)
        if key in self.cache:
            return key, self.cache[key]
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        im.alpha_composite(self.corner, (28, 40))
        if 0 <= lt <= 4.6:
            x = int(-780 + 780 * ease(lt / 0.45)) if lt < 2.3 else int(-780 * ease((lt - 4.15) / 0.45)) if lt > 4.15 else 0
            im.alpha_composite(self.lower, (40 + x, LOWER_Y))
        y = 250
        for n in act_pops:
            p, img = self.popups[n], self.pop_imgs[n]
            out = 1 - ease((t - p["t1"]) / 0.3) if t > p["t1"] else 1
            s = back((t - p["t0"]) / 0.4) * out
            if img[0] == "check":
                card = self._check_card(img[1], ease((t - p["t0"] - 0.25) / 0.4), img[2])
            else:
                card = img[1]
            if self.face and y + card.height > self.face[0]:  # no pop-up over the face
                continue
            paste(im, card, W / 2, y + card.height / 2, s)
            y += card.height + 30
        if cap is not None and not title_low:
            c = self.caps[cap]
            h = self.cap_imgs[cap].height
            cy = CAP_Y if not self.face else min(max(CAP_Y, self.face[1] + 30 + h / 2), CAP_LOW)
            if 0 <= lt <= 4.6 and cy + h / 2 > LOWER_Y - 15:  # the name card is on screen
                cy = LOWER_Y - 15 - h / 2
            paste(im, self.cap_imgs[cap], W / 2, cy, 0.86 + 0.14 * back((t - c["t0"]) / 0.18))
        if title is not None:
            im.alpha_composite(title)
        if len(self.cache) > 64:
            self.cache.clear()
        self.cache[key] = im
        return key, im


def layer_arrays(im: Image.Image):
    """Premultiplied 8-bit overlay for fast blending (cv2), cropped to where it is visible."""
    import cv2
    box = im.getbbox()
    if not box:
        return None
    x0, y0, x1, y1 = box
    a = np.asarray(im.crop(box))
    alpha = a[..., 3]
    al3 = cv2.merge([alpha, alpha, alpha])
    rgb = cv2.multiply(np.ascontiguousarray(a[..., :3]), al3, scale=1 / 255)
    return (x0, y0, x1, y1, rgb, 255 - al3)


def blend(frame, arr):
    import cv2
    if arr is None:
        return frame
    x0, y0, x1, y1, rgb, inv = arr
    f = np.array(frame, copy=True)
    f[y0:y1, x0:x1] = cv2.add(cv2.multiply(np.ascontiguousarray(f[y0:y1, x0:x1]), inv, scale=1 / 255), rgb)
    return f


# ======================================================================= the whole video
def caption_pieces(plan_caps, chunks, keep, o):
    """Captions per kept chunk, long ones split into timed pieces (by length of text)."""
    out = []
    bn, en = font(FB, 62), font(FE, 54)
    for c in plan_caps:
        i = c.get("i")
        if i is None or i not in keep or not (c.get("text") or "").strip():
            continue
        s, e = chunks[i]
        t0, t1 = o(s, False), o(e, False)
        if t0 is None or t1 is None:
            continue
        lines = wrap_runs(c["text"].strip(), bn, en, 940)
        groups = [" ".join(lines[k:k + 2]) for k in range(0, len(lines), 2)]
        groups = [g.replace("**", "") for g in groups]
        lens = [max(1, len(g.replace("*", ""))) for g in groups]
        tot, acc = sum(lens), 0
        for g, n in zip(groups, lens):
            a = t0 + (t1 - t0) * acc / tot
            acc += n
            b = t0 + (t1 - t0) * acc / tot
            out.append({"t0": a, "t1": b + (0.12 if g == groups[-1] else 0), "text": g})
    for a, b in zip(out, out[1:]):  # no overlap, no flicker in tiny gaps
        if b["t0"] - a["t1"] < 0.25:
            a["t1"] = b["t0"]
    return out


def popup_times(plan_pops, chunks, keep, o, content_end):
    out = []
    for p in plan_pops or []:
        i, j = p.get("i"), p.get("until", p.get("i"))
        if i is None or i >= len(chunks):
            continue
        j = max(i, min(j if j is not None else i, len(chunks) - 1))
        t0 = o(chunks[i][0])
        t1 = o(chunks[j][1], False) or o(chunks[j][0])
        if t0 is None:
            continue
        t1 = max(t1 or 0, t0 + 2.5)
        out.append({**p, "t0": t0, "t1": min(t1, t0 + 7, content_end - 0.2)})
    out.sort(key=lambda p: p["t0"])
    kept = []
    for p in out:  # at most two cards on screen at once
        if sum(1 for q in kept if q["t1"] > p["t0"]) < 2:
            kept.append(p)
    return kept


def render(prep: Path, voice_wav: Path, chunks, plan: dict, keep, out: Path, part=None):
    """Make the finished vertical video. part: optional (first, last) chunk ids for a highlight Short."""
    keep = set(keep)
    if part:
        keep = {i for i in keep if part[0] <= i <= part[1]}
    hook = plan.get("hook") or {}
    hk = (hook.get("first"), hook.get("last")) if hook.get("first") is not None else None
    if hk and not (0 <= hk[0] <= hk[1] < len(chunks)):
        hk = None
    hook_pieces, main = build_timeline(chunks, keep, hk)
    hook_fr, main_fr = frames_of(hook_pieces), frames_of(main)
    hook_len = sum(n for _, n, _ in hook_fr) / FPS
    if hook_len > 6.5:  # a hook must be short
        hook_fr, hook_len = [], 0.0
    title_len = 0.0
    if not CFG.get("talk_teaser", False):  # start straight on the speaker; the hook is only a title on screen
        hook_fr, hook_len = [], 0.0
        title_len = 3.0 if hook.get("text_bn") else 0.0
    intro_at = hook_len
    intro = INTRO if hook_len else 0.0  # without a hook, start with the speaker, not with a logo screen
    cs = intro_at + intro
    o, ce = out_time_map(main, cs)
    total = ce + END
    caps = caption_pieces(plan.get("captions") or [], chunks, keep, o)
    pops = popup_times(plan.get("popups") or [], chunks, keep, o, ce)
    face = None if CFG.get("talk_no_zoom") or not CFG.get("talk_face_safe", True) else face_zone(prep, main_fr)
    dy, face = face_layout(face)
    log(f"  face zone: {'none' if not face else [int(v) for v in face]}, picture moved up {dy}px")
    g = Graphics({**plan, "hook_text_bn": (hook.get("text_bn") or "") if hook_len else "",
                  "hook_key_bn": hook.get("key_word_bn", "")}, hook_len, cs, ce, caps, pops, face)
    if title_len:
        g.plan["hook_text_bn"] = hook["text_bn"]
        g.hook_words = g._hook_words(hook["text_bn"])
        g.hook_len, g.title_over_video = title_len, True
    music = bool(plan.get("is_islamic")) and CFG.get("talk_nasheed_for_islamic", True) and not plan.get("no_music")
    audio = WORK / (out.stem + "_mix.wav")
    mix_audio(voice_wav, hook_fr, main_fr, total, intro_at, intro, ce, music, audio)
    log(f"  rendering {total:.0f} s video ({len(caps)} captions, {len(pops)} pop-ups, "
        f"hook {hook_len:.1f} s, {'nasheed' if music else 'voice only'})")
    enc = subprocess.Popen(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt",
                            "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(audio),
                            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset",
                            CFG.get("talk_x264_preset", "veryfast"), "-crf", "21", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", str(out)],
                           stdin=subprocess.PIPE)
    blur = Blur()
    last_key, last_arr = None, None

    def put(frame):
        enc.stdin.write(np.ascontiguousarray(frame).tobytes())

    def video_frames(fr, reader):
        for a, n, z in fr:
            for k in range(n):
                f = reader.get(a + k)
                if CFG.get("talk_no_zoom"):  # class / screen video: the whole picture stays visible
                    yield blur(f)
                    continue
                zz = z + 0.010 * (k / FPS)
                yield move_up(blur(zoom_frame(f, zz)), dy)
    try:
        # 1) hook
        if hook_fr:
            rd = Reader(prep, hook_fr[0][0] / FPS)
            for n, f in enumerate(video_frames(hook_fr, rd)):
                key, im = g.hook_layer(n / FPS)
                if key != last_key:
                    last_key, last_arr = key, layer_arrays(im) if im is not None else None
                put(blend(f, last_arr))
            rd.close()
            blur.reset()
        # 2) brand intro
        for n in range(int(round(intro * FPS))):
            im = g.intro(n / FPS)
            put(np.asarray(im.convert("RGB")) if n < INTRO * FPS - 8 else
                blend(np.zeros((H, W, 3), np.uint8), layer_arrays(im)))
        # 3) main part
        rd = Reader(prep, main_fr[0][0] / FPS if main_fr else 0)
        n = int(round(cs * FPS))
        for f in video_frames(main_fr, rd):
            key, im = g.content_layer(n / FPS)
            if key != last_key:
                last_key, last_arr = key, layer_arrays(im)
            put(blend(f, last_arr))
            n += 1
        rd.close()
        # 4) WhatsApp end screen (fades in over the last picture)
        lastf = rd.last
        for k in range(int(round(END * FPS))):
            im = g.endcard(k / FPS)
            put(blend(lastf, layer_arrays(im)) if k < 8 else np.asarray(im.convert("RGB")))
    finally:
        enc.stdin.close()
        enc.wait()
        audio.unlink(missing_ok=True)
    if enc.returncode:
        raise RuntimeError("video encoding failed")
    timeline = {"hook_len": hook_len, "content_start": cs, "content_end": ce, "total": total,
                "main": [[a, n] for a, n, _ in main_fr]}
    return timeline


def out_to_chunk(timeline, chunks, t):
    """Which source chunk is heard at output time t (for cuts the final reviewer asks for)."""
    if t < timeline["content_start"] or t >= timeline["content_end"]:
        return None
    pos = timeline["content_start"]
    for a, n in timeline["main"]:
        if pos <= t < pos + n / FPS:
            src = a / FPS + (t - pos)
            for i, (s, e) in enumerate(chunks):
                if s - 0.1 <= src <= e + 0.15:
                    return i
            return None
        pos += n / FPS
    return None


# ======================================================================= still images
def quote_card(text: str, out: Path, size=(1080, 1350)):
    """Facebook/Instagram image: the teacher's own words as a quote, System B brand."""
    w, h = size
    im = Image.new("RGBA", (w, h), DG + (255,))
    g = Image.new("L", (w, h), 0)
    ImageDraw.Draw(g).ellipse((w / 2 - 650, h * 0.45 - 650, w / 2 + 650, h * 0.45 + 650), fill=120)
    im.paste(Image.new("RGBA", (w, h), BG + (255,)), (0, 0), g.filter(ImageFilter.GaussianBlur(200)))
    gr = Graphics.__new__(Graphics)
    im.alpha_composite(Graphics._pattern(gr).crop((0, 0, w, h)))
    d = ImageDraw.Draw(im)
    logo = Image.open(A / "logo-b-reverse.png").convert("RGBA")
    lg = logo.resize((420, int(420 * logo.height / logo.width)), Image.LANCZOS)
    im.alpha_composite(lg, ((w - lg.width) // 2, 70))
    qf = font(FB, 260)
    d.text((80, 250), "“", font=qf, fill=GOLD)
    size_ = 76
    while True:
        bn, en = font(FB, size_), font(FE, size_ - 8)
        lines = wrap_runs(text, bn, en, w - 200)
        asc, desc = bn.getmetrics()
        lh = asc + desc + 10
        if 440 + lh * len(lines) + 200 <= h - 190 or size_ <= 44:
            break
        size_ -= 4
    room = (h - 190) - 440 - 200
    y = 440 + max(0, (room - lh * len(lines)) // 2)
    for l in lines[:7]:
        r = runs_of(l)
        draw_runs(d, (w - text_w(r, bn, en)) / 2, y, r, bn, en)
        y += lh
    d.rectangle((w / 2 - 120, y + 30, w / 2 + 120, y + 38), fill=GOLD)
    f1, f2 = font(FB, 46), font(FE, 30)
    name = "— " + CFG.get("talk_name_bn", "হেলাল উদ্দিন")
    d.text(((w - f1.getlength(name)) / 2, y + 60), name, font=f1, fill=WHITE)
    role = CFG.get("talk_role_en", "Founder, HELAL'S English Centre")
    d.text(((w - f2.getlength(role)) / 2, y + 130), role, font=f2, fill=GOLD)
    f3 = font(FB, 40)
    txt = "WhatsApp: +880 1305-447163"
    pw = f3.getlength(txt) + 80
    rr(d, ((w - pw) / 2, h - 150, (w + pw) / 2, h - 60), 45, GOLD + (255,))
    d.text(((w - f3.getlength(txt)) / 2, h - 140), txt, font=f3, fill=DG)
    im.convert("RGB").save(out, quality=92)
    return out


def hook_card(first_frame: Path, text: str, out: Path, seconds=2.2, vertical=True):
    """A short opening card with a NEW hook (used when an old top video is posted again)."""
    w, h = (W, H) if vertical else (1920, 1080)
    base = Image.open(first_frame).convert("RGB").resize((w, h)).filter(ImageFilter.GaussianBlur(18))
    im = Image.alpha_composite(base.convert("RGBA"), Image.new("RGBA", (w, h), DG + (150,)))
    bn, en = font(FB, 96 if vertical else 84), font(FE, 88 if vertical else 76)
    lines = wrap_runs(text, bn, en, w - 160)[:3]
    asc, desc = bn.getmetrics()
    lh = asc + desc + 8
    ph = lh * len(lines) + 70
    pw = w - 100
    panel = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(panel)
    rr(d, (0, 0, pw - 1, ph - 1), 30, DG + (240,))
    d.rectangle((0, 0, pw, 12), fill=GOLD)
    for n, l in enumerate(lines):
        r = runs_of(l)
        draw_runs(d, (pw - text_w(r, bn, en)) / 2, 30 + n * lh, r, bn, en)
    im.alpha_composite(panel, (50, (h - ph) // 2))
    png = out.with_suffix(".png")
    im.convert("RGB").save(png)
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-loop", 1, "-i", png, "-f", "lavfi", "-i",
         f"anullsrc=r={SR}:cl=stereo", "-t", f"{seconds}", "-vf",
         f"zoompan=z='1+0.0015*on':d=1:s={w}x{h}:fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", 20, "-c:a", "aac", "-b:a", "160k", "-shortest", out])
    png.unlink(missing_ok=True)
    return out
