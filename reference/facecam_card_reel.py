"""Facecam-card reel: reference recipe for the edit style of the "GTA VI Accidents are crazy" reel.

See facecam_card_reel.md (same folder) for the shot-by-shot breakdown this script reproduces.

What it does, in edit order:
  1. Cold-open hook: the loudest ~2 s of the clip is played first, then the story starts from the beginning.
  2. Tight cuts: pauses longer than ~0.6 s are cut out (jump cuts), so there is no dead air.
  3. Layout (9:16): a facecam "card" with a gold border at the top, a title strip under it, and the gameplay
     cropped full-width filling the bottom ~65 %. A blurred, darkened copy of the gameplay fills the gaps.
  4. Captions: 1-3 words at a time, bold uppercase white with a black outline, and the word being
     spoken turns yellow. No bounce, so they stay easy to read. They sit at about 75 % of the frame height.
  5. Facecam punch-in: the facecam zooms in (x1.25) on the big reaction beat.
  6. Watermark: the handle (plus an optional logo) jumps between two spots every few seconds, which makes
     it hard to crop out.
  7. End card: the last frame freezes and dims to about 25 %, then the logo and handle fade in, with an
     optional sound effect. The game audio stops there.

Standalone: it needs Python 3.10+, numpy and an ffmpeg executable (found on PATH, through imageio-ffmpeg,
or through Januzz's own ffmpeg). faster-whisper is optional and only needed for automatic captions.

Example (run from the januzz folder):
    python reference/facecam_card_reel.py --src source.mp4 --out reel.mp4 ^
        --facecam 0.70,0.02,0.29,0.30 --title "GTA VI Accidents are crazy" ^
        --hook auto --punch auto --whisper --logo my_logo.png --sfx whoosh.wav

Box arguments (--facecam, --game) are x,y,w,h fractions of the source frame, the same format as
clip["edit"]["facecam"] in Januzz (see app/render/facecam.py). The --words file is [[start, end, word], ...]
in seconds from the start of --src, or a Januzz clip words.json ({"words": [...]}, clip-relative times,
so pass the clip file itself as --src).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

# ----------------------------------------------------------------------------------------------------------
# Style constants, measured from the reference reel (576x1024) and expressed as fractions of the frame
# ----------------------------------------------------------------------------------------------------------
W, H, FPS = 1080, 1920, 30

CAM_CARD = (0.037, 0.052, 0.926, 0.250)   # x, y, w, h of the facecam card
CAM_BORDER = 6                            # px at 1080x1920
CAM_BORDER_COLOR = "F5C826"               # gold
CAM_PUNCH_ZOOM = 1.25                     # facecam punch-in

TITLE_Y = 0.337                           # title strip centre
GAME_TOP = 0.352                          # gameplay starts here and runs to the bottom of the frame

CAPTION_Y = 0.752                         # caption centre
CAPTION_SIZE = 0.031                      # font size as a share of H
CAPTION_WHITE = "#FFFFFF"
CAPTION_ACTIVE = "#FFE100"                # the word being spoken
CAPTION_OUTLINE = "#000000"
CAPTION_MAX_WORDS = 3
CAPTION_MAX_GAP = 0.6                     # a longer pause starts a new caption group

# Watermark spots: (logo centre x, logo centre y). The handle text sits just under the logo.
WATERMARK_SPOTS = [(0.894, 0.262),        # bottom-right corner of the facecam card
                   (0.104, 0.574)]        # left edge of the gameplay
WATERMARK_HOP = 7.0                       # seconds before it jumps to the next spot
WATERMARK_LOGO = 0.036                    # logo height as a share of H

END_CARD = 4.0                            # seconds of freeze-frame end card
END_DIM = 0.75                            # black overlay opacity (0.75 leaves about 25 % brightness)
END_LOGO_Y = 0.557
END_LOGO = 0.075                          # logo height as a share of H

HOOK_LEN = 2.0                            # cold-open length
SILENCE_DB = -35                          # anything quieter counts as a pause
SILENCE_MIN = 0.6                         # cut pauses longer than this
SILENCE_KEEP = 0.12                       # keep this much of each pause so cuts don't clip words

FONT_CAPTION = ("Arial Black", "ariblk.ttf")       # swap for Montserrat ExtraBold if you have it
FONT_TITLE = ("Segoe UI Semibold", "seguisb.ttf")
FONT_HANDLE = ("Arial Black", "ariblk.ttf")

HINGLISH_HINT = ("Haan bhai, chalo GTA khelte hain. Kya kar raha hai tu? Bahut maza aa raha hai yaar, let's go! "
                 "Arre bhai, ye dekho, kitni mast car hai. Aapan ata jaato.")


# ----------------------------------------------------------------------------------------------------------
# ffmpeg helpers
# ----------------------------------------------------------------------------------------------------------
def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    try:  # Januzz's own lookup, when run from the januzz folder
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app import tools
        return tools.ffmpeg()
    except Exception:
        sys.exit("ffmpeg not found. Install it (winget install Gyan.FFmpeg) or pip install imageio-ffmpeg.")


FFMPEG = ""


def run(args: list[str], cwd: Path | None = None) -> str:
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", *args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        sys.exit(f"ffmpeg failed:\n{p.stderr[-3000:]}")
    return p.stderr


def probe(path: Path) -> dict:
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    err = p.stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
    v = re.search(r"Stream #.*Video:.*?(\d{2,5})x(\d{2,5})", err)
    if not v:
        sys.exit(f"No video stream in {path}")
    return {"duration": dur, "w": int(v[1]), "h": int(v[2]), "audio": "Audio:" in err}


def even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


# ----------------------------------------------------------------------------------------------------------
# 1) Analysis: loudest moment (for the hook and the punch-in), pauses (for the jump cuts)
# ----------------------------------------------------------------------------------------------------------
def loudness(src: Path, start: float, end: float, hop: float = 0.1) -> np.ndarray:
    """RMS level per `hop` seconds between start and end."""
    sr = 8000
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{start:.3f}",
                        "-t", f"{end - start:.3f}", "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True)
    a = np.frombuffer(p.stdout[: len(p.stdout) // 4 * 4], dtype=np.float32)
    n = int(sr * hop)
    if a.size < n:
        return np.zeros(1)
    a = a[: a.size // n * n].reshape(-1, n)
    return np.sqrt((a ** 2).mean(axis=1))


def loudest_time(src: Path, start: float, end: float, window: float = 0.5) -> float:
    rms = loudness(src, start, end)
    k = max(1, int(window / 0.1))
    smooth = np.convolve(rms, np.ones(k) / k, mode="same")
    return start + float(np.argmax(smooth)) * 0.1


def pauses(src: Path, start: float, end: float) -> list[tuple[float, float]]:
    err = run(["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src), "-vn",
               "-af", f"silencedetect=n={SILENCE_DB}dB:d={SILENCE_MIN}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else end - start
        out.append((start + s, start + e))
    return out


def body_segments(start: float, end: float, gaps: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Keep everything except the middle of each long pause."""
    segs, cur = [], start
    for s, e in gaps:
        cut_a, cut_b = s + SILENCE_KEEP, e - SILENCE_KEEP
        if cut_b - cut_a < 0.15:
            continue
        if cut_a > cur + 0.05:
            segs.append((cur, cut_a))
        cur = max(cur, cut_b)
    if end > cur + 0.05:
        segs.append((cur, end))
    return segs


