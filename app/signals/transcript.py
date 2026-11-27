"""Transcripts: parse YouTube captions (json3 / vtt), excited-speech signal, text for prompts and captions."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np


def _fmt(t: float) -> str:
    t = int(max(0, t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_json3(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    words: list[list] = []
    segments: list[list] = []
    for ev in data.get("events") or []:
        segs = ev.get("segs")
        if not segs:
            continue
        t0 = (ev.get("tStartMs") or 0) / 1000.0
        t_end = t0 + (ev.get("dDurationMs") or 0) / 1000.0
        items = []
        for sg in segs:
            txt = (sg.get("utf8") or "").replace("\n", " ").strip()
            if not txt:
                continue
            items.append([t0 + (sg.get("tOffsetMs") or 0) / 1000.0, txt])
        if not items:
            continue
        ev_words = []
        for i, (ts, txt) in enumerate(items):
            nxt = items[i + 1][0] if i + 1 < len(items) else min(t_end, ts + 1.2)
            parts = txt.split()
            if len(parts) > 1:  # manual subs: one segment holds a whole line — spread words evenly
                step = max(0.05, (max(nxt, ts + 0.2) - ts) / len(parts))
                for j, p in enumerate(parts):
                    ev_words.append([round(ts + j * step, 3), round(ts + (j + 1) * step, 3), p])
            else:
                ev_words.append([round(ts, 3), round(max(nxt, ts + 0.1), 3), txt])
        words.extend(ev_words)
        segments.append([round(ev_words[0][0], 3), round(max(ev_words[-1][1], t_end if t_end > ev_words[0][0] else ev_words[-1][1]), 3),
                         " ".join(w[2] for w in ev_words)])
    words.sort(key=lambda w: w[0])
    segments.sort(key=lambda s: s[0])
    return {"words": words, "segments": segments}


_VTT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[.,](\d{3})\s+-->\s+(\d+):(\d{2}):(\d{2})[.,](\d{3})")
_TAG = re.compile(r"<[^>]+>")


def parse_vtt(path: Path) -> dict:
    words, segments = [], []
    last_line = ""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    for block in re.split(r"\n\s*\n", text):
        m = _VTT_TIME.search(block)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        lines = [_TAG.sub("", ln).strip() for ln in block[m.end():].strip().splitlines()]
        lines = [ln for ln in lines if ln and ln != last_line]
        if not lines:
            continue
        last_line = lines[-1]
        line = " ".join(lines)
        parts = line.split()
        step = max(0.05, (end - start) / max(1, len(parts)))
        for j, p in enumerate(parts):
            words.append([round(start + j * step, 3), round(start + (j + 1) * step, 3), p])
        segments.append([round(start, 3), round(end, 3), line])
    return {"words": words, "segments": segments}


# Hebrew/Arabic, Indic scripts (Devanagari, Bengali, Gujarati, Tamil…), Thai/Tibetan/Myanmar, CJK, Hangul.
# Januzz only ever shows English letters (Hinglish = Hindi/Marathi typed in English letters).
_NON_LATIN = re.compile(r"[֐-ࣿऀ-෿฀-႟぀-鿿가-힯]")


def is_foreign(text) -> bool:
    """True if the text contains letters that aren't English (e.g. Bengali / Arabic from a misdetected
    YouTube auto-caption track)."""
    return bool(text) and isinstance(text, str) and bool(_NON_LATIN.search(text))


def english_only(tr: dict | None) -> dict | None:
    """The transcript if it's in English letters, else None. Streams analyzed before the caption fix can
    still have YouTube's Bengali/Arabic auto-captions saved; those must never reach clips or the editor."""
    if not tr or not tr.get("words"):
        return tr
    words = tr["words"]
    sample = words[:: max(1, len(words) // 400)]
    foreign = sum(1 for w in sample if is_foreign(w[2]))
    return None if foreign > 0.15 * len(sample) else tr


def load(path: Path | None) -> dict | None:
    if not path:
        return None
    p = Path(path)
    try:
        if p.suffix == ".json3":
            tr = parse_json3(p)
        elif p.suffix == ".vtt":
            tr = parse_vtt(p)
        else:
            return None
    except (ValueError, OSError):
        return None
    return english_only(tr) if tr["words"] else None


def speech_series(tr: dict | None, duration: float, words_rx: list[str]) -> np.ndarray | None:
    if not tr or not words_rx:
        return None
    rx = re.compile(r"(?<![a-z0-9])(?:" + "|".join(words_rx) + r")(?![a-z0-9])")
    n = max(1, int(math.ceil(duration)))
    arr = np.zeros(n, np.float32)
    for s, e, text in tr["segments"]:
        hits = len(rx.findall(text.lower()))
        if hits:
            i = min(n - 1, int(s))
            j = min(n, max(i + 1, int(math.ceil(e))))
            arr[i:j] += hits / (j - i)
    return arr


def words_between(tr: dict | None, start: float, end: float) -> list[list]:
    """Words inside [start, end] with times relative to start."""
    if not tr:
        return []
    out = []
    for s, e, w in tr["words"]:
        if e <= start or s >= end:
            continue
        out.append([round(max(0.0, s - start), 3), round(min(end, e) - start, 3), w])
    return out


def text_between(tr: dict | None, start: float, end: float, max_chars: int = 2500) -> str:
    if not tr:
        return ""
    lines = []
    for s, e, text in tr["segments"]:
        if e < start or s > end:
            continue
        lines.append(f"[{_fmt(s)}] {text}")
    out = "\n".join(lines)
    return out[:max_chars]


def boundaries(tr: dict | None) -> tuple[np.ndarray, np.ndarray]:
    if not tr or not tr["segments"]:
        return np.zeros(0), np.zeros(0)
    starts = np.array([s for s, _, _ in tr["segments"]], dtype=np.float64)
    ends = np.array([e for _, e, _ in tr["segments"]], dtype=np.float64)
    return starts, ends
