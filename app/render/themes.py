"""Themes (colours, gradient, font), layouts, caption styles and output formats."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from ..config import FONTS_DIR

THEMES = {
    "januzz": {"name": "Januzz Night", "primary": "#FFD166", "accent": "#9B8CFF", "text": "#FFFFFF",
               "outline": "#0B0820", "bg_top": "#0B0820", "bg_bottom": "#5B3FD6", "font": "Impact"},
    "neon":{"name": "Neon Vice", "primary": "#FF2BD6", "accent": "#21F3FF", "text": "#FFFFFF",
             "outline": "#14001F", "bg_top": "#1B0038", "bg_bottom": "#FF2BD6", "font": "Impact"},
    "sunset": {"name": "Sunset Drive", "primary": "#FFB703", "accent": "#FB5607", "text": "#FFFFFF",
               "outline": "#1D0B00", "bg_top": "#3A0CA3", "bg_bottom": "#FF5F6D", "font": "Arial Black"},
    "toxic": {"name": "Toxic", "primary": "#B6FF00", "accent": "#00FF85", "text": "#FFFFFF",
              "outline": "#001A0A", "bg_top": "#000000", "bg_bottom": "#0B5D2A", "font": "Impact"},
    "ice": {"name": "Ice", "primary": "#7DF9FF", "accent": "#3A86FF", "text": "#FFFFFF",
            "outline": "#001233", "bg_top": "#001233", "bg_bottom": "#3A86FF", "font": "Segoe UI Black"},
    "gold": {"name": "Gold Rush", "primary": "#FFD60A", "accent": "#FF8C00", "text": "#FFFFFF",
             "outline": "#000000", "bg_top": "#0D0D0D", "bg_bottom": "#5C4300", "font": "Arial Black"},
    "fire": {"name": "Fire", "primary": "#FF3D00", "accent": "#FFC400", "text": "#FFFFFF",
             "outline": "#1A0000", "bg_top": "#1A0000", "bg_bottom": "#B71C1C", "font": "Impact"},
    "clean": {"name": "Clean", "primary": "#FFE14D", "accent": "#FFFFFF", "text": "#FFFFFF",
              "outline": "#000000", "bg_top": "#111111", "bg_bottom": "#3A3A3A", "font": "Arial Black"},
}

LAYOUTS = {
    "blur": "Gameplay in the middle, blurred background",
    "gradient": "Gameplay in the middle, theme gradient background",
    "card": "Facecam card with a gold border on top, title strip, gameplay below (reaction-reel style)",
    "split": "Facecam on top, gameplay below",
    "crop": "Full-screen crop (slide to follow the action)",
    "fit": "Whole frame with bars (best for 16:9)",
}

CAPTION_STYLES = {
    "highlight": "Highlight — 1–3 words, the spoken word turns yellow, no bounce (easiest to read)",
    "pop": "Bold pop — the spoken word lights up and grows",
    "karaoke": "Karaoke — words fill with colour as they're spoken",
    "clean": "Clean — white text with a soft shadow",
    "boxed": "Boxed — text on a dark box",
}

FORMATS = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}

# Family name used in captions -> font file copied from Windows into the fonts folder.
FONT_FILES = {
    "Impact": "impact.ttf",
    "Arial Black": "ariblk.ttf",
    "Segoe UI Black": "seguibl.ttf",
    "Bahnschrift": "bahnschrift.ttf",
    "Arial": "arialbd.ttf",
}
EXTRA_FONT_FILES = ["arial.ttf", "Nirmala.ttc", "NirmalaB.ttf", "seguisb.ttf"]


def install_fonts() -> None:
    """Copy fonts the captions use from Windows into the Januzz fonts folder (libass loads them from there).
    You can drop your own .ttf/.otf files into that folder too."""
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    win = Path("C:/Windows/Fonts")
    for name in list(FONT_FILES.values()) + EXTRA_FONT_FILES:
        src, dst = win / name, FONTS_DIR / name
        if src.exists() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass


def font_file(family: str) -> Path | None:
    for fam in (family, "Arial Black", "Arial"):
        f = FONTS_DIR / FONT_FILES.get(fam, "")
        if f.is_file():
            return f
    for f in FONTS_DIR.glob("*.tt*"):
        return f
    return None


def available_fonts() -> list[str]:
    fams = [fam for fam, file in FONT_FILES.items() if (FONTS_DIR / file).exists()]
    for f in sorted(FONTS_DIR.glob("*")):
        if f.suffix.lower() in (".ttf", ".otf") and f.name not in FONT_FILES.values() and f.name not in EXTRA_FONT_FILES:
            fams.append(f.stem)
    return fams or ["Arial"]


def resolve_theme(name: str, custom: dict | None = None) -> dict:
    t = dict(THEMES.get(name) or THEMES["neon"])
    for k, v in (custom or {}).items():
        if v and k in t:
            t[k] = v
    return t


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return 255, 255, 255


def luminance(h: str) -> float:
    r, g, b = hex_rgb(h)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def make_gradient(theme: dict, w: int, h: int, path: Path) -> Path:
    from PIL import Image
    top = np.array(hex_rgb(theme["bg_top"]), np.float32)
    bot = np.array(hex_rgb(theme["bg_bottom"]), np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    t = np.clip(yy / max(1, h - 1) * 0.85 + xx / max(1, w - 1) * 0.15, 0, 1)[..., None]
    img = top * (1 - t) + bot * t
    # soft glow behind the gameplay and a gentle vignette
    cx, cy = w / 2, h / 2
    d = np.sqrt(((xx - cx) / w) ** 2 + ((yy - cy) / h) ** 2)[..., None]
    acc = np.array(hex_rgb(theme["accent"]), np.float32)
    img = img + np.exp(-(d / 0.25) ** 2) * (acc - img) * 0.25
    img = img * (1 - np.clip(d - 0.35, 0, 1) * 0.9)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(path)
    return path
