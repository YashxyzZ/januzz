"""Reel editing tricks, applied automatically (each can be switched off or set by hand in the editor):

- Cold-open hook: the clip's biggest reaction (~2 s) plays first, then the story starts from the beginning,
  so a scrolling viewer sees the payoff in the first second and stays to find out how it happened.
- No dead air: gaps where nobody talks and nothing loud happens are cut out (jump cuts). Game audio is
  never silent, so we use the caption words + loudness instead of plain silence detection; the peak is
  never cut and at most a third of the clip is removed.
- Facecam punch-in: the webcam zooms in (×1.25) on the reaction.
Plus the helpers that move caption words and time ranges onto the new timeline.

Reference: the "facecam card" reel breakdown in reference/facecam_card_reel.md.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .. import store, tools
from ..config import DATA_DIR

KEEP = 0.15          # keep this much of each cut gap on both sides, so words are never clipped


def loudness(src: Path, dur: float, hop: float = 0.1) -> np.ndarray:
    """RMS level every `hop` seconds of the clip's audio."""
    sr = 8000
    p = subprocess.run([tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(src), "-vn",
                        "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True,
                       creationflags=tools.NO_WINDOW)
    a = np.frombuffer(p.stdout[: len(p.stdout) // 4 * 4], dtype=np.float32)
    n = int(sr * hop)
    if a.size < n:
        return np.zeros(max(1, int(dur / hop)), np.float32)
    a = a[: a.size // n * n].reshape(-1, n)
    return np.sqrt((a ** 2).mean(axis=1)).astype(np.float32)


def find_peak(project: dict, clip: dict, moment: dict | None, dur: float, rms: np.ndarray) -> float:
    """Clip-relative time of the biggest reaction: his laugh / scream / hyped voice from the analysis,
    else the moment's peak, else the loudest half-second."""
    start = float(clip["start"])
    zf = store.project_dir(project["id"]) / "signals_z.npz"
    if zf.exists():
        try:
            with np.load(zf) as z:
                curves = [z[f"z_{k}"] for k in ("laugh", "scream", "excitement", "voice") if f"z_{k}" in z.files]
            if curves:
                react = np.max(np.stack(curves), axis=0)
                a, b = int(start), int(start + dur)
                seg = react[a:b]
                if len(seg) and float(seg.max()) > 1.5:
                    return float(np.argmax(seg)) + 0.5
        except Exception:
            pass
    if moment and start <= float(moment.get("peak", -1)) <= start + dur:
        return float(moment["peak"]) - start
    if len(rms):
        k = 5
        sm = np.convolve(rms, np.ones(k) / k, mode="same")
        return float(np.argmax(sm)) * 0.1
    return dur / 2


def dead_air(words: list, dur: float, rms: np.ndarray, peak: float, min_gap: float = 0.6) -> list[tuple[float, float]]:
    """Gaps worth cutting: nobody speaks for longer than min_gap AND it isn't loud (something happening).
    Never within 1.5 s of the peak, never the first/last half second, at most a third of the clip."""
    if not words:
        return []
    ws = sorted((float(s), float(e)) for s, e, _ in words)
    gaps, cur = [], 0.0
    for s, e in ws:
        if s - cur > min_gap:
            gaps.append((cur, s))
        cur = max(cur, e)
    if dur - cur > min_gap:
        gaps.append((cur, dur))
    loud_thr = float(np.percentile(rms, 70)) if len(rms) else 1.0
    out, removed = [], 0.0
    for a, b in sorted(gaps, key=lambda g: g[0] - g[1]):          # longest gaps first
        a2, b2 = max(a + KEEP, 0.5), min(b - KEEP, dur - 0.5)
        if b2 - a2 < 0.25 or (a2 < peak + 1.5 and b2 > peak - 1.5):
            continue
        seg = rms[int(a2 / 0.1):int(b2 / 0.1) + 1]
        if len(seg) and float(np.median(seg)) > loud_thr:
            continue                                                 # something loud is happening on screen
        if removed + (b2 - a2) > dur / 3:
            continue
        out.append((a2, b2))
        removed += b2 - a2
    return sorted(out)


def keep_segments(dur: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    segs, cur = [], 0.0
    for a, b in cuts:
        if a > cur + 0.05:
            segs.append((cur, a))
        cur = max(cur, b)
    if dur > cur + 0.05:
        segs.append((cur, dur))
    return segs


def place(segs: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """(src_start, src_end, out_start) for each segment, laid end to end."""
    out, t = [], 0.0
    for a, b in segs:
        out.append((a, b, t))
        t += b - a
    return out


def map_words(words: list, placed) -> list:
    out = []
    for a, b, o in placed:
        for s, e, w in words:
            if a <= s < b:
                out.append([round(o + s - a, 3), round(o + min(e, b) - a, 3), w])
    return sorted(out, key=lambda w: w[0])


def map_ranges(ranges: list[tuple[float, float]], placed) -> list[tuple[float, float]]:
    out = []
    for ra, rb in ranges:
        for a, b, o in placed:
            lo, hi = max(a, ra), min(b, rb)
            if hi - lo > 0.05:
                out.append((round(o + lo - a, 3), round(o + hi - a, 3)))
    return sorted(out)


def map_time(t: float, placed) -> float:
    """Where source time t first shows up in the new timeline."""
    for a, b, o in placed:
        if a <= t < b:
            return o + t - a
    return t


def map_time_all(t: float, placed) -> list[float]:
    """Every place source time t shows up (the hook repeats the big moment, so it can be twice)."""
    return [round(o + t - a, 3) for a, b, o in placed if a <= t < b]


def build_timeline_multi(pieces: list[dict], placed, has_audio: bool, fps: int, out: Path, enc: str,
                         cancel=None) -> None:
    """Like build_timeline, but the parts come from several downloaded pieces of the stream.
    pieces: [{"path", "start", "end"}] in stream seconds; placed: [(a, b, out_start)] in stream seconds."""
    def piece_for(a: float, b: float) -> int:
        for i, p in enumerate(pieces):
            if p["start"] - 0.05 <= a and b <= p["end"] + 0.05:
                return i
        raise RuntimeError(f"No downloaded piece covers {a:.2f}–{b:.2f}s")

    inputs, parts, labels = [], [], []
    for p in pieces:
        inputs += ["-i", store.rel(Path(p["path"]))]
    for i, (a, b, _) in enumerate(placed):
        k = piece_for(a, b)
        la, lb = max(0.0, a - pieces[k]["start"]), max(0.0, b - pieces[k]["start"])
        parts.append(f"[{k}:v]trim=start={la:.3f}:end={lb:.3f},setpts=PTS-STARTPTS,fps={fps},setsar=1[v{i}]")
        if has_audio:
            parts.append(f"[{k}:a]atrim=start={la:.3f}:end={lb:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                         f"aformat=channel_layouts=stereo,afade=t=in:d=0.03,afade=t=out:st={max(0.0, lb - la - 0.03):.3f}:d=0.03[a{i}]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={b - a:.3f}[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(placed)}:v=1:a=1[v][a]")
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", *inputs, "-filter_complex", ";".join(parts),
           "-map", "[v]", "-map", "[a]", *tools.intermediate_args(enc), "-c:a", "aac", "-b:a", "320k", store.rel(out)]
    try:
        tools.run(cmd, cwd=DATA_DIR, cancel=cancel, timeout=3600)
    except tools.CommandFailed:
        if enc == "libx264":
            raise
        cmd = cmd[:cmd.index("-c:v")] + tools.intermediate_args("libx264") + cmd[cmd.index("-c:a"):]
        tools.run(cmd, cwd=DATA_DIR, cancel=cancel, timeout=3600)


def plan(edit: dict, words: list, dur: float, peak: float, rms: np.ndarray) -> dict:
    """Decide hook, cuts and punch-ins for one clip. Returns plain data (also shown in the editor)."""
    r = edit.get("reel") or {}
    hook = None
    # a short clip whose payoff comes late plays straight through — build-up, then the payoff (the title
    # promises it); spoiling it with a cold open would kill the tension (pattern from viral streamer reels)
    slow_burn = r.get("hook", "auto") == "auto" and r.get("hook_at") is None and dur <= 25 and peak >= 0.6 * dur
    if r.get("hook", "auto") != "off" and dur >= 8 and not slow_burn:
        hl = min(3.0, max(1.0, float(r.get("hook_len") or 2.0)))
        at = r.get("hook_at")
        center = float(at) if isinstance(at, (int, float)) else peak
        a = min(max(0.0, center - hl * 0.45), dur - hl)
        if a > 1.0:                                   # a hook right at the start would just repeat itself
            hook = (round(a, 2), round(a + hl, 2))
    cuts = dead_air(words, dur, rms, peak, float(r.get("max_gap") or 0.6)) if r.get("tighten", True) else []
    segs = ([hook] if hook else []) + keep_segments(dur, cuts)
    placed = place(segs)
    punch_src = []
    if r.get("punch", "auto") != "off":
        manual = r.get("punch_ranges")
        if isinstance(manual, list) and manual:
            punch_src = [(float(a), float(b)) for a, b in manual if float(b) > float(a)]
        else:
            punch_src = [(max(0.0, peak - 0.3), min(dur, peak + 2.6))]
    total = placed[-1][2] + placed[-1][1] - placed[-1][0] if placed else dur
    return {"hook": hook, "cuts": cuts, "placed": placed, "punches": map_ranges(punch_src, placed),
            "peak": round(peak, 2), "duration": round(total, 3), "cut_seconds": round(sum(b - a for a, b in cuts), 2)}


def build_timeline(src: Path, placed, has_audio: bool, fps: int, out: Path, enc: str, cancel=None) -> None:
    """Hook + kept segments, joined into one near-lossless file (the real render works from this)."""
    parts, labels = [], []
    for i, (a, b, _) in enumerate(placed):
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,fps={fps},setsar=1[v{i}]")
        if has_audio:
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                         f"aformat=channel_layouts=stereo,afade=t=in:d=0.02,afade=t=out:st={max(0.0, b - a - 0.02):.3f}:d=0.02[a{i}]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={b - a:.3f}[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(placed)}:v=1:a=1[v][a]")
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-i", store.rel(src), "-filter_complex", ";".join(parts),
           "-map", "[v]", "-map", "[a]", *tools.intermediate_args(enc), "-c:a", "aac", "-b:a", "320k", store.rel(out)]
    try:
        tools.run(cmd, cwd=DATA_DIR, cancel=cancel, timeout=3600)
    except tools.CommandFailed:
        if enc == "libx264":
            raise
        cmd = cmd[:cmd.index("-c:v")] + tools.intermediate_args("libx264") + cmd[cmd.index("-c:a"):]
        tools.run(cmd, cwd=DATA_DIR, cancel=cancel, timeout=3600)
