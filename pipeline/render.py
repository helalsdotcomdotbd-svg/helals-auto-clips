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


def theme(kind):
    """Three designs, same System B colours, logo and font (brand rule: gold only for 1-2 accents + CTA):
    class    = students speaking English in class (Deep Green panel, gold bar, green "লাইভ ক্লাস" tag)
    praise   = student praise / testimonial (Brand Green panel, big gold quote mark, white frame, white tag)
    progress = before / after of the same student (see render_progress)"""
    c = CFG["colors"]
    deep, white, gold = ass_color(c["background"]), ass_color(c["text"]), ass_color(c["accent"])
    green = ass_color(c.get("brand_green", "#1A5F32"))
    if not CFG.get("design_variants"):
        return {"panel": deep, "text": white, "bar": gold, "badge": "", "frame": False, "quote": False}
    if kind == "praise":
        return {"panel": green, "text": white, "bar": gold, "badge": "ছাত্রের মতামত", "frame": white, "quote": True,
                "badge_bg": white, "badge_fg": deep}
    if kind == "progress":
        return {"panel": deep, "text": white, "bar": gold, "badge": "আগে ও এখন", "frame": False, "quote": False,
                "badge_bg": green, "badge_fg": white}
    return {"panel": deep, "text": white, "bar": gold, "badge": "লাইভ ক্লাস", "frame": False, "quote": False,
            "badge_bg": green, "badge_fg": white}


def quote_shape(x, y, s, color, start, end, style, layer=5, extra=""):
    """Big opening quote mark (“) drawn as a vector shape, s = height in px."""
    k = s / 57
    one = "m 0 30 b 0 13 13 0 30 0 l 30 10 b 20 10 12 18 12 28 b 14 26 18 25 22 25 b 31 25 38 32 38 41 b 38 50 31 57 22 57 b 10 57 0 47 0 30"
    def scaled(dx):
        res, i = [], 0
        for t in one.split():
            if t.isalpha():
                res.append(t)
                continue
            v = float(t) + (dx if i % 2 == 0 else 0)
            res.append(str(int(round(v * k))))
            i += 1
        return " ".join(res)
    shape = scaled(0) + " " + scaled(46)
    return [f"Dialogue: {layer},{start},{end},{style},,0,0,0,,{{\\an7\\pos({x},{y})\\1c{color}\\bord0\\shad0{extra}\\p1}}"
            f"{shape}{{\\p0}}"]


def pill_w(text, size):
    return int(len(text) * size * 0.62 + size * 1.6)


def pill_box(x, y, text, size, bg, fg, start, end, style):
    """Rounded brand pill with text (x, y = centre). Width from the text length."""
    if not text:
        return []
    h = int(size * 1.7)
    w = pill_w(text, size)
    r = h // 2
    x0 = x - w // 2
    cx = x0 + w // 2
    shape = (f"m {r} 0 l {w - r} 0 b {w} 0 {w} {h} {w - r} {h} l {r} {h} b 0 {h} 0 0 {r} 0")
    return [f"Dialogue: 7,{start},{end},{style},,0,0,0,,{{\\an7\\pos({x0},{y - h // 2})\\1c{bg}\\bord0\\shad0\\p1}}"
            f"{shape}{{\\p0}}",
            f"Dialogue: 8,{start},{end},{style},,0,0,0,,{{\\an5\\pos({cx},{y + 2})\\fs{size}\\1c{fg}\\bord0\\shad0}}{text}"]


def hook_line(hook, x, y, style, panel_w, size, panel_color, bar_color, text_color=None, quote=False):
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
        f"Dialogue: 4,{t0},{t1},{style},,0,0,0,,{{\\an5\\pos({x},{y + 6}){pop}\\fad(0,250)"
        f"{('\\1c' + text_color + '\\shad0') if text_color else ''}}}{hook}",
    ] + (quote_shape(x0 + 28, y0 - int(size * 0.45), int(size * 0.9), ass_color(CFG['colors']['accent']), t0, t1,
                     style, 5, "\\fad(0,250)") if quote else [])


def layout():
    zoom = float(CFG.get("video_zoom", 1.0))
    bw = W - 2 * 64
    bh = int(bw * 9 / 16 * zoom) // 2 * 2
    top = 760
    return bw, bh, top


