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


def hook_line(hook, x, y, style):
    n = float(CFG.get("hook_seconds", 3))
    if not hook:
        return []
    return [f"Dialogue: 4,{ts(0)},{ts(n)},{style},,0,0,0,,{{\\an5\\pos({x},{y})\\fad(0,250)}}{hook}"]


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
    ctat, hookbox = ass_color(c.get("cta_text", "#143F24")), ass_color(c.get("hook_box", c["background"]), "30")
    bw, bh, top = layout()
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,{font},80,{white},{white},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,8,72,72,430,1
Style: CTA,{font},44,{ctat},{ctat},{pill},{pill},1,0,0,0,100,100,0,0,3,24,0,2,72,72,280,1
Style: Deco,{font},10,{gold},{gold},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: Hook,{font},88,{white},{white},{hookbox},{hookbox},1,0,0,0,100,100,0,0,3,28,0,5,40,40,0,1
Style: End,{font},88,{white},{white},&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    full = f"{ts(0)},{ts(duration)}"
    lines = [
        f"Dialogue: 1,{full},Title,,0,0,0,,{wrap(title, 26)}",
        f"Dialogue: 1,{full},Deco,,0,0,0,,{{\\pos({W // 2 - 60},{top - 44})\\p1}}m 0 0 l 120 0 120 8 0 8{{\\p0}}",
        f"Dialogue: 1,{full},CTA,,0,0,0,,{wrap(CFG['call_to_action'], 32)}",
    ]
    lines += hook_line(wrap(hook, 18), W // 2, top + bh // 2, "Hook")
    lines += end_card_lines(W, H, duration, ass_color(c["background"]), white, gold, "End")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8-sig")


def ff_path(p):
    return str(p).replace("\\", "/").replace(":", r"\:")


def render_short(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = ""):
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
    return out_file


# ---------- landscape (long) video ----------
LW, LH = 1920, 1080


def write_ass_long(path: Path, title: str, duration: float, hook: str = ""):
    font = CFG["font_name"]
    c = CFG["colors"]
    white, gold = ass_color(c["text"]), ass_color(c["accent"])
    deep, pill = ass_color(c["background"]), ass_color(c["cta_box"])
    ctat, hookbox = ass_color(c.get("cta_text", "#143F24")), ass_color(c.get("hook_box", c["background"]), "30")
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LW}
PlayResY: {LH}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lower,{font},60,{white},{white},{deep},{deep},1,0,0,0,100,100,0,0,3,26,0,1,80,80,90,1
Style: CTA,{font},44,{ctat},{ctat},{pill},{pill},1,0,0,0,100,100,0,0,3,22,0,2,80,80,70,1
Style: Hook,{font},88,{white},{white},{hookbox},{hookbox},1,0,0,0,100,100,0,0,3,30,0,5,80,80,0,1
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
    lines += hook_line(wrap(hook, 30), LW // 2, LH // 2, "Hook")
    lines += end_card_lines(LW, LH, duration, deep, white, gold, "End")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8-sig")


def render_long(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = ""):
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
    return out_file
