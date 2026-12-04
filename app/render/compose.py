"""Render one clip: HD section → captions → voice-over → layout, colour, text, fades → MP4 + thumbnail."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from pathlib import Path

from .. import ingest, store, tools
from ..config import CHANNEL, DATA_DIR
from ..signals import transcript as trmod
from ..tools import CommandFailed
from . import autosound, captions, fx as fxmod, library, reel, sfx as sfxmod, story, themes, tts, whisper

DEFAULT_EDIT = {
    "format": "9:16",
    "resolution": 1080,            # 720 | 1080 | 1440 | 2160 (width of a vertical video)
    "fps": 30,                     # 30 | 60 (60 = smoother but about twice as slow to render)
    "quality": "high",             # standard | high | max
    "layout": "blur",
    "zoom": 1.0,
    "focus_x": 0.5,
    "facecam": None,
    "top_ratio": 0.4,
    "facecam_position": "top",     # top | bottom
    "facecam_clarity": 2,          # 0 off | 1 normal | 2 strong
    "blur_strength": 1.0,          # background blur for the Blur layout (0 – 3)
    "adjust": {"brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "sharpness": 0.0, "vignette": False},
    "fade": {"in": 0.0, "out": 0.0},
    "captions": {"enabled": True, "style": "pop", "words_per_line": 3, "uppercase": True, "size": "m",
                 "scale": 1.0, "y": 0, "offset": 0.0, "position": "auto", "source": "auto",
                 "his_only": True},        # only the streamer's words (the game shows its own subtitles)
    "words_override": None,        # [[start, end, word], …] in stream time — your edited caption text
    "theme": "januzz",
    "colors": {},
    "font": "",
    "hook": {"text": "", "duration": 3.0, "size": 1.0, "position": "top"},
    "progress_bar": True,
    "credit": CHANNEL["handle"],
    "credit_position": "top",      # top | bottom | off
    "outro": {"enabled": True, "text": f"Full stream on YouTube → {CHANNEL['handle']}", "duration": 2.5},
    "voiceover": {"enabled": False, "text": "", "engine": "", "voice": "", "start": 0.3, "volume": 1.0,
                  "duck": "medium"},
    "audio": {"game_volume": 1.0},
    "loudnorm": True,
    # Reel editing — automatic, every part can be switched off or set by hand (see render/reel.py)
    "reel": {"hook": "auto",          # auto | off — play the biggest reaction first (cold open)
             "hook_len": 2.0, "hook_at": None,      # seconds; hook_at = clip time of the moment to show first
             "tighten": True,          # cut dead air (nobody talks and nothing loud happens)
             "max_gap": 0.6,
             "punch": "auto",          # auto | off — facecam zooms in on the reaction
             "punch_zoom": 1.25, "punch_ranges": None,   # [[a, b], …] clip seconds to set them by hand
             "watermark_hop": True,    # the credit jumps between two spots (hard to crop out)
             "end_card": True,         # freeze the last frame, dim it, logo + handle + a "boom"
             "end_sfx": True, "title": "",
             # Story cut (render/story.py): a long range (a whole event) is condensed into one reel that
             # still makes sense — setup → big moment → reaction → ending, ~30–60 s
             "story": "auto",          # auto | off
             "story_len": "auto",      # auto (25–58 s, by how much good stuff there is) | 30 | 45 | 60 | 90
             "story_keep": None, "story_drop": None,   # [[a, b], …] stream seconds you kept / removed by hand
             # Sound + visual hits on the beats that matter (render/sfx.py)
             "sfx": "auto",            # auto | off
             "sfx_volume": 1.0,
             "sfx_list": None,         # [{"t", "kind", "gain"}] reel seconds — your own placement
             "flash": True, "shake": True, "emoji": True, "labels": True,
             "memes": True,            # trending meme sounds on what he says / does (your Sounds library)
             "zoomcuts": True,         # gameplay steps a little closer on every other part
             # learned from viral streamer reels (reference/edit_patterns.md)
             "takeover": True,         # gameplay full screen while pure action plays
             "mood_grade": True,       # black & white on fail / awkward beats
             "music_drop": True,       # the beat cuts out on the punchline
             "cutaways": True,         # reaction-meme pictures from your Sounds library
             # background music: auto (your track for the story's mood, else the built-in bed) | off |
             # a library id | "bed:<name>"; its beat drop lands on the big moment
             "music": "auto", "music_volume": 0.12},
}
STORY_MIN = 70.0            # ranges longer than this (and longer than the target + 15 s) get the story cut
END_CARD = 2.0              # seconds of freeze-frame end card (viral reels end fast — 2 s, not more)
LOGO_FILE = Path(__file__).resolve().parents[2] / "web" / "assets" / "logo-face.png"
BOOM = ("aevalsrc=0.85*sin(2*PI*(42+150*exp(-9*t))*t)*exp(-4.2*t)+0.22*sin(2*PI*88*t)*exp(-7*t)"
        ":s=48000:d=1.4")   # a deep "boom" made by ffmpeg itself — no copyrighted sound

SCALE = "lanczos"


def merge_edit(edit: dict | None) -> dict:
    out = copy.deepcopy(DEFAULT_EDIT)
    for k, v in (edit or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def _even_floor(x: float) -> int:
    return max(0, int(x // 2) * 2)


def _f(v, default: float, lo: float, hi: float) -> float:
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def out_size(edit: dict) -> tuple[int, int]:
    w, h = themes.FORMATS.get(edit.get("format"), (1080, 1920))
    res = int(edit.get("resolution") or 1080)
    if res not in (720, 1080, 1440, 2160):
        res = 1080
    k = res / 1080
    return _even(w * k), _even(h * k)


def _fit(sw: int, sh: int, W: int, H: int) -> tuple[float, float]:
    a = sw / sh
    return (W, W / a) if a > W / H else (H * a, H)


def _crop_for_aspect(sw: int, sh: int, aspect: float, zoom: float, focus_x: float) -> tuple[int, int, int, int]:
    if sw / sh > aspect:
        cw, ch = sh * aspect, sh
    else:
        cw, ch = sw, sw / aspect
    zoom = max(1.0, zoom)
    cw, ch = min(_even(cw / zoom), sw - sw % 2), min(_even(ch / zoom), sh - sh % 2)
    cx = _even_floor((sw - cw) * min(1.0, max(0.0, focus_x)))
    cy = _even_floor((sh - ch) / 2)
    return cw, ch, cx, cy


def video_bottom_px(edit: dict, W: int, H: int, sw: int, sh: int) -> int | None:
    """Bottom edge of the gameplay box for layouts that leave empty space under it (same maths as video_graph)."""
    layout = edit.get("layout")
    if layout in ("blur", "gradient"):
        _, fh = _fit(sw, sh, W, H)
        ch = min(_even(fh * max(1.0, float(edit.get("zoom") or 1.0))), H)
        return _even_floor((H - ch) / 2) + ch
    if layout == "fit":
        _, fh = _fit(sw, sh, W, H)
        fh = min(_even(fh), H)
        return _even_floor((H - fh) / 2) + fh
    return None


def split_top_px(edit: dict, H: int) -> int | None:
    """Height of the facecam panel in the split layout."""
    if edit.get("layout") != "split" or not edit.get("facecam"):
        return None
    return _even(H * min(0.6, max(0.2, float(edit.get("top_ratio") or 0.4))))


def seam_y(edit: dict, H: int) -> int | None:
    cam = split_top_px(edit, H)
    if cam is None:
        return None
    return cam if edit.get("facecam_position", "top") != "bottom" else H - cam


def cam_filters(upscale: float, clarity: int) -> str:
    """Make a small, enlarged webcam look clean: remove compression blocks, enlarge with a high-quality
    scaler (done by the caller), then sharpen with contrast-adaptive sharpening."""
    if clarity <= 0 or upscale <= 1.1:
        return ""
    if clarity == 1:
        return f",cas={min(0.8, 0.45 + 0.1 * upscale):.2f}"
    return f",cas={min(0.95, 0.6 + 0.12 * upscale):.2f},unsharp=3:3:0.3"


def cam_denoise(upscale: float, clarity: int) -> str:
    if clarity <= 0 or upscale <= 1.1:
        return ""
    return "hqdn3d=1.2:1.2:0:0," if clarity == 1 else "hqdn3d=2.5:2:0:0,"


def _enable(ranges) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ranges) or "0"


ZOOM_CUT = 1.1           # zoom cuts: the gameplay steps this much closer on every other part


def _game_panel(gw: int, gh: int, gx: int, gy: int, W: int, Hp: int, game_sharp, zoomcuts) -> list[str]:
    """The gameplay panel ([games] → [game]); with zoom cuts, a tighter crop takes over on those parts."""
    if not zoomcuts:
        return [f"[games]crop={gw}:{gh}:{gx}:{gy},scale={W}:{Hp}:flags={SCALE}{game_sharp(W / gw)}[game]"]
    zw, zh = _even(gw / ZOOM_CUT), _even(gh / ZOOM_CUT)
    zx, zy = gx + _even_floor((gw - zw) / 2), gy + _even_floor((gh - zh) / 2)
    return [f"[games]split=2[gsn][gsz]",
            f"[gsn]crop={gw}:{gh}:{gx}:{gy},scale={W}:{Hp}:flags={SCALE}{game_sharp(W / gw)}[gamen]",
            f"[gsz]crop={zw}:{zh}:{zx}:{zy},scale={W}:{Hp}:flags={SCALE}{game_sharp(W / zw)}[gamez]",
            f"[gamen][gamez]overlay=0:0:enable='{_enable(zoomcuts)}'[game]"]


def video_graph(edit: dict, W: int, H: int, sw: int, sh: int, fps: int, theme: dict, bg_index: int | None,
                ass_rel: str | None, dur: float, punches=None, end: dict | None = None,
                hits: dict | None = None) -> list[str]:
    """punches: [(a, b)] output seconds where the facecam (or picture) zooms in.
    end: {"logo_index": i | None} adds a freeze-frame end card of END_CARD seconds after `dur`.
    hits: {"flash": [t], "shake": [[a, b]], "emoji": [{"index", "t", "box", "big"}]} — hits on the big moments."""
    punches = punches or []
    hits = hits or {}
    pz = _f((edit.get("reel") or {}).get("punch_zoom"), 1.25, 1.05, 2.0)
    layout = edit["layout"]
    zoom = _f(edit.get("zoom"), 1.0, 1.0, 3.0)
    focus = _f(edit.get("focus_x"), 0.5, 0.0, 1.0)
    primary = theme["primary"].lstrip("#")
    adj = edit.get("adjust") or {}
    sharp = _f(adj.get("sharpness"), 0.0, 0.0, 1.0)

    def game_sharp(enlarge: float) -> str:
        """Sharpen the gameplay only if you asked for it, or (gently) if it is being enlarged."""
        if sharp > 0.01:
            return f",cas={sharp:.2f}"
        return ",cas=0.35" if enlarge > 1.1 else ""

    parts: list[str] = []
    if layout in ("split", "card") and not edit.get("facecam"):
        layout = "blur"
    cam_punched = False
    if layout in ("blur", "gradient"):
        fw, fh = _fit(sw, sh, W, H)
        sfw, sfh = _even(fw * zoom), _even(fh * zoom)
        gs = game_sharp(sfw / sw)
        cw, ch = min(sfw, W), min(sfh, H)
        cx, cy = _even_floor((sfw - cw) * focus), _even_floor((sfh - ch) / 2)
        crop = f",crop={cw}:{ch}:{cx}:{cy}" if (cw < sfw or ch < sfh) else ""
        if layout == "blur":
            strength = _f(edit.get("blur_strength"), 1.0, 0.0, 3.0)
            bw, bh = _even(W / 8), _even(H / 8)
            blur = f"boxblur={max(1, int(round(4 * strength)))}:2," if strength > 0.05 else ""
            parts.append(f"[0:v]fps={fps},setsar=1,split=2[bgs][fgs]")
            parts.append(f"[bgs]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
                         f"{blur}scale={W}:{H},eq=brightness=-0.07:saturation=1.2[bg]")
            parts.append(f"[fgs]scale={sfw}:{sfh}:flags={SCALE}{crop}{gs}[fg]")
        else:
            parts.append(f"[{bg_index}:v]scale={W}:{H},setsar=1,fps={fps}[bg]")
            parts.append(f"[0:v]fps={fps},setsar=1,scale={sfw}:{sfh}:flags={SCALE}{crop}{gs}[fg]")
        parts.append(f"[bg][fg]overlay=x={(W - cw) // 2}:y={_even_floor((H - ch) / 2)}[base0]")
    elif layout == "split":
        box = edit["facecam"]
        cam_h = split_top_px(edit, H)
        bx = _even_floor(min(max(0.0, box["x"]), 0.98) * sw)
        by = _even_floor(min(max(0.0, box["y"]), 0.98) * sh)
        bw = max(2, min(_even(box["w"] * sw), sw - bx - (sw - bx) % 2))
        bh = max(2, min(_even(box["h"] * sh), sh - by - (sh - by) % 2))
        gw, gh, gx, gy = _crop_for_aspect(sw, sh, W / (H - cam_h), zoom, focus)
        clarity = int(_f(edit.get("facecam_clarity"), 2, 0, 2))
        upscale = max(W / bw, cam_h / bh)
        parts.append(f"[0:v]fps={fps},setsar=1,split={3 if punches else 2}[cams][games]" + ("[camzs]" if punches else ""))
        parts.append(f"[cams]crop={bw}:{bh}:{bx}:{by},{cam_denoise(upscale, clarity)}scale={W}:{cam_h}:"
                     f"force_original_aspect_ratio=increase:flags={SCALE},crop={W}:{cam_h}"
                     f"{cam_filters(upscale, clarity)}[cam]")
        parts += _game_panel(gw, gh, gx, gy, W, H - cam_h, game_sharp, hits.get("zoomcuts"))
        order = "[game][cam]" if edit.get("facecam_position") == "bottom" else "[cam][game]"
        line_y = (H - cam_h if edit.get("facecam_position") == "bottom" else cam_h) - 3
        parts.append(f"{order}vstack=inputs=2,drawbox=x=0:y={line_y}:w={W}:h=6:color=0x{primary}@1:t=fill[split0]")
        if punches:
            zw, zh = _even(bw / pz), _even(bh / pz)
            zx, zy = bx + _even_floor((bw - zw) / 2), by + _even_floor((bh - zh) * 0.4)
            parts.append(f"[camzs]crop={zw}:{zh}:{zx}:{zy},{cam_denoise(upscale * pz, clarity)}scale={W}:{cam_h}:"
                         f"force_original_aspect_ratio=increase:flags={SCALE},crop={W}:{cam_h}"
                         f"{cam_filters(upscale * pz, clarity)}[camz]")
            cy0 = H - cam_h if edit.get("facecam_position") == "bottom" else 0
            parts.append(f"[split0][camz]overlay=0:{cy0}:enable='{_enable(punches)}'[base0]")
            cam_punched = True
        else:
            parts.append("[split0]null[base0]")
    elif layout == "card":
        # Reaction-reel card: facecam card with a gold border on top, title strip (captions file), gameplay
        # filling the bottom ~65 %, blurred + darkened gameplay behind everything.
        box = edit["facecam"]
        bx = _even_floor(min(max(0.0, box["x"]), 0.98) * sw)
        by = _even_floor(min(max(0.0, box["y"]), 0.98) * sh)
        bw = max(2, min(_even(box["w"] * sw), sw - bx - (sw - bx) % 2))
        bh = max(2, min(_even(box["h"] * sh), sh - by - (sh - by) % 2))
        cx, cy, cw, ch = _even(W * 0.037), _even(H * 0.052), _even(W * 0.926), _even(H * 0.250)
        gy0 = _even(H * 0.352)
        gh_out = H - gy0
        border = max(2, _even(6 * W / 1080))
        aspect = cw / ch
        if bw / bh > aspect:
            fw, fh = _even(bh * aspect), bh
        else:
            fw, fh = bw, _even(bw / aspect)
        fx, fy = bx + _even_floor((bw - fw) / 2), by + _even_floor((bh - fh) * 0.4)
        clarity = int(_f(edit.get("facecam_clarity"), 2, 0, 2))
        upscale = cw / max(2, fw)
        gw, gh, gx, gy = _crop_for_aspect(sw, sh, W / gh_out, zoom, focus)
        n = 4 if punches else 3
        parts.append(f"[0:v]fps={fps},setsar=1,split={n}[bgs][games][cams]" + ("[camzs]" if punches else ""))
        parts.append(f"[bgs]scale={_even(W / 8)}:{_even(H / 8)}:force_original_aspect_ratio=increase,"
                     f"crop={_even(W / 8)}:{_even(H / 8)},boxblur=6:2,scale={W}:{H},eq=brightness=-0.12:saturation=1.15[bg]")
        parts += _game_panel(gw, gh, gx, gy, W, gh_out, game_sharp, hits.get("zoomcuts"))
        parts.append(f"[cams]crop={fw}:{fh}:{fx}:{fy},{cam_denoise(upscale, clarity)}scale={cw}:{ch}:flags={SCALE}"
                     f"{cam_filters(upscale, clarity)}[cam]")
        parts.append(f"[bg][game]overlay=0:{gy0}[c1]")
        parts.append(f"[c1]drawbox=x={cx - border}:y={cy - border}:w={cw + 2 * border}:h={ch + 2 * border}:"
                     f"color=0xF5C826@1:t={border}[c2]")
        if punches:
            zw, zh = _even(fw / pz), _even(fh / pz)
            zx, zy = fx + _even_floor((fw - zw) / 2), fy + _even_floor((fh - zh) * 0.4)
            parts.append(f"[camzs]crop={zw}:{zh}:{zx}:{zy},{cam_denoise(upscale * pz, clarity)}scale={cw}:{ch}:"
                         f"flags={SCALE}{cam_filters(upscale * pz, clarity)}[camz]")
            parts.append(f"[c2][cam]overlay={cx}:{cy}[c3]")
            parts.append(f"[c3][camz]overlay={cx}:{cy}:enable='{_enable(punches)}'[base0]")
            cam_punched = True
        else:
            parts.append(f"[c2][cam]overlay={cx}:{cy}[base0]")
    elif layout == "crop":
        gw, gh, gx, gy = _crop_for_aspect(sw, sh, W / H, zoom, focus)
        parts.append(f"[0:v]fps={fps},setsar=1,crop={gw}:{gh}:{gx}:{gy},scale={W}:{H}:flags={SCALE}{game_sharp(W / gw)}[base0]")
    else:  # fit
        fw, fh = _fit(sw, sh, W, H)
        fw, fh = min(_even(fw), W), min(_even(fh), H)
        parts.append(f"[0:v]fps={fps},setsar=1,scale={fw}:{fh}:flags={SCALE}{game_sharp(fw / sw)},pad={W}:{H}:"
                     f"{_even_floor((W - fw) / 2)}:{_even_floor((H - fh) / 2)}:color=black[base0]")

    # no facecam to punch into: zoom the whole picture on the reaction instead
    label = "base0"
    if punches and not cam_punched:
        parts.append(f"[base0]split=2[pb][pzs]")
        parts.append(f"[pzs]crop=iw/{pz:.3f}:ih/{pz:.3f}:(iw-iw/{pz:.3f})/2:(ih-ih/{pz:.3f})*0.4,scale={W}:{H}:flags={SCALE}[pzz]")
        parts.append(f"[pb][pzz]overlay=0:0:enable='{_enable(punches)}'[base0p]")
        label = "base0p"
    # action takeover: when the GAME is the show (a crash, a stunt, he's silent), the facecam steps aside and the
    # gameplay fills the whole screen for that part — then the split comes back
    takeover = [(max(0.0, float(a)), min(dur, float(b))) for a, b in hits.get("takeover") or [] if float(b) - float(a) >= 1.0]
    if takeover and edit.get("layout") in ("card", "split") and edit.get("facecam"):
        tw, th, tx, ty = _crop_for_aspect(sw, sh, W / H, max(1.0, zoom), focus)
        parts.append(f"[0:v]fps={fps},setsar=1,crop={tw}:{th}:{tx}:{ty},scale={W}:{H}:flags={SCALE}{game_sharp(W / tw)}[takev]")
        parts.append(f"[{label}][takev]overlay=0:0:enable='{_enable(takeover)}'[takeo]")
        label = "takeo"
    # colour & finishing on the whole picture
    b = _f(adj.get("brightness"), 0.0, -0.4, 0.4)
    c = _f(adj.get("contrast"), 1.0, 0.5, 1.8)
    s = _f(adj.get("saturation"), 1.0, 0.0, 2.5)
    chain = []
    if abs(b) > 0.001 or abs(c - 1) > 0.001 or abs(s - 1) > 0.001:
        chain.append(f"eq=brightness={b:.3f}:contrast={c:.3f}:saturation={s:.3f}")
    if adj.get("vignette"):
        chain.append("vignette=angle=PI/5")
    if chain:
        parts.append(f"[{label}]{','.join(chain)}[base1]")
        label = "base1"
    # camera shake on the big moment (only those frames are processed: trim → crop/scale → overlay back)
    amp = max(4, _even(W * 0.012))
    for k, (a, b) in enumerate(hits.get("shake") or []):
        a, b = max(0.0, float(a)), min(dur, float(b))
        if b - a < 0.1:
            continue
        span = b - a
        xe = f"clip({amp}+{amp}*sin(2*PI*t*13)*({b:.3f}-t)/{span:.3f},0,{2 * amp})"
        ye = f"clip({amp}+{amp}*cos(2*PI*t*11)*({b:.3f}-t)/{span:.3f},0,{2 * amp})"
        parts.append(f"[{label}]split=2[shk{k}a][shk{k}b]")
        parts.append(f"[shk{k}b]trim=start={a:.3f}:end={b:.3f},crop=w=iw-{2 * amp}:h=ih-{2 * amp}:x='{xe}':y='{ye}',"
                     f"scale={W}:{H}:flags=bicubic[shk{k}c]")
        parts.append(f"[shk{k}a][shk{k}c]overlay=0:0:eof_action=pass[shk{k}]")
        label = f"shk{k}"
    # white flash: bright for 2 frames, then fades
    # (strong on the big moment, soft on a time skip): [t, strength] or just t
    flashes = []
    for f in hits.get("flash") or []:
        t, st = (float(f[0]), float(f[1])) if isinstance(f, (list, tuple)) else (float(f), 1.0)
        if 0 <= t < dur:
            flashes.append((t, st))
    if flashes:
        steps = [(0.0, 0.06, 0.75), (0.06, 0.13, 0.4), (0.13, 0.22, 0.15)]
        boxes = []
        for strength in sorted({st for _, st in flashes}, reverse=True):
            ts = [t for t, st in flashes if st == strength]
            for s0, s1, al in steps:
                boxes.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{al * strength:.2f}:t=fill:enable='"
                             + "+".join(f"between(t,{t + s0:.3f},{t + s1:.3f})" for t in ts) + "'")
        parts.append(f"[{label}]{','.join(boxes)}[flashd]")
        label = "flashd"
    # reaction-meme cutaways (your pictures): full screen for a beat, pushing in slightly
    for k, c in enumerate(hits.get("cutaways") or []):
        t0, d = float(c["t"]), float(c.get("d") or 0.7)
        parts.append(f"[{c['index']}:v]scale={_even(W * 1.06)}:{_even(H * 1.06)}:force_original_aspect_ratio=increase,"
                     f"crop={_even(W * 1.06)}:{_even(H * 1.06)},zoompan=z='min(1.06,1+0.08*on/{max(1, int(d * fps))})':"
                     f"d=1:x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':s={W}x{H}:fps={fps},trim=duration={d:.3f},"
                     f"setsar=1,format=yuv420p,setpts=PTS-STARTPTS+{t0:.3f}/TB[cut{k}]")
        parts.append(f"[{label}][cut{k}]overlay=0:0:eof_action=pass[cutd{k}]")
        label = f"cutd{k}"
    # mood grade: black & white on the "uh-oh" beats (a fail, an awkward silence) or for the whole tense part
    grade = [(float(a), float(b)) for a, b in hits.get("grade") or [] if float(b) > float(a)]
    if grade:
        parts.append(f"[{label}]hue=s='if({_enable(grade)},0,1)',eq=contrast='if({_enable(grade)},1.12,1)':eval=frame[graded]")
        label = "graded"
    # emoji pops: next to the facecam (card / split) or on the right, above the captions
    for k, e in enumerate(hits.get("emoji") or []):
        box = int(e["box"])
        if edit.get("layout") == "card" and edit.get("facecam"):
            x, y = int(W * 0.963 - box * 0.8), int(H * 0.302 - box * 0.72)
        elif edit.get("layout") == "split" and edit.get("facecam"):
            cam_h = split_top_px(edit, H) or int(H * 0.4)
            seam = cam_h if edit.get("facecam_position", "top") != "bottom" else H - cam_h
            x, y = W - int(box * 1.02), max(0, seam - int(box * 0.75))
        else:
            x, y = W - int(box * 1.05), int(H * 0.26)
        if not e.get("big"):
            x -= int(box * 0.35)
        parts.append(f"[{e['index']}:v]format=rgba,setpts=PTS-STARTPTS+{float(e['t']):.3f}/TB[emo{k}]")
        parts.append(f"[{label}][emo{k}]overlay=x={x}:y={y}:eof_action=pass:format=auto[emod{k}]")
        label = f"emod{k}"
    total = dur
    if end is not None:                       # freeze-frame end card: hold the last frame, dim it, logo on top
        total = dur + END_CARD
        parts.append(f"[{label}]tpad=stop_mode=clone:stop_duration={END_CARD:.3f},"
                     f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.75:t=fill:enable='gte(t,{dur:.3f})'[endd]")
        label = "endd"
        if end.get("logo_index") is not None:
            lh = _even(H * (0.15 if H > W else 0.22))
            parts.append(f"[{end['logo_index']}:v]format=rgba,scale=-2:{lh}:flags={SCALE},"
                         f"fade=t=in:st={dur:.3f}:d=0.35:alpha=1[endlogo]")
            parts.append(f"[{label}][endlogo]overlay=x=(W-w)/2:y={int(H * 0.557)}-h/2:enable='gte(t,{dur:.3f})'[endl]")
            label = "endl"
    if ass_rel:
        parts.append(f"[{label}]ass=filename='{ass_rel}':fontsdir='fonts'[subbed]")
        label = "subbed"
    if edit.get("progress_bar"):
        bar_h = _even(H * 0.006)
        parts.append(f"color=c=0x{primary}:s={W}x{bar_h}:r={fps}:d={dur:.3f}[barsrc]")
        parts.append(f"[{label}][barsrc]overlay=x='-w+w*t/{max(0.1, dur):.3f}':y=0:eof_action=pass[barred]")
        label = "barred"
    fade = edit.get("fade") or {}
    fin, fout = _f(fade.get("in"), 0, 0, 3), _f(fade.get("out"), 0, 0, 3)
    fades = []
    if fin > 0.01:
        fades.append(f"fade=t=in:st=0:d={fin:.2f}")
    if fout > 0.01:
        fades.append(f"fade=t=out:st={max(0.0, total - fout):.2f}:d={fout:.2f}")
    parts.append(f"[{label}]{','.join(fades + ['format=yuv420p'])}[vout]")
    return parts


def audio_graph(edit: dict, has_audio: bool, null_index: int | None, vo_index: int | None, dur: float,
                end: dict | None = None, sfx: list | None = None, music: dict | None = None) -> list[str]:
    """end: {"sfx_index": i | None} — the game sound stops on the freeze frame, a "boom" lands with the logo.
    sfx: [(input_index, t, gain)] sound hits; music: {"index", "gain"} background track, ducked under the voice."""
    vo = edit.get("voiceover") or {}
    game_vol = _f((edit.get("audio") or {}).get("game_volume"), 1.0, 0.0, 2.0)
    vol = f",volume={game_vol:.2f}" if abs(game_vol - 1) > 0.001 else ""
    parts = [f"[0:a]aresample=48000,aformat=channel_layouts=stereo{vol}[a0]" if has_audio
             else f"[{null_index}:a]aformat=channel_layouts=stereo[a0]"]
    label = "a0"
    if vo_index is not None:
        ratio = {"low": 3, "medium": 8, "high": 20}.get(vo.get("duck", "medium"), 8)
        delay = int(max(0.0, float(vo.get("start") or 0)) * 1000)
        vvol = _f(vo.get("volume"), 1.0, 0.1, 3.0)
        parts += [
            f"[{vo_index}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vvol:.2f},adelay={delay}:all=1,apad[vo]",
            "[vo]asplit=2[vo1][vo2]",
            f"[a0][vo1]sidechaincompress=threshold=0.015:ratio={ratio}:attack=15:release=350[duck]",
            "[duck][vo2]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amixed]",
        ]
        label = "amixed"
    if sfx:
        for k, item in enumerate(sfx):
            idx, t, gain = item[0], item[1], item[2]
            parts.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={float(gain):.3f},"
                         f"adelay={int(max(0.0, float(t)) * 1000)}:all=1[sx{k}]")
        voice = [k for k, item in enumerate(sfx) if len(item) > 3 and item[3]]
        others = [f"[sx{k}]" for k in range(len(sfx)) if k not in voice]
        if voice:       # a meme VOICE ("Fahh", "Are baap re") ducks the stream + music so it's heard clearly
            if len(voice) > 1:
                parts.append(f"{''.join(f'[sx{k}]' for k in voice)}amix=inputs={len(voice)}:duration=longest:"
                             f"dropout_transition=0:normalize=0[vmix0]")
            else:
                parts.append(f"[sx{voice[0]}]anull[vmix0]")
            parts += ["[vmix0]asplit=2[vmA][vmB]", "[vmB]apad[vmSC]",
                      f"[{label}][vmSC]sidechaincompress=threshold=0.015:ratio=7:attack=8:release=280[vducked]"]
            label = "vducked"
            others.append("[vmA]")
        parts.append(f"[{label}]{''.join(others)}amix=inputs={len(others) + 1}:duration=first:dropout_transition=0:"
                     f"normalize=0[asfx]")
        label = "asfx"
    total = dur
    if end is not None:
        total = dur + END_CARD
        parts.append(f"[{label}]afade=t=out:st={max(0.0, dur - 0.12):.3f}:d=0.12,apad=whole_dur={total:.3f}[aend]")
        label = "aend"
        if end.get("sfx_index") is not None:
            ms = int(dur * 1000 + 150)
            parts.append(f"[{end['sfx_index']}:a]aformat=channel_layouts=stereo,volume=0.9,adelay={ms}:all=1[boom]")
            parts.append(f"[{label}][boom]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aboom]")
            label = "aboom"
    if music is not None:
        # a quiet bed from the start of the story to the end card (it rings out there); it dips whenever anything
        # else is loud — his voice, a meme, a hit
        st = max(0.0, min(dur - 0.5, float(music.get("start") or 0.0)))
        ln = max(0.5, total - st)
        parts += [
            f"[{label}]asplit=2[mainA][mainSC]",
            f"[{music['index']}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{ln:.3f},asetpts=PTS-STARTPTS,"
            f"volume={float(music.get('gain') or 0.12):.3f},afade=t=in:d=0.5,afade=t=out:st={max(0.0, ln - 1.6):.3f}:d=1.6,"
            f"adelay={int(st * 1000)}:all=1,apad=whole_dur={total:.3f}"
            + (f",volume='if({_enable(music['mute'])},0.03,1)':eval=frame" if music.get("mute") else "") + "[mus]",
            "[mus][mainSC]sidechaincompress=threshold=0.03:ratio=5:attack=30:release=450[musd]",
            "[mainA][musd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amus]",
        ]
        label = "amus"
    chain = []
    if edit.get("loudnorm", True):
        chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    fade = edit.get("fade") or {}
    fin, fout = _f(fade.get("in"), 0, 0, 3), _f(fade.get("out"), 0, 0, 3)
    if fin > 0.01:
        chain.append(f"afade=t=in:st=0:d={fin:.2f}")
    if fout > 0.01:
        chain.append(f"afade=t=out:st={max(0.0, total - fout):.2f}:d={fout:.2f}")
    chain.append("aresample=48000")
    parts.append(f"[{label}]{','.join(chain)}[aout]")
    return parts


def clip_words_absolute(project: dict, clip: dict) -> tuple[list, str]:
    """Caption words in stream time for the clip's range — your edits first, then the last render's
    words, then YouTube captions. Used by the caption text editor."""
    start, end = float(clip["start"]), float(clip["end"])
    edit = merge_edit(clip.get("edit"))
    if edit.get("words_override"):
        return [w for w in edit["words_override"] if w[1] > start and w[0] < end], "edited"
    cache = store.read_json(store.clip_dir(project["id"], clip["id"]) / "words.json") or {}
    if (cache.get("key") or [None])[0] == "story" and story_mode(edit.get("reel") or {}, start, end):
        absw = [w for w in cache.get("abs") or [] if not trmod.is_foreign(w[2])]
        if absw:
            return absw, cache.get("source", "")
    cached = cache.get("words") or []
    # Words saved by an older version can be Bengali/Arabic (misdetected YouTube captions): never reuse those.
    if cached and not any(trmod.is_foreign(w[2]) for w in cached) \
            and cache.get("key", [None, None])[:2] == [start, end] and len(cache.get("key", [])) >= 4:
        return [[round(s + start, 3), round(e + start, 3), w] for s, e, w in cached], cache.get("source", "")
    tr = trmod.english_only(store.read_json(store.project_dir(project["id"]) / "transcript.json"))
    source = "none" if not tr else (f"whisper · {tr['mode']}" if tr.get("mode") else "youtube")
    return [[round(s + start, 3), round(e + start, 3), w] for s, e, w in trmod.words_between(tr, start, end)], source


def _covered(tr: dict, start: float, end: float) -> bool:
    """True if the (partial) transcript has speech near both ends of the clip — i.e. that stretch was listened to."""
    if not tr.get("partial"):
        return True
    segs = tr.get("segments") or []
    return any(s <= start + 4 for s, e, _ in segs if e >= start) and any(e >= end - 4 for s, e, _ in segs if s <= end)


def _words(project: dict, clip: dict, edit: dict, src: Path, settings: dict, job) -> tuple[list, str]:
    cap = edit["captions"]
    if not cap.get("enabled", True):
        return [], "off"
    start, end = float(clip["start"]), float(clip["end"])
    offset = _f(cap.get("offset"), 0.0, -5.0, 5.0)

    def shifted(words):
        return [[s + offset, e + offset, w] for s, e, w in words] if abs(offset) > 0.001 else words

    if edit.get("words_override"):
        rel = [[round(s - start, 3), round(e - start, 3), w] for s, e, w in edit["words_override"]
               if e > start and s < end]
        return shifted(rel), "edited"
    cdir = src.parent
    cache = store.read_json(cdir / "words.json") or {}
    want = cap.get("source", "auto")
    mode = settings.get("caption_language", "hinglish")
    key = [start, end, want, mode, _caption_model(settings)]
    if cache.get("key") == key and not any(trmod.is_foreign(w[2]) for w in cache.get("words", [])):
        return shifted(cache.get("words", [])), cache.get("source", "")
    words, used = [], "none"
    # Free and instant: the analysis already transcribed the top moments in this caption language.
    tr = trmod.english_only(store.read_json(store.project_dir(project["id"]) / "transcript.json"))
    if want == "auto" and tr and tr.get("mode") == mode and _covered(tr, start, end):
        words = trmod.words_between(tr, start, end)
        if words:
            store.write_json(cdir / "words.json", {"key": key, "words": words, "source": f"whisper · {mode}"})
            return shifted(words), f"whisper · {mode}"
    if want in ("auto", "whisper") and whisper.available():
        job.stage("captions", f"Writing word-by-word captions ({mode})…")
        try:
            res = whisper.transcribe(src, _caption_model(settings), settings.get("whisper_device", "cpu"),
                                     mode, cancel=job.cancel, on_frac=job.progress, duration=end - start,
                                     hint=_hint(project, [(start, end)]))
            words, used = res["words"], f"whisper · {mode}"
        except tools.Cancelled:
            raise
        except Exception as e:
            job.log(f"Whisper failed ({str(e)[:200]}) — using YouTube captions instead")
    if not words and want in ("auto", "youtube"):
        tr = trmod.english_only(store.read_json(store.project_dir(project["id"]) / "transcript.json"))
        words = trmod.words_between(tr, start, end)
        used = "youtube" if words else "none"
    store.write_json(cdir / "words.json", {"key": key, "words": words, "source": used})
    return shifted(words), used


def _cue(c, dur: float) -> dict | None:
    """A sound cue in one shape: {"t", "sound" (built-in kind or "lib:<id>"), "label", "voice", "gain", …}."""
    if not isinstance(c, dict):
        return None
    sound = c.get("sound") or c.get("kind")
    try:
        t = float(c.get("t"))
    except (TypeError, ValueError):
        return None
    if not sound or not (0 <= t < dur):
        return None
    lib = sound.startswith("lib:")
    ent = library.entry(sound[4:]) if lib else None
    if lib and not ent:
        return None
    if not lib and sound not in sfxmod.KINDS:
        return None
    voice = c.get("voice")
    if voice is None:
        voice = bool(ent.get("voice", True)) if lib else False
    label = c.get("label") or (ent["name"] if lib else sfxmod.KINDS[sound].split(" — ")[0])
    gain = c.get("gain") or ((0.85 if voice else 0.6) if lib else sfxmod.GAIN.get(sound, 0.5))
    out = {"t": round(t, 2), "sound": sound, "label": label, "voice": bool(voice), "gain": float(gain)}
    for k in ("path", "event", "why"):
        if c.get(k):
            out[k] = c[k]
    return out


def _caption_model(settings: dict) -> str:
    return settings.get("caption_model") or settings.get("whisper_model") or "medium"


def _hint(project: dict, ranges) -> str:
    """Words the stream's own captions have for these ranges — handed to Whisper so names and game terms
    ("Vicky", "Frankie", "backstage") come out right. Only words already in English letters: Hindi-script
    loanwords would come out as rough spellings ("skrin"), which would only confuse it."""
    tr = store.read_json(store.project_dir(project["id"]) / "transcript.json") or {}
    seen, out = set(), []
    for s, e, w in tr.get("words") or []:
        if any(e > a and s < b for a, b in ranges) and not trmod.is_foreign(w):
            for tok in w.replace(">>", " ").split():
                tok = tok.strip(".,!?\"'()[]").lower()
                if len(tok) >= 4 and tok.isalpha() and tok not in seen and tok not in _STOP:
                    seen.add(tok)
                    out.append(tok)
    return " ".join(out[:45])


_STOP = set("that this with have what your from they were there their about would could should which when then them "
            "into just like know right okay yeah well here some more been will".split())


def _voiceover(edit: dict, cdir: Path, settings: dict, job) -> Path | None:
    vo = edit["voiceover"]
    text = " ".join((vo.get("text") or "").split())
    if not vo.get("enabled") or not text:
        return None
    engine = vo.get("engine") or settings.get("tts_engine", "edge")
    voice = vo.get("voice") or (settings.get("tts_voice") if engine == "edge" else
                                settings.get("elevenlabs_voice_id") if engine == "elevenlabs" else "")
    sig = hashlib.sha1(json.dumps([text, engine, voice]).encode()).hexdigest()[:12]
    meta = store.read_json(cdir / "voiceover.json") or {}
    if meta.get("sig") == sig and Path(meta.get("path", "")).exists():
        return Path(meta["path"])
    job.stage("voiceover", f"Recording the voice-over ({engine})…")
    path = tts.synthesize(text, engine, voice, cdir, settings)
    store.write_json(cdir / "voiceover.json", {"sig": sig, "path": str(path)})
    return path


def _thumbnail(final: Path, t: float, text: str, theme: dict, out: Path) -> None:
    raw = out.with_name("thumb_raw.png")
    tools.run([tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(final),
               "-frames:v", "1", str(raw)], timeout=120)
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(raw).convert("RGB")
    text = captions.clean_text(text).upper()
    if text:
        W, H = img.size
        draw = ImageDraw.Draw(img)
        ff = themes.font_file(theme.get("font", "Impact"))
        size = int(W * 0.11)
        font = ImageFont.truetype(str(ff), size) if ff else ImageFont.load_default()
        words, lines, cur = text.split(), [], ""
        for w in words:
            test = (cur + " " + w).strip()
            if draw.textlength(test, font=font) > W * 0.86 and cur:
                lines.append(cur)
                cur = w
            else:
                cur = test
        if cur:
            lines.append(cur)
        y = int(H * 0.16)
        for i, line in enumerate(lines[:4]):
            tw = draw.textlength(line, font=font)
            fill = theme["primary"] if i % 2 == 0 else theme["text"]
            draw.text(((W - tw) / 2, y), line, font=font, fill=fill, stroke_width=max(4, size // 12),
                      stroke_fill=theme["outline"])
            y += int(size * 1.08)
    img.save(out, quality=95)
    raw.unlink(missing_ok=True)


def _meta(project: dict, clip: dict, moment: dict | None) -> dict:
    j = (moment or {}).get("judge") or {}
    src = project["source"]
    who = _creator(project)
    channel = src.get("channel") or who["name"]
    lines = [f"🎥 Full stream: {src['url']}" if src.get("url") else "",
             f"🔔 Subscribe: {who['url']}"]
    credit_line = "\n".join(x for x in lines if x)
    title = clip.get("title") or j.get("title") or f"{channel} stream moment"
    tags = list(j.get("hashtags") or [])
    for t in (who["handle"].replace("@", "#"), "#gaming", "#shorts"):
        if t.lower() not in (x.lower() for x in tags):
            tags.append(t)
    desc = j.get("description") or f"Best moment from {channel}'s stream."
    tag_line = " ".join(tags[:8])
    return {
        "title": title,
        "hashtags": tags[:8],
        "youtube_title": (title + (" #Shorts" if "#shorts" not in title.lower() else ""))[:100],
        "youtube_description": f"{desc}\n\n{credit_line}\n\n{tag_line}",
        "instagram_caption": f"{title}\n\n{desc}\nFollow {who['handle']} on YouTube for the full streams!\n\n{tag_line}",
        "tiktok_caption": f"{title} {tag_line}"[:2200],
    }


def _creator(project: dict) -> dict:
    from ..channel import creator
    return creator(project.get("source"))


def story_mode(rcfg: dict, start: float, end: float) -> bool:
    """Long ranges (a whole event) get the story cut; short ones are already one moment."""
    if (rcfg or {}).get("story", "auto") == "off":
        return False
    want = rcfg.get("story_len")
    tgt = float(want) if str(want).isdigit() else story.AUTO_MAX
    return end - start >= max(STORY_MIN, tgt + 15.0)


def _story_parts(project: dict, clip: dict, rcfg: dict, splan: dict, cdir: Path, settings: dict, job,
                 max_h: int) -> tuple[list[dict], list, tuple | None]:
    """Download only the parts the story keeps (in HD), and lay them out: hook first, then the story."""
    duration = float((project.get("source") or {}).get("duration") or 0) or 1e12
    hl = min(3.0, max(1.0, float(rcfg.get("hook_len") or 2.0)))
    main = splan.get("main_peak")
    hook = None
    if rcfg.get("hook", "auto") != "off" and main is not None:
        a = round(max(splan["range"][0], main - hl * 0.45), 2)
        hook = (a, round(a + hl, 2))
    segs = [(float(a), float(b)) for a, b, _ in splan["segments"]]
    groups: list[list[float]] = []
    for a, b in sorted(segs + ([hook] if hook else [])):
        if groups and a - groups[-1][1] <= 8.0:
            groups[-1][1] = max(groups[-1][1], b)
        else:
            groups.append([a, b])
    pieces = []
    for i, (g0, g1) in enumerate(groups):
        p0, p1 = round(max(0.0, g0 - 0.4), 2), round(min(duration, g1 + 0.4), 2)
        f = cdir / f"piece_{p0:.2f}_{p1:.2f}_{max_h}.mp4"
        if not f.exists():
            job.stage("fetch", f"Downloading the HD parts of the story ({i + 1} of {len(groups)})…")
            ingest.fetch_section(project, p0, p1, f, settings, max_height=max_h, cancel=job.cancel,
                                 on_frac=job.progress, log=job.log)
        pieces.append({"path": str(f), "start": p0, "end": p1})
    used = {Path(p["path"]).name for p in pieces}
    for f in cdir.glob("piece_*.mp4"):
        if f.name not in used:
            f.unlink(missing_ok=True)
    placed, t = [], 0.0
    if hook:
        placed.append((hook[0], hook[1], 0.0))
        t = hook[1] - hook[0]
    for a, b in segs:
        placed.append((a, b, round(t, 3)))
        t += b - a
    return pieces, placed, hook


def _story_words(project: dict, clip: dict, edit: dict, timeline: Path, placed, settings: dict, job,
                 hook_out: float = 0.0) -> tuple[list, str]:
    """Captions for a story reel: Whisper on the finished timeline (only what's in the reel gets transcribed).
    words.json keeps both the reel-time words and stream-time words (for the caption editor)."""
    cap = edit["captions"]
    if not cap.get("enabled", True):
        return [], "off"
    offset = _f(cap.get("offset"), 0.0, -5.0, 5.0)

    def shifted(ws):
        return [[s + offset, e + offset, w] for s, e, w in ws] if abs(offset) > 0.001 else ws

    if edit.get("words_override"):
        return shifted(reel.map_words(edit["words_override"], placed)), "edited"
    cdir = timeline.parent
    mode = settings.get("caption_language", "hinglish")
    want = cap.get("source", "auto")
    key = ["story", hashlib.sha1(json.dumps([[round(a, 2), round(b, 2)] for a, b, _ in placed]).encode()).hexdigest()[:12],
           want, mode, _caption_model(settings)]
    cache = store.read_json(cdir / "words.json") or {}
    if cache.get("key") == key and not any(trmod.is_foreign(w[2]) for w in cache.get("words", [])):
        return shifted(cache.get("words", [])), cache.get("source", "")
    words, used = [], "none"
    if want in ("auto", "whisper") and whisper.available():
        job.stage("captions", f"Writing word-by-word captions ({mode})…")
        try:
            res = whisper.transcribe(timeline, _caption_model(settings), settings.get("whisper_device", "cpu"),
                                     mode, cancel=job.cancel, on_frac=job.progress,
                                     hint=_hint(project, [(a, b) for a, b, _ in placed]))
            words, used = res["words"], f"whisper · {mode}"
        except tools.Cancelled:
            raise
        except Exception as e:
            job.log(f"Whisper failed ({str(e)[:200]}) — using YouTube captions instead")
    if not words and want in ("auto", "youtube"):
        tr = trmod.english_only(store.read_json(store.project_dir(project["id"]) / "transcript.json"))
        if tr:
            words = reel.map_words([w for w in tr["words"] if placed and w[1] > placed[0][0] - 600], placed)
            used = "youtube" if words else "none"
    # the same words in stream time (story part only, not the hook) — what the caption editor shows
    absw = []
    for s, e, w in words:
        if s < hook_out - 0.01:
            continue
        for a, b, o in placed:
            if o <= s < o + (b - a):
                absw.append([round(a + s - o, 3), round(a + min(e, o + b - a) - o, 3), w])
                break
    store.write_json(cdir / "words.json", {"key": key, "words": words, "abs": absw, "source": used})
    return shifted(words), used


def render_clip(project: dict, cid: str, settings: dict, job) -> None:
    pid = project["id"]
    clip = store.load_clip(pid, cid)
    if clip is None:
        raise RuntimeError("Clip not found")
    edit = merge_edit(clip.get("edit"))
    who = _creator(project)
    if not who["own"]:
        # a stream from another channel: credit THAT creator (unless you typed your own credit / end text),
        # and the face logo on the end card is Januzz's home channel, so leave it out
        if edit.get("credit") == CHANNEL["handle"]:
            edit["credit"] = who["handle"]
        if isinstance(edit.get("outro"), dict) and CHANNEL["handle"] in (edit["outro"].get("text") or ""):
            edit["outro"]["text"] = edit["outro"]["text"].replace(CHANNEL["handle"], who["handle"])
    cdir = store.clip_dir(pid, cid)
    cdir.mkdir(parents=True, exist_ok=True)
    start, end = float(clip["start"]), float(clip["end"])
    if end - start < 1:
        raise RuntimeError("The clip is shorter than 1 second.")
    rcfg = edit.get("reel") or {}
    moments = store.load_moments(pid)
    moment = next((m for m in moments if m.get("id") == clip.get("moment_id")), None)
    category = (moment or {}).get("category") or "other"
    enc_pick = tools.pick_encoder(settings.get("encoder", "auto"))
    # Split layouts enlarge the small webcam, so they take the best resolution the stream has; other layouts
    # only shrink the picture, so 1080p is enough (and faster).
    split = edit.get("layout") in ("split", "card") and edit.get("facecam")
    max_h = 2160 if int(edit.get("resolution") or 1080) > 1080 else (1440 if split else 1080)

    # 0) story cut: a long range (a whole event) → the parts that tell the story
    splan = None
    if story_mode(rcfg, start, end):
        job.stage("story", "Picking the parts that tell the story…")
        members = [m for m in moments if start <= float(m.get("peak", -1)) <= end]
        hl = min(3.0, max(1.0, float(rcfg.get("hook_len") or 2.0))) if rcfg.get("hook", "auto") != "off" else 0.0
        try:
            splan = story.plan(project, start, end, members, target=rcfg.get("story_len") or "auto",
                               keep=rcfg.get("story_keep"), drop=rcfg.get("story_drop"), hook_len=hl)
        except Exception as e:
            job.log(f"Story cut skipped ({str(e)[:200]}) — using the whole range")
            splan = None
        if splan is not None and not splan["segments"]:
            job.log("Story cut found nothing worth keeping in this range — using the whole range")
            splan = None

    peaks_out: dict = {}
    if splan is not None:
        job.log(story.describe(splan))
        pieces, placed, hook = _story_parts(project, clip, rcfg, splan, cdir, settings, job, max_h)
        info = tools.media_info(Path(pieces[0]["path"]))
        if not info["has_video"]:
            raise RuntimeError("The downloaded section has no video.")
        job.log(f"Source: {info['width']}x{info['height']} @ {info['fps']:.0f} fps")
        fps = 60 if int(edit.get("fps") or 60) >= 50 and info["fps"] >= 49 else 30
        job.stage("compose", "Putting the story together…")
        timeline = cdir / "timeline.mp4"
        reel.build_timeline_multi(pieces, placed, info["has_audio"], fps, timeline, enc_pick, cancel=job.cancel)
        src = comp_src = timeline
        tinfo = tools.media_info(timeline)
        total_len = placed[-1][2] + placed[-1][1] - placed[-1][0]
        dur = round(min(total_len, tinfo["duration"] or total_len), 3)
        main = splan.get("main_peak")
        hl_out = (hook[1] - hook[0]) if hook else 0.0
        words, words_src = _story_words(project, clip, edit, timeline, placed, settings, job, hook_out=hl_out)
        occ = reel.map_time_all(main, placed) if main is not None else []
        peaks_out["hook_peak"] = occ[0] if hook and occ and occ[0] < hl_out else None
        peaks_out["main"] = next((o for o in occ if o >= hl_out - 0.01), None) if occ else None
        hl_list = []
        for t, _ in (splan.get("peaks") or [])[1:]:
            o = [x for x in reel.map_time_all(t, placed) if x >= hl_out - 0.01]
            if o and all(abs(o[0] - y) > 3 for y in hl_list + [peaks_out["main"] or -99]):
                hl_list.append(o[0])
        peaks_out["highlights"] = hl_list
        segs = [(a, b) for a, b, _ in splan["segments"]]
        first_story = 1 if hook else 0
        peaks_out["skips"] = [[placed[first_story + i + 1][2], round(segs[i + 1][0] - segs[i][1], 1)]
                              for i in range(len(segs) - 1) if segs[i + 1][0] - segs[i][1] >= 6]
        peaks_out["rewind"] = bool(hook and main is not None and main - segs[0][0] >= 12)
        peaks_out["rewind_s"] = (main - segs[0][0]) if main is not None else 0
        punch_src = []
        if rcfg.get("punch", "auto") != "off":
            manual = rcfg.get("punch_ranges")
            if isinstance(manual, list) and manual:      # story reels: seconds into the reel
                punches = [(float(a), float(b)) for a, b in manual if float(b) > float(a)]
            else:
                for t in [main] + [p for p, _ in (splan.get("peaks") or [])[1:3]]:
                    if t is not None:
                        punch_src.append((t - 0.3, t + 2.4))
                punches = reel.map_ranges(punch_src, placed)
        else:
            punches = []
        rplan = {"hook": [0.0, round(hl_out, 2)] if hook else None, "cuts": [],
                 "cut_seconds": round((end - start) - (dur - hl_out), 1), "peak": main}
        peak_thumb = peaks_out["main"] if peaks_out["main"] is not None else dur / 2
        job.log(f"Reel: {'hook ' + f'{hl_out:.1f}s · ' if hook else ''}{len(segs)} story parts → {dur:.1f}s")
        story_out = {"range": splan["range"], "segments": splan["segments"], "duration": splan["duration"],
                     "skips": splan["skips"], "target": splan["target"]}
    else:
        # 1) HD section, kept near-lossless
        src = cdir / "source.mp4"
        if not (src.exists() and clip.get("source_range") == [start, end] and clip.get("source_max_h", 0) >= max_h
                and clip.get("source_v") == 2):
            job.stage("fetch", "Downloading the HD section (best quality the stream has)…")
            ingest.fetch_section(project, start, end, src, settings, max_height=max_h, cancel=job.cancel,
                                 on_frac=job.progress, log=job.log)
            store.update_clip(pid, cid, lambda c: c.update(source_range=[start, end], source_max_h=max_h, source_v=2))
        info = tools.media_info(src)
        if not info["has_video"]:
            raise RuntimeError("The downloaded section has no video.")
        dur = round(min(end - start, info["duration"] or (end - start)), 3)
        job.log(f"Source: {info['width']}x{info['height']} @ {info['fps']:.0f} fps")
        # 2) captions
        words, words_src = _words(project, clip, edit, src, settings, job)
        fps = 60 if int(edit.get("fps") or 60) >= 50 and info["fps"] >= 49 else 30
        # 3) reel edit: cold-open hook, dead air cut out, punch-in on the reaction (all automatic, all optional)
        comp_src = src
        rms = reel.loudness(src, dur)
        peak = reel.find_peak(project, clip, moment, dur, rms)
        rplan = reel.plan(edit, words, dur, peak, rms)
        placed = rplan["placed"]
        if rplan["hook"] or rplan["cuts"]:
            job.stage("compose", "Editing the reel: hook first, dead air out…")
            timeline = cdir / "timeline.mp4"
            reel.build_timeline(src, placed, info["has_audio"], fps, timeline, enc_pick, cancel=job.cancel)
            comp_src = timeline
            words = reel.map_words(words, placed)
            tinfo = tools.media_info(timeline)
            dur = round(min(rplan["duration"], tinfo["duration"] or rplan["duration"]), 3)
            bits = []
            if rplan["hook"]:
                bits.append(f"hook {rplan['hook'][0]:.1f}–{rplan['hook'][1]:.1f}s plays first")
            if rplan["cuts"]:
                bits.append(f"{len(rplan['cuts'])} pauses cut ({rplan['cut_seconds']:.1f}s of dead air)")
            job.log("Reel edit: " + ", ".join(bits) + f" → {dur:.1f}s")
        punches = rplan["punches"]
        hl_out = (rplan["hook"][1] - rplan["hook"][0]) if rplan["hook"] else 0.0
        occ = reel.map_time_all(peak, placed) if placed else [peak]
        peaks_out = {"hook_peak": occ[0] if rplan["hook"] and occ and occ[0] < hl_out else None,
                     "main": next((o for o in occ if o >= hl_out - 0.01), None), "highlights": [], "skips": [],
                     "rewind": False}
        peak_thumb = reel.map_time(peak, placed)
        story_out = None
    if punches:
        job.log(f"Punch-in on the reaction at {', '.join(f'{a:.1f}–{b:.1f}s' for a, b in punches)}")

    # 3c) captions only for HIS words (the game shows its own subtitles) — also what the auto-editor listens to
    if words and (edit.get("captions") or {}).get("his_only", True) and not edit.get("words_override"):
        if splan is not None:
            kept = story.his_only(project, words, placed, 0.0, (splan["range"][0], splan["range"][1]))
        else:
            kept = story.his_only(project, words, placed or [(0.0, dur, 0.0)], start, (start, end))
        if len(kept) < len(words):
            job.log(f"Captions: left out {len(words) - len(kept)} words of game dialogue (the game has its own subtitles)")
        words = kept

    # 3d) sound design + visual hits on the beats that matter (render/autosound.py, render/sfx.py)
    rp = {"duration": dur, "hook": [0.0, hl_out] if hl_out else None, "hook_peak": peaks_out.get("hook_peak"),
          "main": peaks_out.get("main"), "highlights": peaks_out.get("highlights") or [],
          "skips": peaks_out.get("skips") or [], "rewind": peaks_out.get("rewind"), "rewind_s": peaks_out.get("rewind_s")}
    # the emoji / music follow the story's vibe: an "other" moment inside a romance / funny event gets that vibe
    vibe_cat = category
    if category in ("other", "reaction"):
        cats = [m.get("category") for m in moments if start <= float(m.get("peak", -1)) <= end]
        for c in ("romance", "funny", "emotional", "fail", "chaos"):
            if c in cats:
                vibe_cat = c
                break
    t_main = splan.get("main_peak") if splan is not None else (start + peak if peak is not None else None)
    rkind = story.react_kind(project, t_main)
    events: list = []
    if isinstance(rcfg.get("sfx_list"), list):                # your own placement
        cues = [c for c in (_cue(x, dur) for x in rcfg["sfx_list"]) if c]
    elif rcfg.get("sfx", "auto") != "off":
        cues = [c for c in (_cue(x, dur) for x in sfxmod.auto_cues(rp, category)) if c]
        if rcfg.get("memes", True):
            mc, events = autosound.memes(words, rp, vibe_cat if category == "other" else category, rkind, cid, cues)
            main_t = rp.get("main")
            if main_t is not None and any(not m["voice"] and abs(m["t"] - main_t) < 1.3 for m in mc):
                cues = [c for c in cues if not (c["sound"] in sfxmod.HIT.values() and abs(c["t"] - main_t) < 0.7)]
            cues = sorted(cues + [c for c in (_cue(m, dur) for m in mc) if c], key=lambda c: c["t"])
    else:
        cues = []
    mood = autosound.mood_of(category, vibe_cat, rkind, events)
    mchoice = str(rcfg.get("music") or "auto")
    mus = None
    if mchoice != "off":
        try:
            mus = autosound.music(rp, mood, cid, _f(rcfg.get("music_volume"), 0.12, 0.0, 1.0), choice=mchoice)
        except Exception as e:
            job.log(f"Music skipped: {str(e)[:160]}")
    suggest = autosound.suggestion(mood)
    fxp = sfxmod.auto_fx(rp, category)
    if vibe_cat != category:
        for e in fxp["emoji"]:
            e["char"] = sfxmod.EMOJI.get(vibe_cat, e["char"])
    fxp["flash"] = [[t, 1.0] for t in fxp["flash"]] + [[t, 0.45] for t, _ in (rp.get("skips") or [])]
    if not rcfg.get("flash", True):
        fxp["flash"] = []
    if not rcfg.get("shake", True):
        fxp["shake"] = []
    if not rcfg.get("emoji", True):
        fxp["emoji"] = []
    if not rcfg.get("labels", True):
        fxp["labels"] = []
    # zoom cuts: the gameplay steps a little closer on every other part (the hook too) — keeps it moving
    zoomcuts = []
    if rcfg.get("zoomcuts", True) and placed and len(placed) > 1:
        closer = False
        for i, (a, b, o) in enumerate(placed):
            if b - a < 1.2:
                if closer:
                    zoomcuts.append((o, o + b - a))
                continue
            closer = (i == 0 and bool(hl_out)) or (not closer if i > 0 else False)
            if closer:
                zoomcuts.append((o, o + b - a))
    # learned from viral reels (reference/edit_patterns.md):
    # 1) action takeover — kept parts that are pure game action (no talk) go full screen
    takeover = []
    if splan is not None and rcfg.get("takeover", True):
        acts = [(b["a"], b["b"]) for b in splan["beats"] if b.get("keep") and b["kind"] == "action" and b["b"] - b["a"] >= 1.0]
        for a, b in reel.map_ranges(acts, placed):
            if a >= hl_out - 0.01:
                if takeover and a - takeover[-1][1] < 0.4:
                    takeover[-1] = (takeover[-1][0], b)
                else:
                    takeover.append((a, b))
    # 2) black & white on the "uh-oh" beats (a fail, an awkward silence); the whole tense part for a suspense story
    grade = []
    if rcfg.get("mood_grade", True):
        for e in events:
            if e["event"] in ("fail", "awkward") and e["t"] < dur - 0.3:
                grade.append((max(0.0, e["t"] - 0.1), min(dur, e["t"] + 1.0)))
        if mood == "suspense" and rp.get("main") is not None:
            grade.append((rp["main"], dur))
    # 3) the beat drops out on the punchline so his reaction lands in silence, then comes back
    if mus and rp.get("main") is not None and mood not in ("sad", "romantic") and rcfg.get("music_drop", True):
        mus["mute"] = [(rp["main"] + 0.05, min(dur, rp["main"] + 2.2))]
    # 4) reaction-meme cutaways: one of your pictures for a beat on a shock / fail / awkward moment
    cut_plan = []
    if rcfg.get("cutaways", True):
        rng_c = __import__("random").Random("cut:" + cid)
        for e in sorted(events, key=lambda e: (not e.get("main"), e["t"])):
            if e["event"] not in ("shock", "fail", "awkward", "sus", "funny") or len(cut_plan) >= 2:
                continue
            pics = library.images_for(e["event"])
            at = (rp["main"] + 0.35) if e.get("main") and rp.get("main") is not None else e["t"] + 0.15
            if pics and hl_out + 0.8 <= at < dur - 1.0 and all(abs(at - c["t"]) > 6 for c in cut_plan):
                pick = rng_c.choice(pics)
                cut_plan.append({"t": round(at, 2), "d": 0.7, "path": str(pick["path"]), "name": pick["name"]})
    if takeover or grade or cut_plan or (mus and mus.get("mute")):
        job.log("Edits: " + " · ".join(x for x in [
            f"gameplay full screen {', '.join(f'{a:.1f}–{b:.1f}s' for a, b in takeover)}" if takeover else "",
            f"black & white {', '.join(f'{a:.1f}–{b:.1f}s' for a, b in grade)}" if grade else "",
            f"music drops out {mus['mute'][0][0]:.1f}s" if mus and mus.get("mute") else "",
            f"meme cutaways {', '.join(c['name'] + ' ' + str(c['t']) + 's' for c in cut_plan)}" if cut_plan else ""] if x))
    job.log(f"Sound design: {mood} mood" + (f" · music: {mus['name']}" if mus else " · no music")
            + (f" · {len(events)} moments heard" if events else ""))
    if cues:
        job.log("Sounds: " + ", ".join(f"{c['label']} {c['t']:.1f}s" + (f" ({c['why']})" if c.get("why") else "")
                                         for c in cues))
    if fxp["emoji"] or fxp["flash"]:
        job.log("Hits: " + (f"flash {', '.join(f'{t:.1f}s' for t, _ in fxp['flash'])}" if fxp["flash"] else "")
                + (f" · emoji {' '.join(e['char'] for e in fxp['emoji'])}" if fxp["emoji"] else "")
                + (f" · zoom cuts on {len(zoomcuts)} parts" if zoomcuts else ""))

    vo_path = _voiceover(edit, cdir, settings, job)
    if vo_path:
        vo_len = tools.media_info(vo_path)["duration"]
        if vo_len + float(edit["voiceover"].get("start") or 0) > dur:
            job.log(f"Note: the voice-over ({vo_len:.1f}s) is longer than the clip and will be cut off.")

    # 4) layout + colour + text + fades
    job.stage("compose", "Rendering the video…")
    theme = themes.resolve_theme(edit.get("theme", "neon"), edit.get("colors"))
    if edit.get("font"):
        theme["font"] = edit["font"]
    W, H = out_size(edit)
    if edit["layout"] in ("split", "card") and not edit.get("facecam"):
        job.log(f"The {edit['layout']} layout needs a facecam box — using the blurred layout instead.")
        edit["layout"] = "blur"
    end_card = bool(rcfg.get("end_card", True))
    total = dur + (END_CARD if end_card else 0.0)
    logo_ok = end_card and LOGO_FILE.exists() and who["own"]
    ass_path = cdir / "captions.ass"
    outro = edit.get("outro") or {}
    emph = []
    for t in (peaks_out.get("main"), peaks_out.get("hook_peak")):
        if t is not None:
            emph.append([t - 0.6, t + 2.0])
    has_text = captions.build_ass(
        ass_path, (W, H), dur, words, edit["captions"], theme, edit.get("hook"),
        edit.get("credit", ""), edit["layout"], seam_y(edit, H),
        video_bottom_px(edit, W, H, info["width"], info["height"]),
        edit.get("credit_position", "top"), outro,
        title=(rcfg.get("title") or clip.get("title") or (edit.get("hook") or {}).get("text")
               or (moment or {}).get("auto_title") or ""),
        hop=bool(rcfg.get("watermark_hop", True)),
        end_card=({"start": dur, "end": total, "handle": who["handle"], "logo": logo_ok,
                   "text": outro.get("text", "") if outro.get("enabled", True) else ""} if end_card else None),
        labels=fxp["labels"], emphasis=emph)
    inputs = ["-i", store.rel(comp_src)]
    idx = 1
    bg_index = vo_index = null_index = None
    logo_index = sfx_index = None
    if logo_ok:
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(LOGO_FILE)]
        logo_index, idx = idx, idx + 1
    if end_card and rcfg.get("end_sfx", True):
        inputs += ["-f", "lavfi", "-i", BOOM]
        sfx_index, idx = idx, idx + 1
    if edit["layout"] == "gradient":
        bg = themes.make_gradient(theme, W, H, cdir / "background.png")
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", store.rel(bg)]
        bg_index, idx = idx, idx + 1
    if vo_path:
        inputs += ["-i", store.rel(vo_path)]
        vo_index, idx = idx, idx + 1
    if not info["has_audio"]:
        inputs += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        null_index, idx = idx, idx + 1
    vol = _f(rcfg.get("sfx_volume"), 1.0, 0.0, 3.0)
    sfx_inputs = []
    for c in cues:
        try:
            p = Path(c["path"]) if c.get("path") and Path(c["path"]).is_file() else sfxmod.path(c["sound"], seed=cid)
        except Exception as e:
            job.log(f"Skipped the sound {c.get('label')}: {str(e)[:120]}")
            continue
        inputs += ["-i", str(p)]
        sfx_inputs.append((idx, float(c["t"]), float(c["gain"]) * vol, bool(c.get("voice"))))
        idx += 1
    music = None
    if mus:
        inputs += ["-stream_loop", "-1", "-ss", f"{mus['offset']:.2f}", "-i", mus["path"]]
        music = {"index": idx, "gain": mus["gain"], "start": mus["start"], "mute": mus.get("mute")}
        idx += 1
    cutaways = []
    for c in cut_plan:
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{c['d'] + 0.2:.2f}", "-i", c["path"]]
        cutaways.append({"index": idx, "t": c["t"], "d": c["d"]})
        idx += 1
    emo = []
    for e in fxp["emoji"]:
        size = int(W * (0.17 if e.get("big") else 0.11))
        made = fxmod.emoji_pop(e["char"], size, fps)
        if made:
            pattern, box = made
            inputs += ["-framerate", str(fps), "-i", pattern]
            emo.append({"index": idx, "t": e["t"], "box": box, "big": e.get("big")})
            idx += 1
    endv = {"logo_index": logo_index} if end_card else None
    vparts = video_graph(edit, W, H, info["width"], info["height"], fps, theme, bg_index,
                         store.rel(ass_path) if has_text else None, dur, punches=punches, end=endv,
                         hits={"flash": fxp["flash"], "shake": fxp["shake"], "emoji": emo, "zoomcuts": zoomcuts,
                               "takeover": takeover, "grade": grade, "cutaways": cutaways})
    aparts = audio_graph(edit, info["has_audio"], null_index, vo_index, dur,
                         end={"sfx_index": sfx_index} if end_card else None, sfx=sfx_inputs, music=music)
    final = cdir / "final.mp4"
    tmp = cdir / "final.tmp.mp4"
    quality = edit.get("quality", "high")
    abitrate = "320k" if quality == "max" else "256k" if quality == "high" else "192k"

    def encode(enc: str):
        cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", *inputs,
               "-filter_complex_threads", str(max(2, os.cpu_count() or 4)),
               "-filter_complex", ";".join(vparts + aparts), "-map", "[vout]", "-map", "[aout]",
               *tools.encoder_args(enc, quality), "-c:a", "aac", "-b:a", abitrate, "-ar", "48000",
               "-t", f"{total:.3f}", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", store.rel(tmp)]

        def on_line(line: str):
            if line.startswith("out_time_us="):
                try:
                    job.progress(min(1.0, int(line.split("=", 1)[1]) / 1e6 / total))
                except ValueError:
                    pass
        tools.run(cmd, cwd=DATA_DIR, cancel=job.cancel, on_line=on_line, timeout=7200)

    enc = enc_pick
    t0 = time.time()
    try:
        encode(enc)
    except CommandFailed as e:
        if enc == "libx264":
            raise
        job.log(f"Hardware encoder {enc} failed ({str(e)[-200:]}); retrying with libx264")
        enc = "libx264"
        encode(enc)
    tmp.replace(final)
    job.log(f"Encoded {W}x{H} @ {fps} fps, quality '{quality}', with {enc} in {time.time() - t0:.1f}s")

    # 5) thumbnail + post text
    job.stage("thumbnail", "Making the thumbnail…")
    thumb = cdir / "thumb.jpg"
    try:
        _thumbnail(final, min(max(0.5, float(peak_thumb)), max(0.5, dur - 0.5)),
                   (edit.get("hook") or {}).get("text") or clip.get("title") or "", theme, thumb)
    except Exception as e:
        job.log(f"Thumbnail failed: {str(e)[:200]}")
    meta = _meta(project, clip, moment)
    if mus and mus.get("credit"):
        for k in ("youtube_description", "instagram_caption"):
            meta[k] += "\n\n" + mus["credit"]
    music_note = ""
    if mus:
        music_note += f"MUSIC IN THIS VIDEO: {mus['name']} ({mood} mood)\n"
        if not str(mus["name"]).endswith("(built-in)") and not mus.get("credit"):
            music_note += ("If Instagram mutes it (copyrighted), re-render with Music: Off and add the same song "
                           "from Instagram's audio picker instead.\n")
    if suggest:
        music_note += (f"TRENDING AUDIO IDEA FOR INSTAGRAM: {suggest['name']} — add it in Instagram's audio picker at a low "
                       "volume under the original sound (that's what puts your reel on the song's page).\n")
    (cdir / "post.txt").write_text(
        f"TITLE (YouTube Shorts):\n{meta['youtube_title']}\n\nDESCRIPTION (YouTube):\n{meta['youtube_description']}\n\n"
        f"CAPTION (Instagram Reels):\n{meta['instagram_caption']}\n\nCAPTION (TikTok):\n{meta['tiktok_caption']}\n"
        + (f"\n{music_note}" if music_note else ""),
        encoding="utf-8")
    ver = int(time.time())

    def done(c):
        c.pop("needs_rerender", None)
        c["outputs"] = {
            "video": store.media_url(final) + f"?v={ver}",
            "source": store.media_url(src) + f"?v={ver}",
            "thumb": (store.media_url(thumb) + f"?v={ver}") if thumb.exists() else None,
            "post": store.media_url(cdir / "post.txt") + f"?v={ver}",
            "duration": round(total, 3), "size": f"{W}x{H}", "fps": fps, "quality": quality, "encoder": enc,
            "reel": {"hook": rplan["hook"], "cuts": len(rplan["cuts"]), "cut_seconds": rplan["cut_seconds"],
                     "punches": punches, "peak": rplan["peak"], "end_card": end_card, "story": story_out,
                     "sfx": [{k: v for k, v in c.items() if k != "path"} for c in cues],
                     "music": ({k: v for k, v in mus.items() if k != "path"} if mus else None), "mood": mood,
                     "suggest": suggest, "events": events,
                     "edits": {"takeover": takeover, "grade": grade, "cutaways": [{k: c[k] for k in ("t", "name")} for c in cut_plan],
                               "music_drop": (mus or {}).get("mute")},
                     "fx": {"flash": fxp["flash"], "emoji": [e["char"] for e in fxp["emoji"]],
                                         "labels": fxp["labels"]}},
            "captions": words_src, "bytes": final.stat().st_size,
            "source_size": f"{info['width']}x{info['height']}",
        }
        c["meta"] = meta
        c["rendered"] = time.time()
    store.update_clip(pid, cid, done)
