"""Your sound library: trending meme sounds ("patches") and background tracks.

The catalog (app/sounds.json) lists what trends on Indian Reels, with when each one fits. Januzz ships no
copyrighted audio — you add the files once (Sounds page: drop them in, they're matched to the catalog by
file name; anything else becomes a custom sound you tag yourself). After that the auto-editor
(render/autosound.py) picks and places them by itself.

Files live in %USERPROFILE%\\Januzz\\sfx\\library\\ with index.json:
    {"files": {"<catalog id>": "<file name>"},
     "custom": [{"id": "c-…", "name", "file", "kind": "patch" | "music", "events": [...], "moods": [...]}],
     "drops": {"<file name>": seconds}}       # where each track's beat drops (measured once)
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .. import store, tools
from ..config import APP_DIR, HOME

CATALOG_FILE = APP_DIR / "sounds.json"
LIB_DIR = HOME / "sfx" / "library"
INDEX_FILE = LIB_DIR / "index.json"
AUDIO_EXT = (".wav", ".mp3", ".ogg", ".m4a", ".aac", ".flac", ".opus", ".webm")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")      # reaction memes: shown full screen for a beat
MUSIC_MIN_S = 20.0           # longer than this = a track, shorter = a sound patch
_lock = threading.RLock()
_cat_cache: dict = {"mtime": 0.0, "data": None}


def catalog() -> dict:
    m = CATALOG_FILE.stat().st_mtime
    if _cat_cache["data"] is None or _cat_cache["mtime"] != m:
        _cat_cache["data"] = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
        _cat_cache["mtime"] = m
    return _cat_cache["data"]


def entry(eid: str) -> dict | None:
    c = catalog()
    for e in c["patches"]:
        if e["id"] == eid:
            return {**e, "kind": "patch"}
    for e in c["music"]:
        if e["id"] == eid:
            return {**e, "kind": "music"}
    for e in index().get("custom", []):
        if e["id"] == eid:
            return dict(e)
    return None


def index() -> dict:
    with _lock:
        data = store.read_json(INDEX_FILE) or {}
        data.setdefault("files", {})
        data.setdefault("custom", [])
        data.setdefault("drops", {})
        return data


def _save(data: dict) -> None:
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    store.write_json(INDEX_FILE, data)


def _norm(s: str) -> str:
    s = re.sub(r"\.[a-z0-9]{2,4}$", "", (s or "").lower())
    s = re.sub(r"[_\-.()\[\]]+", " ", s)
    s = re.sub(r"\b(sound|effect|sfx|meme|audio|mp3|official|video|lyrics|full|song|hd|4k|remix|trending|viral|reels?)\b", " ", s)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def match(filename: str, kind: str | None = None) -> str | None:
    """The catalog id a file name belongs to (longest keyword wins), or None."""
    name = _norm(filename)
    squashed = name.replace(" ", "")
    best, best_len = None, 0
    c = catalog()
    pools = []
    if kind in (None, "patch"):
        pools.append(c["patches"])
    if kind in (None, "music"):
        pools.append(c["music"])
    for pool in pools:
        for e in pool:
            for kw in e.get("match", []) + [e["id"].replace("-", " ")]:
                k = _norm(kw)
                if not k:
                    continue
                hit = re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", name) or (len(k) >= 5 and k.replace(" ", "") in squashed)
                if hit and len(k) > best_len:
                    best, best_len = e["id"], len(k)
    return best


def duration(path: Path) -> float:
    try:
        return float(tools.media_info(path).get("duration") or 0.0)
    except Exception:
        return 0.0


def add_file(src: Path, original_name: str, eid: str | None = None, kind: str | None = None) -> dict:
    """Put an audio file into the library. Matched to a catalog entry by name (or the id you give);
    otherwise kept as a custom sound. Returns what happened."""
    ext = Path(original_name).suffix.lower()
    if ext not in AUDIO_EXT + IMAGE_EXT:
        raise ValueError(f"{original_name}: not an audio file or picture ({', '.join(AUDIO_EXT + IMAGE_EXT)})")
    if ext in IMAGE_EXT:
        dur, guess_kind, eid = 0.0, "image", None      # reaction memes are always your own, tagged by you
    else:
        dur = duration(src)
        if dur <= 0.05:
            raise ValueError(f"{original_name}: couldn't read any audio")
        guess_kind = kind or ("music" if dur >= MUSIC_MIN_S else "patch")
    if guess_kind != "image":
        eid = eid or match(original_name, guess_kind) or match(original_name)
    with _lock:
        data = index()
        LIB_DIR.mkdir(parents=True, exist_ok=True)
        if eid and entry(eid) and not eid.startswith("c-"):
            dest = LIB_DIR / f"{eid}{ext}"
            old = data["files"].get(eid)
            if old and old != dest.name:
                (LIB_DIR / old).unlink(missing_ok=True)
            src_bytes = Path(src).read_bytes()
            dest.write_bytes(src_bytes)
            data["files"][eid] = dest.name
            _save(data)
            e = entry(eid)
            return {"id": eid, "name": e["name"], "kind": e["kind"], "matched": True, "seconds": round(dur, 1)}
        base = re.sub(r"[^a-z0-9]+", "-", _norm(original_name))[:40].strip("-")
        cid = "c-" + (base or str(int(time.time())))
        dest = LIB_DIR / f"{cid}{ext}"
        dest.write_bytes(Path(src).read_bytes())
        data["custom"] = [c for c in data["custom"] if c["id"] != cid]
        data["custom"].append({"id": cid, "name": Path(original_name).stem[:60], "file": dest.name, "kind": guess_kind,
                               "events": [], "moods": []})
        _save(data)
        return {"id": cid, "name": Path(original_name).stem[:60], "kind": guess_kind, "matched": False,
                "seconds": round(dur, 1)}


def set_tags(cid: str, events: list | None = None, moods: list | None = None, kind: str | None = None) -> dict:
    with _lock:
        data = index()
        for c in data["custom"]:
            if c["id"] == cid:
                if events is not None:
                    c["events"] = [e for e in events if e in catalog()["events"]]
                if moods is not None:
                    c["moods"] = [m for m in moods if m in catalog()["moods"]]
                if kind in ("patch", "music", "image"):
                    c["kind"] = kind
                _save(data)
                return c
    raise KeyError(cid)


def remove(eid: str) -> None:
    with _lock:
        data = index()
        f = data["files"].pop(eid, None)
        if f:
            (LIB_DIR / f).unlink(missing_ok=True)
        keep = []
        for c in data["custom"]:
            if c["id"] == eid:
                (LIB_DIR / c["file"]).unlink(missing_ok=True)
            else:
                keep.append(c)
        data["custom"] = keep
        _save(data)


def file_for(eid: str) -> Path | None:
    data = index()
    name = data["files"].get(eid)
    if not name:
        c = next((c for c in data["custom"] if c["id"] == eid), None)
        name = c["file"] if c else None
    p = LIB_DIR / name if name else None
    return p if p and p.is_file() else None


def patches_for(event: str) -> list[dict]:
    """Every sound you have for an event: catalog entries with a file + your tagged custom sounds."""
    data = index()
    out = []
    for e in catalog()["patches"]:
        if event in e.get("events", []) and e["id"] in data["files"] and file_for(e["id"]):
            out.append({**e, "kind": "patch", "path": file_for(e["id"])})
    for c in data["custom"]:
        if c.get("kind") == "patch" and event in c.get("events", []) and file_for(c["id"]):
            out.append({**c, "path": file_for(c["id"]), "voice": True})
    return out


def images_for(event: str) -> list[dict]:
    """Your reaction memes (pictures) tagged for an event."""
    return [{**c, "path": file_for(c["id"])} for c in index()["custom"]
            if c.get("kind") == "image" and event in c.get("events", []) and file_for(c["id"])]


def music_for(mood: str) -> list[dict]:
    data = index()
    out = []
    for e in catalog()["music"]:
        if mood in e.get("moods", []) and e["id"] in data["files"] and file_for(e["id"]):
            out.append({**e, "kind": "music", "path": file_for(e["id"])})
    for c in data["custom"]:
        if c.get("kind") == "music" and mood in c.get("moods", []) and file_for(c["id"]):
            out.append({**c, "path": file_for(c["id"])})
    return out


def drop_time(path: Path) -> float:
    """Where the beat drops in a track (the biggest jump in loudness in its first 75 s), measured once."""
    with _lock:
        data = index()
        if path.name in data["drops"]:
            return float(data["drops"][path.name])
    sr = 8000
    try:
        p = subprocess.run([tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-t", "75", "-i", str(path),
                            "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, timeout=120,
                           creationflags=tools.NO_WINDOW)
        a = np.frombuffer(p.stdout[: len(p.stdout) // 4 * 4], np.float32)
        hop = sr // 10
        r = np.sqrt((a[: len(a) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-6
        db = 20 * np.log10(r)
        sm = np.convolve(db, np.ones(10) / 10, mode="same")
        rise = sm[20:] - sm[:-20]                       # 2 s later vs now
        i = int(np.argmax(rise[:max(1, len(rise) - 10)])) if len(rise) > 10 else 0
        drop = round((i + 20) / 10.0, 2) if len(rise) > 10 and rise[i] > 4 else 0.0
    except Exception:
        drop = 0.0
    with _lock:
        data = index()
        data["drops"][path.name] = drop
        _save(data)
    return drop


def status() -> dict:
    """Everything for the Sounds page."""
    c = catalog()
    data = index()

    def row(e, kind):
        f = file_for(e["id"])
        return {"id": e["id"], "name": e["name"], "kind": kind, "events": e.get("events", []), "moods": e.get("moods", []),
                "note": e.get("note", ""), "search": e.get("search", e["name"]), "fallback": e.get("fallback"),
                "voice": e.get("voice", False), "have": bool(f), "file": f.name if f else None,
                "credit": e.get("credit")}
    return {"events": c["events"], "moods": c["moods"], "folder": str(LIB_DIR),
            "patches": [row(e, "patch") for e in c["patches"]],
            "music": [row(e, "music") for e in c["music"]],
            "custom": [{**cu, "have": bool(file_for(cu["id"]))} for cu in data["custom"]]}
