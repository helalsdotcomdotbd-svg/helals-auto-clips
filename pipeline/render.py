"""Turn a part of the class video into a branded vertical 9:16 clip."""
import subprocess
from pathlib import Path

from common import CFG, ROOT

W, H = 1080, 1920
FONTS = ROOT / "assets" / "fonts"
LOGO = ROOT / "assets" / "logo-b-reverse.png"  # System B reverse logo (for Deep Green)


def ass_color(hex_rgb, alpha="00"):
    h = hex_rgb.lstrip("#")
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def ts(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def wrap(text, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return r"\N".join(lines)


def end_card_lines(w, h, duration, deep, white, gold, style):
    """Full-screen brand card for the last seconds: admission open + WhatsApp."""
    n = float(CFG.get("end_card_seconds", 3))
    if duration < n + 6:
        return []
    st, en = ts(duration - n), ts(duration)
    lines_txt = CFG.get("end_card", [])
    out = [f"Dialogue: 5,{st},{en},{style},,0,0,0,,{{\\an7\\pos(0,0)\\fad(300,0)\\1c{deep}\\p1}}"
           f"m 0 0 l {w} 0 {w} {h} 0 {h}{{\\p0}}"]
    gap = int(h * 0.09)
    y0 = h // 2 - gap * (len(lines_txt) - 1) // 2
    for i, t in enumerate(lines_txt):
        color = gold if i == len(lines_txt) - 1 else white
        out.append(f"Dialogue: 6,{st},{en},{style},,0,0,0,,{{\\an5\\pos({w // 2},{y0 + i * gap})"
                   f"\\fad(300,0)\\1c{color}}}{t}")
    return out


def hook_line(hook, x, y, style, panel_w, size, panel_color, bar_color):
    """Big opening title: one solid brand panel with a gold bar on top, text pops in (80% -> 105% -> 100%)."""
    n = float(CFG.get("hook_seconds", 3))
    if not hook:
        return []
    lines = hook.count(r"\N") + 1
    lh = int(size * 1.5)
    ph = lines * lh + int(size * 0.7)
    x0, y0 = x - panel_w // 2, y - ph // 2
    t0, t1 = ts(0), ts(n)
    pop = "\\fscx80\\fscy80\\t(0,160,\\fscx105\\fscy105)\\t(160,260,\\fscx100\\fscy100)"
    return [
        f"Dialogue: 3,{t0},{t1},{style},,0,0,0,,{{\\an7\\pos({x0},{y0})\\1c{panel_color}\\1a&H10&\\bord0\\shad0"
        f"\\fad(0,250)\\p1}}m 0 0 l {panel_w} 0 {panel_w} {ph} 0 {ph}{{\\p0}}",
        f"Dialogue: 3,{t0},{t1},{style},,0,0,0,,{{\\an7\\pos({x0},{y0})\\1c{bar_color}\\bord0\\shad0"
        f"\\fad(0,250)\\p1}}m 0 0 l {panel_w} 0 {panel_w} 12 0 12{{\\p0}}",
        f"Dialogue: 4,{t0},{t1},{style},,0,0,0,,{{\\an5\\pos({x},{y + 6}){pop}\\fad(0,250)}}{hook}",
    ]


def layout():
    zoom = float(CFG.get("video_zoom", 1.0))
    bw = W - 2 * 64
    bh = int(bw * 9 / 16 * zoom) // 2 * 2
    top = 760
    return bw, bh, top


def write_ass(path: Path, title: str, duration: float, hook: str = ""):
    font = CFG["font_name"]
    c = CFG["colors"]
    white, gold, pill = ass_color(c["text"]), ass_color(c["accent"]), ass_color(c["cta_box"])
    ctat, hookbox = ass_color(c.get("cta_text", "#143F24")), ass_color(c.get("hook_box", c["background"]), "18")
    bw, bh, top = layout()
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,{font},90,{white},{white},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,8,72,72,430,1
Style: CTA,{font},44,{ctat},{ctat},{pill},{pill},1,0,0,0,100,100,0,0,3,24,0,2,72,72,280,1
Style: Deco,{font},10,{gold},{gold},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: Hook,{font},108,{white},{white},&H64000000,&H64000000,1,0,0,0,100,100,0,0,1,0,4,5,30,30,0,1
Style: End,{font},88,{white},{white},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    full = f"{ts(0)},{ts(duration)}"
    lines = [
        f"Dialogue: 1,{full},Title,,0,0,0,,{wrap(title, 22)}",
        f"Dialogue: 1,{full},Deco,,0,0,0,,{{\\pos({W // 2 - 60},{top - 44})\\p1}}m 0 0 l 120 0 120 8 0 8{{\\p0}}",
        f"Dialogue: 1,{full},CTA,,0,0,0,,{wrap(CFG['call_to_action'], 32)}",
    ]
    lines += hook_line(wrap(hook, 16), W // 2, top + bh // 2, "Hook", W - 128, 108, ass_color(c["background"]), gold)
    lines += end_card_lines(W, H, duration, ass_color(c["background"]), white, gold, "End")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8-sig")


def keep_ranges(start, end, cuts):
    """Parts of [start, end] that stay after the weak bits (cuts, absolute seconds) are removed."""
    out, t = [], start
    for a, b in sorted(cuts or []):
        if b <= start or a >= end:
            continue
        if a > t:
            out.append((t, a))
        t = max(t, b)
    if end > t:
        out.append((t, end))
    return out


def prepare(video: Path, start: float, end: float, cuts, tmp: Path):
    """With cuts: join the good parts into one temporary file (tiny audio fades hide the joins).
    Returns (file, start, end) to render from."""
    parts = keep_ranges(start, end, cuts)
    if len(parts) <= 1:
        a, b = parts[0] if parts else (start, end)
        return video, a, b
    chains, labels = [], ""
    for i, (a, b) in enumerate(parts):
        a, b, d = a - start, b - start, b - a
        f = min(0.04, d / 4)
        chains.append(f"[0:v]trim={a:.2f}:{b:.2f},setpts=PTS-STARTPTS[v{i}];"
                      f"[0:a]atrim={a:.2f}:{b:.2f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d={f:.3f},afade=t=out:st={d - f:.3f}:d={f:.3f}[a{i}]")
        labels += f"[v{i}][a{i}]"
    graph = ";".join(chains) + f";{labels}concat=n={len(parts)}:v=1:a=1[v][a]"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(video),
                    "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac", "-b:a", "192k",
                    str(tmp)], check=True)
    return tmp, 0.0, sum(b - a for a, b in parts)


def ff_path(p):
    return str(p).replace("\\", "/").replace(":", r"\:")


def render_short(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = "", cuts=None):
    joined = out_file.with_name(out_file.stem + "_joined.mp4")
    video, start, end = prepare(video, start, end, cuts, joined)
    zoom = float(CFG.get("video_zoom", 1.0))
    bw, bh, top = layout()
    dur = end - start
    ass_file = out_file.with_suffix(".ass")
    write_ass(ass_file, title, dur, hook)
    bg = CFG["colors"]["background"].lstrip("#")
    r = 24
    graph = (
        f"color=c=0x{bg}:s={W}x{H}:r=30:d={dur:.2f}[bg];"
        f"color=c=white:s={bw}x{bh}:r=30:d={dur:.2f},format=gray,"
        f"geq=lum='255*lte(hypot(max(abs(X-W/2)-(W/2-{r}),0),max(abs(Y-H/2)-(H/2-{r}),0)),{r})'[mask];"
        f"[0:v]scale={int(bw * zoom)}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,format=yuva420p[fg0];"
        f"[fg0][mask]alphamerge[fg];"
        f"[bg][fg]overlay=(W-w)/2:{top}:shortest=1[v1];"
        f"[v1]ass='{ff_path(ass_file)}':fontsdir='{ff_path(FONTS)}'[v2];"
        f"[1:v]scale=440:-1[lg];[v2][lg]overlay=50:250[v]"
    )
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(video), "-i", str(LOGO),
           "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "128k", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
           "-movflags", "+faststart", str(out_file)]
    subprocess.run(cmd, check=True)
    ass_file.unlink(missing_ok=True)
    joined.unlink(missing_ok=True)
    return out_file