def place(segs: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """(src_start, src_end, out_start) for each segment, laid end to end."""
    out, t = [], 0.0
    for a, b in segs:
        out.append((a, b, t))
        t += b - a
    return out


def map_ranges(ranges: list[tuple[float, float]], placed) -> list[tuple[float, float]]:
    """Source-time ranges to output-time ranges (a range shows up again wherever its footage repeats)."""
    out = []
    for ra, rb in ranges:
        for a, b, o in placed:
            lo, hi = max(a, ra), min(b, rb)
            if hi - lo > 0.05:
                out.append((o + lo - a, o + hi - a))
    return sorted(out)


def map_words(words: list, placed) -> list:
    out = []
    for a, b, o in placed:
        for s, e, w in words:
            if a <= s < b:
                out.append([o + s - a, o + min(e, b) - a, w])
    return sorted(out, key=lambda w: w[0])


# ----------------------------------------------------------------------------------------------------------
# 2) Timeline pass: hook + body segments concatenated into one near-lossless file
# ----------------------------------------------------------------------------------------------------------
def build_timeline(src: Path, placed, has_audio: bool, out: Path) -> None:
    parts, labels = [], []
    for i, (a, b, _) in enumerate(placed):
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,fps={FPS},setsar=1[v{i}]")
        if has_audio:
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                         f"aresample=48000,aformat=channel_layouts=stereo[a{i}]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={b - a:.3f}[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(placed)}:v=1:a=1[v][a]")
    run(["-y", "-i", str(src), "-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-c:a", "aac", "-b:a", "256k", str(out)])


