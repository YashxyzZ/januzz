"""Storage: one folder per project with plain JSON files (easy to inspect and back up).

data/projects/<project-id>/
    project.json      source info, options, job status, costs
    moments.json      ranked moments (scores, AI judgement, edits)
    signals.npz       per-second signals (cached so re-ranking is instant)
    source/           downloaded audio, low-res video, chat, captions
    frames/           contact sheets the AI looked at
    clips/<clip-id>/  clip.json, source.mp4, captions.ass, voiceover, final.mp4, thumb.jpg
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from .config import DATA_DIR, PROJECTS_DIR

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{2,60}$")
_locks: dict[str, threading.RLock] = {}
_guard = threading.Lock()


def lock(pid: str) -> threading.RLock:
    with _guard:
        return _locks.setdefault(pid, threading.RLock())


def new_id(prefix: str) -> str:
    return f"{prefix}{time.strftime('%y%m%d-%H%M%S')}-{secrets.token_hex(2)}"


def check_id(value: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ValueError(f"invalid id: {value!r}")
    return value


def project_dir(pid: str) -> Path:
    return PROJECTS_DIR / check_id(pid)


def rel(path: Path) -> str:
    """Path relative to the data folder, with forward slashes (safe inside ffmpeg filters and URLs)."""
    return Path(path).resolve().relative_to(DATA_DIR.resolve()).as_posix()


def media_url(path: Path) -> str:
    return "/media/" + rel(path)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (ValueError, OSError):
        return default


def write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(25):  # Windows: another reader/antivirus may hold the file for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.04 * (attempt + 1))
    os.replace(tmp, path)


# --------------------------------------------------------------------------- projects

def load_project(pid: str) -> dict | None:
    return read_json(project_dir(pid) / "project.json")


def save_project(project: dict) -> None:
    write_json(project_dir(project["id"]) / "project.json", project)


def update_project(pid: str, fn) -> dict | None:
    with lock(pid):
        p = load_project(pid)
        if p is None:
            return None
        fn(p)
        save_project(p)
        return p


def list_projects() -> list[dict]:
    out = []
    if PROJECTS_DIR.exists():
        for d in PROJECTS_DIR.iterdir():
            if d.is_dir() and _ID_RE.match(d.name):
                p = read_json(d / "project.json")
                if p:
                    out.append(p)
    out.sort(key=lambda p: p.get("created", 0), reverse=True)
    return out


def delete_project(pid: str) -> None:
    shutil.rmtree(project_dir(pid), ignore_errors=True)


# --------------------------------------------------------------------------- moments

def load_moments(pid: str) -> list[dict]:
    return read_json(project_dir(pid) / "moments.json", []) or []


def save_moments(pid: str, moments: list[dict]) -> None:
    write_json(project_dir(pid) / "moments.json", moments)


def update_moments(pid: str, fn) -> list[dict]:
    with lock(pid):
        moments = load_moments(pid)
        fn(moments)
        save_moments(pid, moments)
        return moments


# --------------------------------------------------------------------------- clips

def clip_dir(pid: str, cid: str) -> Path:
    return project_dir(pid) / "clips" / check_id(cid)


def load_clip(pid: str, cid: str) -> dict | None:
    return read_json(clip_dir(pid, cid) / "clip.json")


def save_clip(pid: str, clip: dict) -> None:
    write_json(clip_dir(pid, clip["id"]) / "clip.json", clip)


def update_clip(pid: str, cid: str, fn) -> dict | None:
    with lock(pid):
        c = load_clip(pid, cid)
        if c is None:
            return None
        fn(c)
        save_clip(pid, c)
        return c


def list_clips(pid: str) -> list[dict]:
    root = project_dir(pid) / "clips"
    out = []
    if root.exists():
        for d in root.iterdir():
            if d.is_dir() and _ID_RE.match(d.name):
                c = read_json(d / "clip.json")
                if c:
                    out.append(c)
    out.sort(key=lambda c: c.get("created", 0), reverse=True)
    return out


def delete_clip(pid: str, cid: str) -> None:
    shutil.rmtree(clip_dir(pid, cid), ignore_errors=True)
