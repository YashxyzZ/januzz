"""Audio loudness and on-screen motion, computed by streaming decoded media from ffmpeg (low memory)."""
from __future__ import annotations

import numpy as np

from .. import tools
from . import fit

AUDIO_RATE = 8000


def loudness(path, duration: float, cancel=None, on_frac=None) -> np.ndarray:
    """Loudness in dB for every second of audio."""
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(path), "-vn",
           "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "s16le", "-"]
    sec = AUDIO_RATE * 2
    parts: list[np.ndarray] = []
    done = 0
    buf = b""
    with tools.stream_stdout(cmd, cancel) as proc:
        while True:
            chunk = proc.stdout.read(sec * 60)
            if not chunk:
                break
            buf += chunk
            usable = len(buf) - (len(buf) % sec)
            if usable:
                a = np.frombuffer(buf[:usable], dtype=np.int16).astype(np.float32).reshape(-1, AUDIO_RATE)
                rms = np.sqrt(np.mean(a * a, axis=1)) + 1.0
                parts.append(20.0 * np.log10(rms / 32768.0))
                done += len(rms)
                buf = buf[usable:]
                if on_frac and duration:
                    on_frac(min(1.0, done / duration))
    if len(buf) >= 2:
        a = np.frombuffer(buf[: len(buf) - len(buf) % 2], dtype=np.int16).astype(np.float32)
        parts.append(np.array([20.0 * np.log10((np.sqrt(np.mean(a * a)) + 1.0) / 32768.0)], np.float32))
    out = np.concatenate(parts) if parts else np.zeros(0, np.float32)
    n = int(np.ceil(duration)) if duration else len(out)
    return fit(out, n, fill=float(out.min()) if len(out) else -90.0)


def motion(path, duration: float, cancel=None, on_frac=None) -> tuple[np.ndarray, np.ndarray]:
    """(motion, scene_cut) per second from tiny grayscale frames at 2 fps."""
    fps, w, h = 2, 64, 36
    fsz = w * h
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(path), "-an", "-sn",
           "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    diffs: list[np.ndarray] = []
    prev = None
    count = 0
    rest = b""
    with tools.stream_stdout(cmd, cancel) as proc:
        while True:
            data = proc.stdout.read(fsz * fps * 60)
            if not data:
                break
            data = rest + data
            k = len(data) // fsz
            rest = data[k * fsz:]
            if k == 0:
                continue
            frames = np.frombuffer(data[: k * fsz], np.uint8).reshape(k, h, w).astype(np.int16)
            if prev is not None:
                frames = np.concatenate([prev[None], frames])
            elif len(frames):
                diffs.append(np.zeros(1, np.float32))
            if len(frames) > 1:
                diffs.append(np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2)).astype(np.float32))
            prev = frames[-1]
            count += k
            if on_frac and duration:
                on_frac(min(1.0, count / fps / duration))
    d = np.concatenate(diffs) if diffs else np.zeros(0, np.float32)
    n = int(np.ceil(duration)) if duration else int(np.ceil(len(d) / fps))
    d = fit(d, n * fps, fill=0.0).reshape(n, fps)
    per_sec = d.max(axis=1)
    med = float(np.median(per_sec)) if len(per_sec) else 0.0
    scene = (per_sec > max(25.0, med * 4.0)).astype(np.float32)
    return per_sec.astype(np.float32), scene