# ----------------------------------------------------------------------------------------------------------
# 3) Captions + text (.ass)
# ----------------------------------------------------------------------------------------------------------
def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def clean(text: str) -> str:
    return " ".join(text.replace("{", "(").replace("}", ")").replace("\\", "/").split())


def group_words(words: list) -> list[list]:
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= CAPTION_MAX_WORDS or w[0] - cur[-1][1] > CAPTION_MAX_GAP
                    or re.search(r"[.!?,]$", cur[-1][2])):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def watermark_windows(dur: float) -> list[tuple[int, float, float]]:
    """(spot index, start, end): the watermark hops between spots every WATERMARK_HOP seconds."""
    out, t, i = [], 0.0, 0
    while t < dur:
        out.append((i % len(WATERMARK_SPOTS), t, min(dur, t + WATERMARK_HOP)))
        t += WATERMARK_HOP
        i += 1
    return out


def write_main_ass(path: Path, dur: float, words: list, title: str, handle: str, has_logo: bool) -> None:
    fs = int(H * CAPTION_SIZE)
    title = clean(title)
    title_fs = int(min(H * 0.042, W * 0.9 / max(1, 0.48 * len(title))))   # ~90 % of the width, like the reel
    handle_fs = int(H * 0.0135)
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Cap,{FONT_CAPTION[0]},{fs},{ass_color(CAPTION_WHITE)},{ass_color(CAPTION_WHITE)},"
        f"{ass_color(CAPTION_OUTLINE)},{ass_color('#000000', 0x70)},-1,0,0,0,100,100,1,0,1,{max(4, fs // 11)},2,5,40,40,0,1",
        f"Style: Title,{FONT_TITLE[0]},{title_fs},{ass_color('#FFFFFF')},{ass_color('#FFFFFF')},"
        f"{ass_color('#000000', 0x40)},{ass_color('#000000', 0x60)},0,0,0,0,100,100,0,0,1,1.5,3,5,20,20,0,1",
        f"Style: Handle,{FONT_HANDLE[0]},{handle_fs},{ass_color('#FFFFFF', 0x10)},{ass_color('#FFFFFF')},"
        f"{ass_color('#000000', 0x30)},{ass_color('#000000', 0x80)},0,0,0,0,100,100,1,0,1,2,0,5,10,10,0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if title:
        lines.append(f"Dialogue: 1,{ass_time(0)},{ass_time(dur + END_CARD)},Title,,0,0,0,,"
                     f"{{\\an5\\pos({W // 2},{int(H * TITLE_Y)})}}{title}")
    # Watermark handle (the logo itself is an overlay, see compose()).
    if handle:
        below = int(H * WATERMARK_LOGO * 0.95) if has_logo else 0
        for spot, a, b in watermark_windows(dur):
            x, y = WATERMARK_SPOTS[spot]
            px = min(max(int(W * x), int(W * 0.12)), int(W * 0.88))
            lines.append(f"Dialogue: 2,{ass_time(a)},{ass_time(b)},Handle,,0,0,0,,"
                         f"{{\\an5\\pos({px},{int(H * y) + below})}}{clean(handle)}")
    # Captions: one event per spoken word, with that word in the highlight colour.
    hi, wh = ass_color(CAPTION_ACTIVE), ass_color(CAPTION_WHITE)
    prepared = [[s, max(e, s + 0.08), clean(w).upper()] for s, e, w in words if clean(w) and s < dur]
    groups = group_words(prepared)
    for gi, g in enumerate(groups):
        g_end = g[-1][1] + 0.35
        if gi + 1 < len(groups):
            g_end = min(g_end, groups[gi + 1][0][0])
        g_end = min(dur, max(g_end, g[-1][0] + 0.15))
        for i, (s, _, _) in enumerate(g):
            end = g[i + 1][0] if i + 1 < len(g) else g_end
            if end <= s:
                continue
            text = " ".join(f"{{\\c{hi}}}{w}{{\\c{wh}}}" if k == i else w for k, (_, _, w) in enumerate(g))
            lines.append(f"Dialogue: 0,{ass_time(s)},{ass_time(end)},Cap,,0,0,0,,"
                         f"{{\\an5\\pos({W // 2},{int(H * CAPTION_Y)})}}{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def write_end_ass(path: Path, dur: float, handle: str, end_text: str, has_logo: bool) -> None:
    fs = int(H * (0.022 if has_logo else 0.032))
    y = int(H * (END_LOGO_Y + END_LOGO * 0.75)) if has_logo else int(H * END_LOGO_Y)
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "ScaledBorderAndShadow: yes",
        "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: End,{FONT_HANDLE[0]},{fs},{ass_color('#FFFFFF')},{ass_color('#FFFFFF')},{ass_color('#000000', 0x40)},"
        f"{ass_color('#000000', 0x80)},0,0,0,0,100,100,1,0,1,2,0,5,40,40,0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    a, b = ass_time(dur + 0.35), ass_time(dur + END_CARD)
    if handle:
        lines.append(f"Dialogue: 0,{a},{b},End,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fad(300,0)}}{clean(handle)}")
    if end_text:
        lines.append(f"Dialogue: 0,{a},{b},End,,0,0,0,,{{\\an5\\pos({W // 2},{y + int(fs * 1.6)})\\fad(300,0)"
                     f"\\fs{int(fs * 0.8)}}}{clean(end_text)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


# ----------------------------------------------------------------------------------------------------------
# 4) Compose pass
# ----------------------------------------------------------------------------------------------------------
def fill_crop(box_px: tuple[float, float, float, float], aspect: float, zoom: float = 1.0,
              focus_x: float = 0.5, face_bias: float = 0.5) -> str:
    """crop=w:h:x:y that takes `aspect` (w/h) out of box_px, zoomed in `zoom` times."""
    bx, by, bw, bh = box_px
    if bw / bh > aspect:
        cw, ch = bh * aspect, bh
    else:
        cw, ch = bw, bw / aspect
    cw, ch = cw / zoom, ch / zoom
    x = bx + (bw - cw) * focus_x
    y = by + (bh - ch) * face_bias
    return f"crop={even(cw)}:{even(ch)}:{int(x)}:{int(y)}"


def enable_expr(ranges: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ranges) or "0"


def compose(timeline: Path, info: dict, facecam, game, focus_x: float, punches, dur: float, logo: Path | None,
            sfx: Path | None, work: Path, out: Path) -> None:
    sw, sh = info["w"], info["h"]
    total = dur + END_CARD
    cx, cy = even(W * CAM_CARD[0]), even(H * CAM_CARD[1])
    cw, ch = even(W * CAM_CARD[2]), even(H * CAM_CARD[3])
    gy = even(H * GAME_TOP)
    gh = H - gy
    game_px = (game[0] * sw, game[1] * sh, game[2] * sw, game[3] * sh)
    cam_px = (facecam[0] * sw, facecam[1] * sh, facecam[2] * sw, facecam[3] * sh)

    inputs = ["-i", str(timeline)]
    logo_i = sfx_i = None
    if logo:
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{total:.3f}", "-i", str(logo)]
        logo_i = 1
    if sfx:
        inputs += ["-i", str(sfx)]
        sfx_i = 2 if logo else 1

    v = [
        # Freeze the last frame for the end card.
        f"[0:v]fps={FPS},setsar=1,tpad=stop_mode=clone:stop_duration={END_CARD:.3f},split=4[bgs][games][cams][camzs]",
        # Background: the gameplay, tiny, blurred, scaled back up and darkened.
        f"[bgs]{fill_crop(game_px, W / H)},scale={W // 8}:{H // 8},boxblur=6:2,scale={W}:{H},"
        f"eq=brightness=-0.12:saturation=1.15[bg]",
        # Gameplay: full width, from GAME_TOP to the bottom.
        f"[games]{fill_crop(game_px, W / gh, focus_x=focus_x)},scale={W}:{gh}:flags=lanczos,cas=0.35[game]",
        # Facecam card (+ a zoomed copy for the punch-ins).
        f"[cams]{fill_crop(cam_px, cw / ch, face_bias=0.4)},scale={cw}:{ch}:flags=lanczos,cas=0.5[cam]",
        f"[camzs]{fill_crop(cam_px, cw / ch, CAM_PUNCH_ZOOM, face_bias=0.4)},scale={cw}:{ch}:flags=lanczos,cas=0.5[camz]",
        f"[bg][game]overlay=0:{gy}[l1]",
        f"[l1][cam]overlay={cx}:{cy}[l2]",
        f"[l2][camz]overlay={cx}:{cy}:enable='{enable_expr(punches)}'[l3]",
        f"[l3]drawbox=x={cx - CAM_BORDER}:y={cy - CAM_BORDER}:w={cw + 2 * CAM_BORDER}:h={ch + 2 * CAM_BORDER}:"
        f"color=0x{CAM_BORDER_COLOR}@1:t={CAM_BORDER}[l4]",
        "[l4]ass=filename=main.ass:fontsdir=fonts[l5]",
    ]
    label = "l5"
    if logo_i is not None:
        windows = watermark_windows(dur)
        n = len(WATERMARK_SPOTS)
        small, big = even(H * WATERMARK_LOGO), even(H * END_LOGO)
        v.append(f"[{logo_i}:v]format=rgba,split=2[lgs][lgb]")
        v.append(f"[lgs]scale=-2:{small}:flags=lanczos,split={n}" + "".join(f"[wm{i}]" for i in range(n)))
        for i, (x, y) in enumerate(WATERMARK_SPOTS):
            rng = [(a, b) for s, a, b in windows if s == i]
            v.append(f"[{label}][wm{i}]overlay=x={int(W * x)}-w/2:y={int(H * y)}-h/2:enable='{enable_expr(rng)}'[w{i}]")
            label = f"w{i}"
    # End card: dim everything, then the big logo and handle on top.
    v.append(f"[{label}]drawbox=x=0:y=0:w=iw:h=ih:color=black@{END_DIM}:t=fill:enable='gte(t,{dur:.3f})'[dim]")
    label = "dim"
    if logo_i is not None:
        v.append(f"[lgb]scale=-2:{even(H * END_LOGO)}:flags=lanczos,fade=t=in:st={dur:.3f}:d=0.35:alpha=1[lgbf]")
        v.append(f"[{label}][lgbf]overlay=x=(W-w)/2:y={int(H * END_LOGO_Y)}-h/2:enable='gte(t,{dur:.3f})'[endlogo]")
        label = "endlogo"
    v.append(f"[{label}]ass=filename=end.ass:fontsdir=fonts,fade=t=out:st={total - 0.4:.3f}:d=0.4,setsar=1,format=yuv420p[vout]")

    # Audio: the game audio stops on the freeze (short fade to avoid a click), optional SFX on the end card.
    a = [f"[0:a]aresample=48000,aformat=channel_layouts=stereo,afade=t=out:st={max(0.0, dur - 0.12):.3f}:d=0.12,"
         f"apad=whole_dur={total:.3f}[ga]"]
    alabel = "ga"
    if sfx_i is not None:
        ms = int(dur * 1000)
        a.append(f"[{sfx_i}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[sfx]")
        a.append("[ga][sfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]")
        alabel = "mix"
    a.append(f"[{alabel}]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")

    run(["-y", *inputs, "-filter_complex", ";".join(v + a), "-map", "[vout]", "-map", "[aout]",
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-t", f"{total:.3f}", "-movflags", "+faststart",
         str(out.resolve())], cwd=work)


# ----------------------------------------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------------------------------------
def parse_box(s: str) -> tuple[float, float, float, float]:
    vals = [float(x) for x in s.split(",")]
    if len(vals) != 4 or not all(0 <= x <= 1 for x in vals):
        raise argparse.ArgumentTypeError("expected x,y,w,h as fractions between 0 and 1")
    return tuple(vals)


def parse_ranges(s: str | None) -> list[tuple[float, float]] | str:
    if not s or s == "auto":
        return s or []
    out = []
    for part in s.split(","):
        a, b = part.split("-")
        out.append((float(a), float(b)))
    return out


def load_words(path: Path | None) -> list:
    if not path:
        return []
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("words", [])
    return [[float(s), float(e), str(w)] for s, e, w in data]


def whisper_words(media: Path, model: str, mode: str) -> list:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("faster-whisper is not installed, so there are no captions (pip install faster-whisper).")
        return []
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(media), "-vn",
                        "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True)
    audio = np.frombuffer(p.stdout[: len(p.stdout) // 4 * 4], dtype=np.float32).copy()
    args = {"task": "translate"} if mode == "english" else {} if mode == "original" else \
        {"language": "en", "hotwords": HINGLISH_HINT}
    segs, _ = WhisperModel(model, device="cpu", compute_type="int8").transcribe(
        audio, word_timestamps=True, vad_filter=True, beam_size=3, condition_on_previous_text=False, **args)
    return [[w.start, w.end, w.word.strip()] for s in segs for w in (s.words or []) if w.word.strip()]


def copy_fonts(dst: Path, extra: Path | None) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    sources = [Path("C:/Windows/Fonts")] + ([extra] if extra else [])
    for name in {FONT_CAPTION[1], FONT_TITLE[1], FONT_HANDLE[1]}:
        for d in sources:
            if (d / name).is_file() and not (dst / name).exists():
                shutil.copy2(d / name, dst / name)
    if extra and extra.is_dir():
        for f in extra.glob("*.[ot]tf"):
            if not (dst / f.name).exists():
                shutil.copy2(f, dst / f.name)


def main() -> None:
    global FFMPEG
    ap = argparse.ArgumentParser(description="Render a clip in the facecam-card reel style.")
    ap.add_argument("--src", type=Path, required=True, help="source clip (stream section with the facecam in it)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--facecam", type=parse_box, required=True, help="facecam box x,y,w,h (fractions)")
    ap.add_argument("--game", type=parse_box, default=(0.0, 0.0, 1.0, 1.0),
                    help="gameplay area x,y,w,h (default: the whole frame)")
    ap.add_argument("--focus-x", type=float, default=0.5, help="0 = left ... 1 = right: where the gameplay crop sits")
    ap.add_argument("--start", type=float, default=0.0, help="clip start in --src (seconds)")
    ap.add_argument("--end", type=float, default=0.0, help="clip end in --src (seconds, 0 = end of file)")
    ap.add_argument("--title", default="", help="title strip under the facecam")
    ap.add_argument("--handle", default="@Kaustehh", help="watermark / end card handle ('' to turn off)")
    ap.add_argument("--end-text", default="", help="optional second line on the end card, e.g. 'Full stream on YouTube'")
    ap.add_argument("--logo", type=Path, help="PNG with transparency: watermark + end card logo")
    ap.add_argument("--sfx", type=Path, help="sound effect played when the end card appears")
    ap.add_argument("--hook", default="auto", help="'auto' (loudest moment), 'off', or a source range like 16.6-18.6")
    ap.add_argument("--punch", default="auto", help="facecam punch-in: 'auto', 'off', or source ranges '24.4-28.9,...'")
    ap.add_argument("--no-tighten", action="store_true", help="keep the pauses (no jump cuts)")
    ap.add_argument("--words", type=Path, help="captions: [[start, end, word], ...] in --src time")
    ap.add_argument("--whisper", action="store_true", help="captions from faster-whisper when --words isn't given")
    ap.add_argument("--whisper-model", default="small")
    ap.add_argument("--caption-language", default="hinglish", choices=("hinglish", "english", "original"))
    ap.add_argument("--fonts-dir", type=Path, help="extra fonts folder (for example the Januzz fonts folder)")
    ap.add_argument("--work", type=Path, help="folder for intermediate files (default: next to --out)")
    args = ap.parse_args()

    FFMPEG = find_ffmpeg()
    src = args.src.resolve()
    info = probe(src)
    start = max(0.0, args.start)
    end = args.end if args.end > 0 else info["duration"]
    if end - start < 2:
        sys.exit("The clip has to be at least 2 seconds long.")
    work = (args.work or args.out.resolve().parent / (args.out.stem + "_work")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    copy_fonts(work / "fonts", args.fonts_dir)

    # Where the big moment is: it drives both the cold-open hook and the auto punch-in.
    peak = loudest_time(src, start, end) if "auto" in (args.hook, args.punch) else None

    segs: list[tuple[float, float]] = []
    hook = parse_ranges(args.hook) if args.hook != "off" else []
    if hook == "auto":
        a = min(max(start, peak - HOOK_LEN / 2), end - HOOK_LEN)
        hook = [(a, a + HOOK_LEN)]
    segs += hook
    gaps = [] if args.no_tighten else pauses(src, start, end)
    segs += body_segments(start, end, gaps)
    placed = place(segs)
    dur = placed[-1][2] + placed[-1][1] - placed[-1][0]
    cut = sum(min(e, end) - max(s, start) for s, e in gaps) if gaps else 0.0
    print(f"Timeline: {len(placed)} segments, {dur:.1f}s"
          + (f" (hook {hook[0][0]:.1f}-{hook[0][1]:.1f}s first)" if hook else "")
          + (f", {len(gaps)} pauses tightened (~{cut:.1f}s)" if gaps else ""))

    punch = parse_ranges(args.punch) if args.punch != "off" else []
    if punch == "auto":
        punch = [(max(start, peak - 0.3), min(end, peak + 2.5))]
    punches = map_ranges(punch, placed)

    timeline = work / "timeline.mp4"
    build_timeline(src, placed, info["audio"], timeline)

    if args.words:
        words = map_words(load_words(args.words), placed)
    elif args.whisper:
        print("Transcribing with faster-whisper...")
        words = whisper_words(timeline, args.whisper_model, args.caption_language)
    else:
        words = []
    (work / "words.json").write_text(json.dumps([[round(s, 3), round(e, 3), w] for s, e, w in words],
                                                ensure_ascii=False), encoding="utf-8")

    logo = args.logo.resolve() if args.logo else None
    write_main_ass(work / "main.ass", dur, words, args.title, args.handle, logo is not None)
    write_end_ass(work / "end.ass", dur, args.handle, args.end_text, logo is not None)
    compose(timeline, info, args.facecam, args.game, min(1.0, max(0.0, args.focus_x)), punches, dur, logo,
            args.sfx.resolve() if args.sfx else None, work, args.out)
    print(f"Done: {args.out.resolve()}  ({dur + END_CARD:.1f}s, {W}x{H}, {len(words)} caption words, "
          f"{len(punches)} punch-in(s))")


if __name__ == "__main__":
    main()