# ---------- landscape (long) video ----------
LW, LH = 1920, 1080


def write_ass_long(path: Path, title: str, duration: float, hook: str = ""):
    font = CFG["font_name"]
    c = CFG["colors"]
    white, gold = ass_color(c["text"]), ass_color(c["accent"])
    deep, pill = ass_color(c["background"]), ass_color(c["cta_box"])
    ctat, hookbox = ass_color(c.get("cta_text", "#143F24")), ass_color(c.get("hook_box", c["background"]), "18")
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LW}
PlayResY: {LH}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lower,{font},60,{white},{white},{deep},{deep},1,0,0,0,100,100,0,0,3,26,0,1,80,80,90,1
Style: CTA,{font},44,{ctat},{ctat},{pill},{pill},1,0,0,0,100,100,0,0,3,22,0,2,80,80,70,1
Style: Hook,{font},124,{white},{white},&H64000000,&H64000000,1,0,0,0,100,100,0,0,1,0,5,5,60,60,0,1
Style: End,{font},90,{white},{white},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    t0 = float(CFG.get("hook_seconds", 3)) if hook else 0.5
    t_end = min(t0 + 8.0, duration)
    end_n = float(CFG.get("end_card_seconds", 3))
    cta_start = max(duration - 12.0 - end_n, t_end)
    lines = [
        f"Dialogue: 1,{ts(t0)},{ts(t_end)},Lower,,0,0,0,,{{\\fad(400,400)}}{wrap(title, 48)}",
        f"Dialogue: 1,{ts(cta_start)},{ts(duration)},CTA,,0,0,0,,{{\\fad(400,0)}}{CFG['call_to_action']}",
    ]
    lines += hook_line(wrap(hook, 24), LW // 2, LH // 2, "Hook", 1640, 124, deep, gold)
    lines += end_card_lines(LW, LH, duration, deep, white, gold, "End")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8-sig")


def render_long(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = "", cuts=None):
    joined = out_file.with_name(out_file.stem + "_joined.mp4")
    video, start, end = prepare(video, start, end, cuts, joined)
    dur = end - start
    ass_file = out_file.with_suffix(".ass")
    write_ass_long(ass_file, title, dur, hook)
    bg = CFG["colors"]["background"].lstrip("#")
    # logo sits on a small brand-green card in the top-right corner (not directly on the busy video)
    graph = (
        f"[0:v]scale={LW}:{LH}:force_original_aspect_ratio=decrease,"
        f"pad={LW}:{LH}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},setsar=1[base];"
        f"[base]ass='{ff_path(ass_file)}':fontsdir='{ff_path(FONTS)}'[b1];"
        f"[1:v]scale=360:-1[lg];"
        f"[b1]drawbox=x=40:y=32:w=380:h=124:color=0x{bg}@0.92:t=fill[b2];"
        f"[b2][lg]overlay=50:40[v]"
    )
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(video), "-i", str(LOGO),
           "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "128k", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
           "-movflags", "+faststart", str(out_file)]
    subprocess.run(cmd, check=True)
    ass_file.unlink(missing_ok=True)
    joined.unlink(missing_ok=True)
    return out_file


