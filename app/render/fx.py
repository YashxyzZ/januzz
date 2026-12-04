"""Visual hits for reels: the emoji that pops on a big moment (bounces in, wobbles, floats away).

Emoji are drawn in colour with the Windows emoji font (Segoe UI Emoji) into a short transparent PNG
sequence, cached, and laid over the video by the renderer at the right second."""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path

from ..config import DATA_DIR

CACHE = DATA_DIR / "fx_cache"
FONTS = [r"C:\Windows\Fonts\seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc",
         "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"]
POP_SECONDS = 1.15


def emoji_font() -> str | None:
    for f in FONTS:
        if os.path.exists(f):
            return f
    return None


def _ease_back(x: float) -> float:
    """0→1 with a little overshoot (the "pop")."""
    c1, c3 = 1.9, 2.9
    x = min(1.0, max(0.0, x))
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def emoji_pop(char: str, size: int, fps: int) -> tuple[str, int] | None:
    """PNG frames of `char` popping in (size = emoji height in px). Returns (ffmpeg pattern, box size) or None
    when no colour emoji font is available."""
    font_path = emoji_font()
    if not font_path:
        return None
    key = hashlib.sha1(f"v2|{char}|{size}|{fps}".encode()).hexdigest()[:12]
    d = CACHE / f"pop_{key}"
    box = int(size * 1.6) // 2 * 2
    n = int(round(POP_SECONDS * fps))
    pattern = str(d / "f_%03d.png")
    if (d / f"f_{n - 1:03d}.png").exists():
        return pattern, box
    from PIL import Image, ImageDraw, ImageFont
    d.mkdir(parents=True, exist_ok=True)
    big = 160
    font = ImageFont.truetype(font_path, big)
    canvas = Image.new("RGBA", (big * 2, big * 2), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).text((big // 2, big // 2), char, font=font, embedded_color=True)
    bb = canvas.getbbox()
    if not bb:
        return None
    glyph = canvas.crop(bb)
    gw, gh = glyph.size
    for i in range(n):
        t = i / fps
        if t < 0.28:
            s = _ease_back(t / 0.28)
        else:
            s = 1.0 + 0.03 * math.sin((t - 0.28) * 9)
        fade_t = POP_SECONDS - 0.3
        alpha = 1.0 if t < fade_t else max(0.0, 1 - (t - fade_t) / 0.3)
        rise = 0 if t < fade_t else (t - fade_t) / 0.3 * size * 0.25
        ang = 14 * math.exp(-t * 4) * math.sin(t * 16)
        h = max(2, int(size * s))
        w = max(2, int(gw * h / gh))
        g = glyph.resize((w, h), Image.LANCZOS).rotate(ang, resample=Image.BICUBIC, expand=True)
        if alpha < 1:
            a = g.getchannel("A").point(lambda v: int(v * alpha))
            g.putalpha(a)
        frame = Image.new("RGBA", (box, box), (0, 0, 0, 0))
        frame.alpha_composite(g, ((box - g.width) // 2, max(0, int((box - g.height) // 2 - rise))))
        frame.save(d / f"f_{i:03d}.png")
    return pattern, box