def write_ass(path: Path, title: str, duration: float, hook: str = "", kind: str = "class", extra=None):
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
        f"Dialogue: 1,{full},CTA,,0,0,0,,{wrap(CFG['call_to_action'], 32)}",
    ]
    th = theme(kind)
    if th["badge"]:
        lines += pill_box(W // 2, top - 56, th["badge"], 40, th["badge_bg"], th["badge_fg"], ts(0), ts(duration), "Deco")
    else:
        lines.append(f"Dialogue: 1,{full},Deco,,0,0,0,,{{\\pos({W // 2 - 60},{top - 44})\\p1}}m 0 0 l 120 0 120 8 0 8{{\\p0}}")
    if th["frame"]:  # thin frame around the video
        fx, fy, fw, fh = 64 - 8, top - 8, bw + 16, bh + 16
        lines.append(f"Dialogue: 0,{full},Deco,,0,0,0,,{{\\an7\\pos({fx},{fy})\\1a&HFF&\\3c{th['frame']}\\bord5\\shad0\\p1}}"
                     f"m 0 0 l {fw} 0 {fw} {fh} 0 {fh}{{\\p0}}")
    lines += hook_line(wrap(hook, 16), W // 2, top + bh // 2, "Hook", W - 128, 108, th["panel"], th["bar"],
                       th["text"], th["quote"])
    lines += extra(W, H, top, bh, "Deco") if extra else []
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


def render_short(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = "", cuts=None,
                 kind: str = "class", extra=None):
    joined = out_file.with_name(out_file.stem + "_joined.mp4")
    video, start, end = prepare(video, start, end, cuts, joined)
    zoom = float(CFG.get("video_zoom", 1.0))
    bw, bh, top = layout()
    dur = end - start
    ass_file = out_file.with_suffix(".ass")
    write_ass(ass_file, title, dur, hook, kind, extra)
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


def write_ass_long(path: Path, title: str, duration: float, hook: str = "", kind: str = "class", extra=None):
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
    th = theme(kind)
    lines += hook_line(wrap(hook, 24), LW // 2, LH // 2, "Hook", 1640, 124, th["panel"], th["bar"], th["text"], th["quote"])
    if th["badge"]:  # top-right corner, whole video
        bw_ = pill_w(th["badge"], 40)
        lines += pill_box(LW - 60 - bw_ // 2, 94, th["badge"], 40, th["badge_bg"], th["badge_fg"], ts(0), ts(duration), "CTA")
    lines += extra(LW, LH, 0, LH, "CTA") if extra else []
    if th["frame"]:  # thin line along the bottom edge
        lines.append(f"Dialogue: 0,{ts(0)},{ts(duration)},CTA,,0,0,0,,{{\\an7\\pos(0,{LH - 10})\\1c{th['frame']}\\bord0\\shad0\\p1}}"
                     f"m 0 0 l {LW} 0 {LW} 10 0 10{{\\p0}}")
    lines += end_card_lines(LW, LH, duration, deep, white, gold, "End")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8-sig")


def render_long(video: Path, start: float, end: float, title: str, out_file: Path, hook: str = "", cuts=None,
                kind: str = "class", extra=None):
    joined = out_file.with_name(out_file.stem + "_joined.mp4")
    video, start, end = prepare(video, start, end, cuts, joined)
    dur = end - start
    ass_file = out_file.with_suffix(".ass")
    write_ass_long(ass_file, title, dur, hook, kind, extra)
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


# ---------- before / after of the same student ----------
CARD_S = 2.0


def _part(video, start, end, cuts, out):
    """One part (good bits joined), normalised to 1920x1080, 30 fps, stereo 48 kHz so parts can be joined."""
    tmp = out.with_name(out.stem + "_j.mp4")
    v, a, b = prepare(video, start, end, cuts, tmp)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.2f}", "-to", f"{b:.2f}",
                    "-i", str(v), "-vf", f"scale={LW}:{LH}:force_original_aspect_ratio=decrease,"
                    f"pad={LW}:{LH}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30", "-af", "aresample=48000",
                    "-ac", "2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac",
                    "-b:a", "192k", str(out)], check=True)
    tmp.unlink(missing_ok=True)
    return b - a