# ---------- thumbnail for long (landscape) videos ----------
TW, TH = 1280, 720


def make_thumbnail(clip: Path, text: str, out_jpg: Path, tag: str = "লাইভ ক্লাস"):
    """1280x720 brand thumbnail: Deep Green panel with big Bangla text and logo on the left, the most
    typical frame from the middle of the clip on the right, gold pill (accent only) at the bottom."""
    import json as _json
    c = CFG["colors"]
    font = CFG["font_name"]
    deep, white, gold = ass_color(c["background"]), ass_color(c["text"]), ass_color(c["accent"])
    ctat = ass_color(c.get("cta_text", "#143F24"))
    dur = float(_json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(clip)],
        capture_output=True, text=True, check=True).stdout)["format"]["duration"])
    frame = out_jpg.with_name(out_jpg.stem + "_frame.png")
    # middle of the clip (no title, hook or end card there); ffmpeg's thumbnail filter picks the most typical frame
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{dur * 0.3:.2f}",
                    "-t", f"{max(dur * 0.4, 1):.2f}", "-i", str(clip),
                    "-vf", "fps=2,thumbnail=40,crop=1140:1080:480:0,scale=760:720", "-frames:v", "1",
                    str(frame)], check=True)
    quote = text.strip().strip('"“”\'')
    lines = wrap(quote, 12)
    n = lines.count(r"\N") + 1
    size = 100 if n <= 2 else 84 if n == 3 else 68
    q = "{\\1c" + gold + "}“{\\1c" + white + "}"
    lines = q + lines + "{\\1c" + gold + "}”"
    ass = out_jpg.with_suffix(".ass")
    ass.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {TW}
PlayResY: {TH}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Big,{font},{size},{white},{white},&H64000000,&H64000000,1,0,0,0,100,100,0,0,1,0,3,4,0,0,0,1
Style: Pill,{font},38,{ctat},{ctat},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: Box,{font},10,{deep},{deep},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Box,,0,0,0,,{{\\pos(508,0)\\1c{gold}\\p1}}m 0 0 l 12 0 12 {TH} 0 {TH}{{\\p0}}
Dialogue: 1,0:00:00.00,0:00:01.00,Big,,0,0,0,,{{\\pos(44,{TH // 2 + 10})}}{lines}
Dialogue: 1,0:00:00.00,0:00:01.00,Box,,0,0,0,,{{\\pos(44,{TH - 104})\\1c{gold}\\p1}}m 12 0 l 228 0 b 235 0 240 5 240 12 l 240 56 b 240 63 235 68 228 68 l 12 68 b 5 68 0 63 0 56 l 0 12 b 0 5 5 0 12 0{{\\p0}}
Dialogue: 2,0:00:00.00,0:00:01.00,Pill,,0,0,0,,{{\\pos(164,{TH - 72})}}{tag}
""", encoding="utf-8-sig")
    bg = c["background"].lstrip("#")
    graph = (f"color=c=0x{bg}:s={TW}x{TH}:d=1[bg];[bg][0:v]overlay=520:0[b1];"
             f"[b1]ass='{ff_path(ass)}':fontsdir='{ff_path(FONTS)}'[b2];"
             f"[1:v]scale=300:-1[lg];[b2][lg]overlay=44:40[v]")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(frame), "-i", str(LOGO),
                    "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", "-q:v", "3", str(out_jpg)],
                   check=True)
    frame.unlink(missing_ok=True)
    ass.unlink(missing_ok=True)
    return out_jpg
