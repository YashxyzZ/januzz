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
from . import captions, themes, tts, whisper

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
                 "scale": 1.0, "y": 0, "offset": 0.0, "position": "auto", "source": "auto"},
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
}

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


def video_graph(edit: dict, W: int, H: int, sw: int, sh: int, fps: int, theme: dict, bg_index: int | None,
                ass_rel: str | None, dur: float) -> list[str]:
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
    if layout == "split" and not edit.get("facecam"):
        layout = "blur"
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
        parts.append(f"[0:v]fps={fps},setsar=1,split=2[cams][games]")
        parts.append(f"[cams]crop={bw}:{bh}:{bx}:{by},{cam_denoise(upscale, clarity)}scale={W}:{cam_h}:"
                     f"force_original_aspect_ratio=increase:flags={SCALE},crop={W}:{cam_h}"
                     f"{cam_filters(upscale, clarity)}[cam]")
        parts.append(f"[games]crop={gw}:{gh}:{gx}:{gy},scale={W}:{H - cam_h}:flags={SCALE}{game_sharp(W / gw)}[game]")
        order = "[game][cam]" if edit.get("facecam_position") == "bottom" else "[cam][game]"
        line_y = (H - cam_h if edit.get("facecam_position") == "bottom" else cam_h) - 3
        parts.append(f"{order}vstack=inputs=2,drawbox=x=0:y={line_y}:w={W}:h=6:color=0x{primary}@1:t=fill[base0]")
    elif layout == "crop":
        gw, gh, gx, gy = _crop_for_aspect(sw, sh, W / H, zoom, focus)
        parts.append(f"[0:v]fps={fps},setsar=1,crop={gw}:{gh}:{gx}:{gy},scale={W}:{H}:flags={SCALE}{game_sharp(W / gw)}[base0]")
    else:  # fit
        fw, fh = _fit(sw, sh, W, H)
        fw, fh = min(_even(fw), W), min(_even(fh), H)
        parts.append(f"[0:v]fps={fps},setsar=1,scale={fw}:{fh}:flags={SCALE}{game_sharp(fw / sw)},pad={W}:{H}:"
                     f"{_even_floor((W - fw) / 2)}:{_even_floor((H - fh) / 2)}:color=black[base0]")

    # colour & finishing on the whole picture
    label = "base0"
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
        fades.append(f"fade=t=out:st={max(0.0, dur - fout):.2f}:d={fout:.2f}")
    parts.append(f"[{label}]{','.join(fades + ['format=yuv420p'])}[vout]")
    return parts


def audio_graph(edit: dict, has_audio: bool, null_index: int | None, vo_index: int | None, dur: float) -> list[str]:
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
    chain = []
    if edit.get("loudnorm", True):
        chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    fade = edit.get("fade") or {}
    fin, fout = _f(fade.get("in"), 0, 0, 3), _f(fade.get("out"), 0, 0, 3)
    if fin > 0.01:
        chain.append(f"afade=t=in:st=0:d={fin:.2f}")
    if fout > 0.01:
        chain.append(f"afade=t=out:st={max(0.0, dur - fout):.2f}:d={fout:.2f}")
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
    key = [start, end, want, mode]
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
            res = whisper.transcribe(src, settings.get("whisper_model", "small"), settings.get("whisper_device", "cpu"),
                                     mode, cancel=job.cancel, on_frac=job.progress, duration=end - start)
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
    channel = src.get("channel") or CHANNEL["name"]
    lines = [f"🎥 Full stream: {src['url']}" if src.get("url") else "",
             f"🔔 Subscribe: {CHANNEL['url']}"]
    credit_line = "\n".join(x for x in lines if x)
    title = clip.get("title") or j.get("title") or f"{channel} stream moment"
    tags = list(j.get("hashtags") or [])
    for t in (CHANNEL["handle"].replace("@", "#"), "#gaming", "#shorts"):
        if t.lower() not in (x.lower() for x in tags):
            tags.append(t)
    desc = j.get("description") or f"Best moment from {channel}'s stream."
    tag_line = " ".join(tags[:8])
    return {
        "title": title,
        "hashtags": tags[:8],
        "youtube_title": (title + (" #Shorts" if "#shorts" not in title.lower() else ""))[:100],
        "youtube_description": f"{desc}\n\n{credit_line}\n\n{tag_line}",
        "instagram_caption": f"{title}\n\n{desc}\nFollow {CHANNEL['handle']} on YouTube for the full streams!\n\n{tag_line}",
        "tiktok_caption": f"{title} {tag_line}"[:2200],
    }