def render_progress(before, after, title, out_file: Path, hook="", kind="short", gap_text="",
                    before_label="আগে", after_label="এখন"):
    """before/after = (video, start, end, cuts). Plays the student's earlier answer, a short brand card
    ("২ মাস পরে..."), then the same student now. Labels stay on screen so the change is clear."""
    c = CFG["colors"]
    deep, white, gold = ass_color(c["background"]), ass_color(c["text"]), ass_color(c["accent"])
    grey = ass_color("#3A3A3A")
    p1, p2 = out_file.with_name("pb_1.mp4"), out_file.with_name("pb_2.mp4")
    card = out_file.with_name("pb_card.mp4")
    d1 = _part(*before, p1)
    d2 = _part(*after, p2)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c=0x{c['background'].lstrip('#')}:s={LW}x{LH}:r=30:d={CARD_S}",
                    "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={CARD_S}",
                    "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(card)], check=True)
    joined = out_file.with_name("pb_all.mp4")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(p1), "-i", str(card),
                    "-i", str(p2), "-filter_complex",
                    "[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];[2:v]format=yuv420p[c];"
                    "[a][0:a][b][1:a][c][2:a]concat=n=3:v=1:a=1[v][au]", "-map", "[v]", "-map", "[au]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac", "-b:a", "192k",
                    str(joined)], check=True)
    t1, t2, t3 = d1, d1 + CARD_S, d1 + CARD_S + d2

    def extra(w, h, top, bh, style):
        short = w < h
        size = 44 if short else 42
        lx = (64 + 28 + pill_w(before_label, size) // 2) if short else (60 + pill_w(before_label, size) // 2)
        ly = (top + 52) if short else 220
        lx2 = (64 + 28 + pill_w(after_label, size) // 2) if short else (60 + pill_w(after_label, size) // 2)
        out = pill_box(lx, ly, before_label, size, grey, white, ts(0), ts(t1), style)
        out += pill_box(lx2, ly, after_label, size, white, deep, ts(t2), ts(t3), style)
        big = 110 if short else 120
        out += [f"Dialogue: 9,{ts(t1)},{ts(t2)},{style},,0,0,0,,{{\\an7\\pos(0,0)\\1c{deep}\\bord0\\shad0\\p1}}"
                f"m 0 0 l {w} 0 {w} {h} 0 {h}{{\\p0}}",
                f"Dialogue: 9,{ts(t1)},{ts(t2)},{style},,0,0,0,,{{\\an7\\pos({w // 2 - 70},{h // 2 - big})\\1c{gold}"
                f"\\bord0\\shad0\\p1}}m 0 0 l 140 0 140 10 0 10{{\\p0}}",
                f"Dialogue: 10,{ts(t1)},{ts(t2)},{style},,0,0,0,,{{\\an5\\pos({w // 2},{h // 2 + 20})\\fs{big}"
                f"\\1c{white}\\bord0\\shad0\\fad(150,150)}}{gap_text or 'কিছুদিন পরে...'}"]
        return out

    fn = render_short if kind == "short" else render_long
    fn(joined, 0, t3, title, out_file, hook, None, "progress", extra)
    for f in (p1, p2, card, joined):
        f.unlink(missing_ok=True)
    return out_file


# ---------- thumbnail for long (landscape) videos ----------
TW, TH = 1280, 720


def make_thumbnail(clip: Path, text: str, out_jpg: Path, tag: str = "লাইভ ক্লাস", kind: str = "class"):
    """1280x720 brand thumbnail: Deep Green panel with big Bangla text and logo on the left, the most
    typical frame from the middle of the clip on the right, gold pill (accent only) at the bottom."""
    import json as _json
    c = CFG["colors"]
    font = CFG["font_name"]
    deep, white, gold = ass_color(c["background"]), ass_color(c["text"]), ass_color(c["accent"])
    ctat = ass_color(c.get("cta_text", "#143F24"))
    panel_hex = c["background"]
    praise = CFG.get("design_variants") and kind == "praise"
    pill_bg = white if praise else gold  # praise: white tag, the gold goes to the big quote mark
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

    ty = TH // 2 + (50 if praise else 10)  # praise: text a bit lower to make room for the quote mark
    quote_mark = (quote_shape(44, ty - int(size * 1.25 * n / 2) - 92, 76, gold, "0:00:00.00", "0:00:01.00",
                              "Box", 2)[0] + "\n") if praise else ""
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
Dialogue: 1,0:00:00.00,0:00:01.00,Big,,0,0,0,,{{\\pos(44,{ty})}}{lines}
Dialogue: 1,0:00:00.00,0:00:01.00,Box,,0,0,0,,{{\\pos(44,{TH - 104})\\1c{pill_bg}\\p1}}m 12 0 l 228 0 b 235 0 240 5 240 12 l 240 56 b 240 63 235 68 228 68 l 12 68 b 5 68 0 63 0 56 l 0 12 b 0 5 5 0 12 0{{\\p0}}
Dialogue: 2,0:00:00.00,0:00:01.00,Pill,,0,0,0,,{{\\pos(164,{TH - 72})}}{tag}
{quote_mark}""", encoding="utf-8-sig")
    bg = panel_hex.lstrip("#")
    logo = LOGO
    graph = (f"color=c=0x{bg}:s={TW}x{TH}:d=1[bg];[bg][0:v]overlay=520:0[b1];"
             f"[b1]ass='{ff_path(ass)}':fontsdir='{ff_path(FONTS)}'[b2];"
             f"[1:v]scale=300:-1[lg];[b2][lg]overlay=44:40[v]")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(frame), "-i", str(logo),
                    "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", "-q:v", "3", str(out_jpg)],
                   check=True)
    frame.unlink(missing_ok=True)
    ass.unlink(missing_ok=True)
    return out_jpg