def render_clip(project: dict, cid: str, settings: dict, job) -> None:
    pid = project["id"]
    clip = store.load_clip(pid, cid)
    if clip is None:
        raise RuntimeError("Clip not found")
    edit = merge_edit(clip.get("edit"))
    cdir = store.clip_dir(pid, cid)
    cdir.mkdir(parents=True, exist_ok=True)
    start, end = float(clip["start"]), float(clip["end"])
    if end - start < 1:
        raise RuntimeError("The clip is shorter than 1 second.")

    # 1) HD section, kept near-lossless. Split layouts enlarge the small webcam, so they take the best
    #    resolution the stream has; other layouts only shrink the picture, so 1080p is enough (and faster).
    src = cdir / "source.mp4"
    split = edit.get("layout") == "split" and edit.get("facecam")
    max_h = 2160 if int(edit.get("resolution") or 1080) > 1080 else (1440 if split else 1080)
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

    # 2) captions, 3) voice-over
    words, words_src = _words(project, clip, edit, src, settings, job)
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
    fps = 60 if int(edit.get("fps") or 60) >= 50 and info["fps"] >= 49 else 30
    if edit["layout"] == "split" and not edit.get("facecam"):
        job.log("Split layout needs a facecam box — using the blurred layout instead.")
        edit["layout"] = "blur"
    ass_path = cdir / "captions.ass"
    has_text = captions.build_ass(ass_path, (W, H), dur, words, edit["captions"], theme, edit.get("hook"),
                                  edit.get("credit", ""), edit["layout"], seam_y(edit, H),
                                  video_bottom_px(edit, W, H, info["width"], info["height"]),
                                  edit.get("credit_position", "top"), edit.get("outro"))
    inputs = ["-i", store.rel(src)]
    idx = 1
    bg_index = vo_index = null_index = None
    if edit["layout"] == "gradient":
        bg = themes.make_gradient(theme, W, H, cdir / "background.png")
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", store.rel(bg)]
        bg_index, idx = idx, idx + 1
    if vo_path:
        inputs += ["-i", store.rel(vo_path)]
        vo_index, idx = idx, idx + 1
    if not info["has_audio"]:
        inputs += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        null_index, idx = idx, idx + 1
    vparts = video_graph(edit, W, H, info["width"], info["height"], fps, theme, bg_index,
                         store.rel(ass_path) if has_text else None, dur)
    aparts = audio_graph(edit, info["has_audio"], null_index, vo_index, dur)
    final = cdir / "final.mp4"
    tmp = cdir / "final.tmp.mp4"
    quality = edit.get("quality", "high")
    abitrate = "320k" if quality == "max" else "256k" if quality == "high" else "192k"

    def encode(enc: str):
        cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", *inputs,
               "-filter_complex_threads", str(max(2, os.cpu_count() or 4)),
               "-filter_complex", ";".join(vparts + aparts), "-map", "[vout]", "-map", "[aout]",
               *tools.encoder_args(enc, quality), "-c:a", "aac", "-b:a", abitrate, "-ar", "48000",
               "-t", f"{dur:.3f}", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", store.rel(tmp)]

        def on_line(line: str):
            if line.startswith("out_time_us="):
                try:
                    job.progress(min(1.0, int(line.split("=", 1)[1]) / 1e6 / dur))
                except ValueError:
                    pass
        tools.run(cmd, cwd=DATA_DIR, cancel=job.cancel, on_line=on_line, timeout=7200)

    enc = tools.pick_encoder(settings.get("encoder", "auto"))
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
    moments = store.load_moments(pid)
    moment = next((m for m in moments if m.get("id") == clip.get("moment_id")), None)
    peak_off = (moment["peak"] - start) if moment else dur / 2
    thumb = cdir / "thumb.jpg"
    try:
        _thumbnail(final, min(max(0.5, peak_off), max(0.5, dur - 0.5)),
                   (edit.get("hook") or {}).get("text") or clip.get("title") or "", theme, thumb)
    except Exception as e:
        job.log(f"Thumbnail failed: {str(e)[:200]}")
    meta = _meta(project, clip, moment)
    (cdir / "post.txt").write_text(
        f"TITLE (YouTube Shorts):\n{meta['youtube_title']}\n\nDESCRIPTION (YouTube):\n{meta['youtube_description']}\n\n"
        f"CAPTION (Instagram Reels):\n{meta['instagram_caption']}\n\nCAPTION (TikTok):\n{meta['tiktok_caption']}\n",
        encoding="utf-8")
    ver = int(time.time())

    def done(c):
        c.pop("needs_rerender", None)
        c["outputs"] = {
            "video": store.media_url(final) + f"?v={ver}",
            "source": store.media_url(src) + f"?v={ver}",
            "thumb": (store.media_url(thumb) + f"?v={ver}") if thumb.exists() else None,
            "post": store.media_url(cdir / "post.txt") + f"?v={ver}",
            "duration": dur, "size": f"{W}x{H}", "fps": fps, "quality": quality, "encoder": enc,
            "captions": words_src, "bytes": final.stat().st_size,
            "source_size": f"{info['width']}x{info['height']}",
        }
        c["meta"] = meta
        c["rendered"] = time.time()
    store.update_clip(pid, cid, done)
