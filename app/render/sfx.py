"""Sound effects for reels — placed automatically on the beats that matter, or by hand in the editor.

Every built-in sound is synthesized here (numpy → WAV), so there is nothing copyrighted in a render. To use
the real trending sounds (vine boom, bruh, emotional damage…), drop your own .mp3/.wav files into
    %USERPROFILE%\\Januzz\\sfx\\<kind>\\        e.g.  sfx\\boom\\vine-boom.mp3
and Januzz uses them instead of the built-in one (a random one if there are several).
Background music (optional, off by default) comes only from your own files in sfx\\music\\ (sub-folders per
mood: hype, funny, chill, romance, sad).

How editors use them (and what the automatic placement does):
- whoosh   on a jump cut that skips time — the viewer feels the cut instead of seeing a glitch
- rewind   after the cold-open hook, going back to where the story starts
- riser    the ~1.7 s before the big moment — builds tension
- boom     ON the big moment (deep "vine boom" style hit), with a white flash + shake
- pop      on smaller highlights (with an emoji pop)
- ding / shimmer / heartbeat / boing / scratch / glitch — for skill, romance, emotional, funny, fail, glitch
Restraint: at most ~8 hits per reel, never two within a second, the voice always stays on top.
"""
from __future__ import annotations

import math
import random
import wave
from pathlib import Path

import numpy as np

from ..config import DATA_DIR, HOME

SR = 48000
USER_DIR = HOME / "sfx"
BUILTIN_DIR = DATA_DIR / "sfx_builtin"
BUILTIN_VERSION = 3
AUDIO_EXT = (".wav", ".mp3", ".ogg", ".m4a", ".aac", ".flac", ".opus")
KINDS = {
    "whoosh": "Whoosh — on jump cuts / time skips",
    "rewind": "Rewind — after the hook, back to the start",
    "riser": "Riser — builds up to the big moment",
    "boom": "Boom — the big moment (vine-boom style)",
    "pop": "Pop — smaller highlights",
    "ding": "Ding — skill / win",
    "shimmer": "Shimmer — romance / wow",
    "heartbeat": "Heartbeat — emotional / tense",
    "boing": "Boing — funny",
    "scratch": "Record scratch — fail",
    "glitch": "Glitch",
    "airhorn": "Air horn — hype win",
    "crickets": "Crickets — awkward silence",
    "dun-dun": "Dun dun dunnn — dramatic / sus",
    "clang": "Metal clang — sudden fail",
    "tadaa": "Ta-daa — he pulls it off",
    "bonk": "Bonk — funny hit",
    "slide": "Slide whistle down — falling / failing",
    "sad-trombone": "Sad trombone (wah wah waaah) — fail",
}
GAIN = {"whoosh": 0.45, "rewind": 0.5, "riser": 0.45, "boom": 0.55, "pop": 0.5, "ding": 0.45, "shimmer": 0.45,
        "heartbeat": 0.6, "boing": 0.5, "scratch": 0.5, "glitch": 0.45, "airhorn": 0.4, "crickets": 0.4,
        "dun-dun": 0.5, "clang": 0.45, "tadaa": 0.45, "bonk": 0.55, "slide": 0.4, "sad-trombone": 0.45}
# the hit on the big moment, by moment type
HIT = {"funny": "boom", "reaction": "boom", "chaos": "boom", "boss": "boom", "fail": "scratch", "skill": "ding",
       "romance": "shimmer", "wow": "shimmer", "emotional": "heartbeat", "glitch": "glitch", "secret": "ding",
       "story": "boom", "chat": "pop", "other": "boom"}
EMOJI = {"funny": "😂", "reaction": "😱", "chaos": "💥", "boss": "⚔️", "fail": "💀", "skill": "🎯", "romance": "😳",
         "wow": "🤩", "emotional": "🥺", "glitch": "👾", "secret": "👀", "story": "😮", "chat": "💬", "other": "🔥"}
CALM = {"romance", "emotional", "wow"}     # no flash / shake / riser on soft moments


# ----------------------------------------------------------------------------- synthesis

def _t(d: float) -> np.ndarray:
    return np.arange(int(SR * d), dtype=np.float64) / SR


def _norm(x: np.ndarray, peak: float = 0.89) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return x * (peak / m)


def _fade(x: np.ndarray, fin: float = 0.004, fout: float = 0.02) -> np.ndarray:
    n_in, n_out = max(1, int(SR * fin)), max(1, int(SR * fout))
    x = x.copy()
    x[:n_in] *= np.linspace(0, 1, n_in)
    x[-n_out:] *= np.linspace(1, 0, n_out)
    return x


def _svf(x: np.ndarray, fc: np.ndarray, q: float = 0.7, mode: str = "bp") -> np.ndarray:
    """State-variable filter with a cutoff that can move every sample."""
    low = band = 0.0
    out = np.empty_like(x)
    f = 2.0 * np.sin(np.pi * np.clip(fc, 20, SR / 6) / SR)
    damp = 1.0 / q
    for i in range(len(x)):
        high = x[i] - low - damp * band
        band += f[i] * high
        low += f[i] * band
        out[i] = band if mode == "bp" else (low if mode == "lp" else high)
    return out


def _reverb(x: np.ndarray, decay: float = 0.35, room: float = 0.06) -> np.ndarray:
    x = x.copy()
    tail = min(len(x), int(SR * 0.25))
    x[-tail:] *= np.linspace(1, 0, tail) ** 2      # no click where the dry sound stops
    out = np.concatenate([x, np.zeros(int(SR * 0.6))])
    for k, d in enumerate((room, room * 1.37, room * 1.71, room * 2.13)):
        n = int(SR * d)
        g = decay ** (k + 1)
        out[n:n + len(x)] += g * x
    return out


def _stereo(x: np.ndarray, pan: np.ndarray | float = 0.0) -> np.ndarray:
    p = np.clip(np.asarray(pan, np.float64), -1, 1)
    l, r = np.cos((p + 1) * np.pi / 4), np.sin((p + 1) * np.pi / 4)
    return np.stack([x * l * 1.41, x * r * 1.41], axis=1)


def _whoosh(rng) -> np.ndarray:
    t = _t(0.6)
    n = rng.standard_normal(len(t))
    shape = np.sin(np.pi * np.clip(t / 0.6, 0, 1)) ** 1.6
    fc = 350 + 5200 * shape
    x = _svf(_svf(n, fc, q=2.2), fc, q=2.2) * shape
    return _stereo(_fade(_norm(x)), np.linspace(-0.8, 0.8, len(t)))


def _rewind(rng) -> np.ndarray:
    t = _t(0.75)
    f = 900 + 1800 * np.abs(np.sin(2 * np.pi * 11 * t)) * (1 - 0.5 * t / 0.75)
    ph = 2 * np.pi * np.cumsum(f) / SR
    squeal = np.sign(np.sin(ph)) * 0.25 + np.sin(ph) * 0.5
    noise = _svf(rng.standard_normal(len(t)), f * 1.5, q=2.0) * 0.6
    env = np.minimum(1, t / 0.05) * (1 - 0.6 * t / 0.75) * (0.75 + 0.25 * np.sin(2 * np.pi * 23 * t))
    return _stereo(_fade(_norm((squeal + noise) * env), fout=0.05), 0.0)


def _riser(rng) -> np.ndarray:
    d = 1.8
    t = _t(d)
    k = t / d
    f = 220 * 2 ** (3 * k ** 1.3)
    ph = 2 * np.pi * np.cumsum(f * (1 + 0.006 * np.sin(2 * np.pi * 6 * t))) / SR
    tone = 0.5 * np.sin(ph) + 0.25 * np.sin(2 * ph) + 0.12 * np.sin(3 * ph)
    noise = _svf(rng.standard_normal(len(t)), 500 + 7000 * k ** 1.5, q=0.9)
    x = (0.6 * tone + 0.8 * noise) * k ** 2.2
    return _stereo(_fade(_norm(x), fin=0.05, fout=0.012), 0.0)


def _boom(rng) -> np.ndarray:
    t = _t(1.4)
    f = 42 + 95 * np.exp(-t * 7)
    ph = 2 * np.pi * np.cumsum(f) / SR
    body = np.sin(ph) * np.exp(-t * 2.6)
    sub = 0.5 * np.sin(2 * np.pi * 38 * t) * np.exp(-t * 2.0)
    click = _svf(rng.standard_normal(len(t)), np.full(len(t), 1800.0), q=0.8, mode="lp") * np.exp(-t * 90) * 0.7
    x = np.tanh(2.2 * (body + sub + click)) / np.tanh(2.2)
    x = _reverb(x, decay=0.3, room=0.045)
    return _stereo(_fade(_norm(x), fout=0.25), 0.0)


def _pop(rng) -> np.ndarray:
    t = _t(0.2)
    f = 260 + 650 * np.exp(-t * 45)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 28)
    x[:int(SR * 0.002)] += 0.6
    return _stereo(_fade(_norm(x)), 0.15)


def _ding(rng) -> np.ndarray:
    t = _t(1.5)
    base = 1318.5
    x = sum(a * np.sin(2 * np.pi * base * r * t) * np.exp(-t * dcy)
            for r, a, dcy in ((1, 1.0, 3.2), (2.0, 0.45, 4.5), (2.76, 0.3, 6.0), (4.2, 0.18, 8.0)))
    x *= np.minimum(1, t / 0.003)
    return _stereo(_fade(_norm(_reverb(x, 0.25, 0.05)), fout=0.2), 0.1)


def _shimmer(rng) -> np.ndarray:
    t = _t(1.4)
    x = np.zeros(len(t))
    for k, hz in enumerate((1046.5, 1318.5, 1568.0, 2093.0, 2637.0)):
        s = int(SR * 0.07 * k)
        tt = t[: len(t) - s]
        x[s:] += 0.5 * np.sin(2 * np.pi * hz * tt) * np.exp(-tt * 3.5) * np.minimum(1, tt / 0.004)
    sparkle = _svf(rng.standard_normal(len(t)), np.full(len(t), 9000.0), q=3.0) * np.exp(-t * 4) * 0.25
    pan = 0.6 * np.sin(2 * np.pi * 1.3 * t)
    return _stereo(_fade(_norm(_reverb(x + sparkle, 0.35, 0.07)), fout=0.3), np.concatenate([pan, np.zeros(int(SR * 0.6))]))


def _heartbeat(rng) -> np.ndarray:
    t = _t(1.0)
    x = np.zeros(len(t))
    for start, amp in ((0.0, 1.0), (0.26, 0.75)):
        s = int(SR * start)
        tt = t[: len(t) - s]
        x[s:] += amp * np.sin(2 * np.pi * (48 + 30 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 13)
    return _stereo(_fade(_norm(np.tanh(1.8 * x))), 0.0)


def _boing(rng) -> np.ndarray:
    t = _t(0.75)
    f = 170 + 210 * (1 - np.exp(-t * 9)) + 45 * np.sin(2 * np.pi * 17 * t) * np.exp(-t * 3)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2) * np.minimum(1, t / 0.005)
    return _stereo(_fade(_norm(x)), -0.2)


def _scratch(rng) -> np.ndarray:
    t = _t(0.5)
    stroke = np.abs(np.sin(2 * np.pi * 3.2 * t))
    fc = 400 + 3200 * stroke
    x = _svf(rng.standard_normal(len(t)), fc, q=3.5) * (0.3 + stroke) * np.minimum(1, t / 0.01)
    ph = 2 * np.pi * np.cumsum(180 + 900 * stroke) / SR
    x += 0.35 * np.sign(np.sin(ph)) * stroke
    return _stereo(_fade(_norm(x), fout=0.04), 0.0)


def _glitch(rng) -> np.ndarray:
    t = _t(0.4)
    x = np.zeros(len(t))
    n = int(SR * 0.03)
    for k in range(0, len(t) - n, int(SR * 0.055)):
        if rng.random() < 0.8:
            hz = rng.choice([220, 440, 880, 1760, 3520])
            seg = np.sign(np.sin(2 * np.pi * hz * t[:n])) * 0.5 + rng.standard_normal(n) * 0.3
            x[k:k + n] += seg
    x = np.round(x * 6) / 6
    return _stereo(_fade(_norm(x)), 0.0)


def _saw(freq, t, nh=18):
    """Band-limited sawtooth (additive)."""
    x = np.zeros_like(t)
    for k in range(1, nh + 1):
        if k * np.max(freq) > SR * 0.45:
            break
        x += np.sin(2 * np.pi * k * np.cumsum(np.broadcast_to(freq, t.shape)) / SR) / k
    return x


def _airhorn(rng) -> np.ndarray:
    """MLG-style air horn: honk, honk, hooonk (a fat detuned chord)."""
    out = np.zeros(int(SR * 1.35))
    for start, d in ((0.0, 0.16), (0.2, 0.16), (0.42, 0.85)):
        t = _t(d)
        bend = 1 - 0.03 * np.exp(-t * 30)
        x = sum(_saw(f * bend, t, 14) for f in (466.2, 470.0, 587.3, 698.5)) / 4
        x = np.tanh(2.5 * x) * np.minimum(1, t / 0.01) * np.minimum(1, (d - t) / 0.03)
        s = int(SR * start)
        out[s:s + len(x)] += x
    return _stereo(_norm(out), 0.0)


def _crickets(rng) -> np.ndarray:
    t = _t(2.4)
    chirp = np.clip(np.sin(2 * np.pi * 30 * t), 0, 1) ** 2                       # soft pulses, no clicks
    groups = np.clip(np.sin(np.pi * (t % 0.8) / 0.34), 0, 1) * ((t % 0.8) < 0.34)
    x = np.sin(2 * np.pi * 4300 * t) * chirp * groups * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t))
    g2 = np.clip(np.sin(np.pi * ((t + 0.4) % 0.8) / 0.27), 0, 1) * (((t + 0.4) % 0.8) < 0.27)
    x2 = np.sin(2 * np.pi * 4700 * t) * np.clip(np.sin(2 * np.pi * 28 * t + 1), 0, 1) ** 2 * g2 * 0.5
    return _stereo(_fade(_norm(x + x2), fin=0.05, fout=0.3), np.linspace(-0.4, 0.4, len(t)))


def _brass(freq, d, vib=0.0):
    t = _t(d)
    f = freq * (1 + vib * np.sin(2 * np.pi * 5.5 * t) * np.minimum(1, t / 0.4))
    x = np.zeros_like(t)
    for k in range(1, 12):
        x += np.sin(2 * np.pi * k * np.cumsum(f) / SR) / k ** 1.3 * np.exp(-t * 0.8 * (k - 1) / max(d, 0.2))
    return np.tanh(1.5 * x) * np.minimum(1, t / 0.03) * np.minimum(1, (d - t) / 0.06)


def _dundun(rng) -> np.ndarray:
    """Dramatic 'dun dun dunnn'."""
    out = np.zeros(int(SR * 2.2))
    for start, f, d, v in ((0.0, 146.8, 0.28, 0.0), (0.36, 138.6, 0.28, 0.0), (0.72, 130.8, 1.4, 0.012)):
        x = _brass(f, d, v) + 0.5 * _brass(f / 2, d, v)
        s = int(SR * start)
        out[s:s + len(x)] += x
    return _stereo(_norm(_reverb(out, 0.3, 0.05)), 0.0)


def _clang(rng) -> np.ndarray:
    """Metal pipe hitting the floor (clang… clang)."""
    out = np.zeros(int(SR * 1.6))
    for start, amp in ((0.0, 1.0), (0.24, 0.45), (0.4, 0.2)):
        t = _t(1.1)
        x = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t * dcy)
                for f, a, dcy in ((523, 1.0, 3.0), (1336, 0.7, 4.0), (2492, 0.5, 5.5), (3712, 0.35, 7.0), (5130, 0.25, 9.0)))
        x += rng.standard_normal(len(t)) * np.exp(-t * 80) * 0.8
        x *= np.minimum(1, (1.1 - t) / 0.3)                  # ring out smoothly
        s = int(SR * start)
        seg = x[: len(out) - s].copy()
        tail = min(len(seg), int(SR * 0.05))
        seg[-tail:] *= np.linspace(1, 0, tail)
        out[s:s + len(seg)] += amp * seg
    return _stereo(_norm(out), 0.1)


def _tadaa(rng) -> np.ndarray:
    out = np.zeros(int(SR * 1.5))
    for start, d in ((0.0, 0.14), (0.18, 1.1)):
        x = sum(_brass(f, d) for f in (261.6, 329.6, 392.0, 523.3)) / 4
        s = int(SR * start)
        out[s:s + len(x)] += x
    return _stereo(_norm(_reverb(out, 0.25, 0.04)), 0.0)


def _bonk(rng) -> np.ndarray:
    t = _t(0.25)
    x = np.sin(2 * np.pi * (320 + 300 * np.exp(-t * 60)) * t) * np.exp(-t * 26)
    n = _svf(rng.standard_normal(len(t)), np.full(len(t), 1600.0), q=2.0) * np.exp(-t * 60)
    return _stereo(_fade(_norm(x + 0.6 * n)), 0.0)


def _slide(rng) -> np.ndarray:
    """Slide whistle going down (something falls / fails)."""
    t = _t(0.9)
    f = 1700 * (300 / 1700) ** (t / 0.9) * (1 + 0.02 * np.sin(2 * np.pi * 9 * t))
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.15 * np.sin(4 * np.pi * np.cumsum(f) / SR)
    return _stereo(_fade(_norm(x * np.minimum(1, t / 0.03)), fout=0.08), 0.0)


def _sad_trombone(rng) -> np.ndarray:
    """Wah wah wah waaah."""
    out = np.zeros(int(SR * 2.6))
    for start, f, d, v in ((0.0, 233.1, 0.36, 0.0), (0.42, 220.0, 0.36, 0.0), (0.84, 207.7, 0.36, 0.0),
                           (1.26, 196.0, 1.2, 0.025)):
        t = _t(d)
        wah = 0.55 + 0.45 * np.sin(np.pi * np.clip(t / d, 0, 1))
        x = _brass(f, d, v) * wah
        s = int(SR * start)
        out[s:s + len(x)] += x
    return _stereo(_norm(out), 0.0)


_SYNTH = {"whoosh": _whoosh, "rewind": _rewind, "riser": _riser, "boom": _boom, "pop": _pop, "ding": _ding,
          "shimmer": _shimmer, "heartbeat": _heartbeat, "boing": _boing, "scratch": _scratch, "glitch": _glitch,
          "airhorn": _airhorn, "crickets": _crickets, "dun-dun": _dundun, "clang": _clang, "tadaa": _tadaa,
          "bonk": _bonk, "slide": _slide, "sad-trombone": _sad_trombone}


def _write_wav(path: Path, x: np.ndarray) -> None:
    peak = float(np.max(np.abs(x))) or 1.0
    if peak > 0.89:                          # panning can push one side over the top
        x = x * (0.89 / peak)
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    tmp.replace(path)


def builtin(kind: str) -> Path:
    """The built-in WAV for a kind (made on first use)."""
    if kind not in _SYNTH:
        raise KeyError(kind)
    p = BUILTIN_DIR / f"{kind}_v{BUILTIN_VERSION}.wav"
    if not p.exists():
        rng = np.random.default_rng(sum(ord(c) * (i + 1) for i, c in enumerate(kind)))
        _write_wav(p, _SYNTH[kind](rng))
    return p


def user_files(kind: str) -> list[Path]:
    d = USER_DIR / kind
    if not d.is_dir():
        return []
    return sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXT)


# a built-in hit is replaced by the real meme sound when it's in your library (Sounds page)
LIB_FOR_KIND = {"boom": "vine-boom", "airhorn": "airhorn", "crickets": "crickets", "dun-dun": "dun-dun-dunn",
                "clang": "metal-pipe"}


def path(kind: str, seed: str = "") -> Path:
    """Your own sound for this kind if you added one (random pick, the same for the same clip), else built-in.
    "lib:<id>" = a sound from your library."""
    if kind.startswith("lib:"):
        from . import library
        f = library.file_for(kind[4:])
        if f:
            return f
        e = library.entry(kind[4:]) or {}
        kind = e.get("fallback") or "pop"
    mine = user_files(kind)
    if mine:
        return random.Random(f"{kind}:{seed}").choice(mine)
    if kind in LIB_FOR_KIND:
        from . import library
        f = library.file_for(LIB_FOR_KIND[kind])
        if f:
            return f
    return builtin(kind)


def music_file(category: str, seed: str = "") -> Path | None:
    """A background track from your own sfx/music folder (mood sub-folder first), or None."""
    base = USER_DIR / "music"
    if not base.is_dir():
        return None
    mood = {"funny": "funny", "romance": "romance", "emotional": "sad", "wow": "chill"}.get(category, "hype")
    for d in (base / mood, base):
        if d.is_dir():
            fs = sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXT)
            if fs:
                return random.Random(f"music:{seed}").choice(fs)
    return None


def ensure_user_dirs() -> Path:
    """Create the sfx folders (with a short readme) so you can drop sounds in."""
    for k in list(KINDS) + ["music"]:
        (USER_DIR / k).mkdir(parents=True, exist_ok=True)
    readme = USER_DIR / "README.txt"
    if not readme.exists():
        readme.write_text(
            "Januzz sound effects\n\nDrop .mp3 / .wav files into a folder to use them instead of the built-in sound:\n"
            + "\n".join(f"  {k:10s} {d}" for k, d in KINDS.items())
            + "\n  music      background music (optional; sub-folders hype / funny / chill / romance / sad)\n\n"
              "Only use sounds you have the rights to (or that are free to use).\n", encoding="utf-8")
    return USER_DIR


def catalog() -> dict:
    return {"kinds": [{"id": k, "label": d, "mine": len(user_files(k))} for k, d in KINDS.items()],
            "music": len([f for f in (USER_DIR / "music").rglob("*") if f.suffix.lower() in AUDIO_EXT])
            if (USER_DIR / "music").is_dir() else 0,
            "folder": str(USER_DIR)}


# ----------------------------------------------------------------------------- automatic placement

def auto_cues(rp: dict, category: str) -> list[dict]:
    """Where the sounds go, from the reel plan (output seconds):
    rp = {"duration", "hook": [a, b] | None, "hook_peak": t | None, "main": t | None (story occurrence),
          "highlights": [t, …] (smaller moments), "skips": [[t, seconds_skipped]], "rewind": bool}"""
    cues: list[dict] = []
    dur = float(rp.get("duration") or 0)

    def free(t: float, gap: float = 1.0) -> bool:
        return 0.0 <= t < dur - 0.2 and all(abs(t - c["t"]) >= gap for c in cues if c["kind"] != "riser")

    def add(t: float, kind: str) -> None:
        cues.append({"t": round(max(0.0, t), 2), "kind": kind, "gain": GAIN.get(kind, 0.5)})

    hit = HIT.get(category, "boom")
    if rp.get("hook") and rp.get("hook_peak") is not None:
        add(rp["hook_peak"], hit)
        end = float(rp["hook"][1])
        add(end - 0.3, "rewind" if rp.get("rewind") else "whoosh")
    main = rp.get("main")
    if main is not None and free(main, 1.0):
        if category not in CALM and main - 1.75 > 0.5 and all(not (main - 2.6 <= c["t"] <= main) for c in cues):
            cues.append({"t": round(main - 1.75, 2), "kind": "riser", "gain": GAIN["riser"]})
        add(main, hit)
    for t, skipped in rp.get("skips") or []:
        if free(t - 0.25, 1.2):
            add(t - 0.25, "whoosh")
    for t in rp.get("highlights") or []:
        if free(t, 1.5):
            add(t, "pop" if category not in ("funny",) else "boing")
    cues.sort(key=lambda c: c["t"])
    return cues[:9]


def auto_fx(rp: dict, category: str) -> dict:
    """Visual hits that go with the sounds: flash + shake on the big moment, emoji pops, time-skip labels."""
    calm = category in CALM
    out = {"flash": [], "shake": [], "emoji": [], "labels": []}
    main = rp.get("main")
    if main is not None:
        if not calm:
            out["flash"].append(round(main, 2))
            out["shake"].append([round(main, 2), round(main + 0.4, 2)])
        out["emoji"].append({"t": round(main + 0.1, 2), "char": EMOJI.get(category, "🔥"), "big": True})
    for t in (rp.get("highlights") or [])[:2]:
        out["emoji"].append({"t": round(t + 0.1, 2), "char": rp.get("highlight_emoji") or EMOJI.get(category, "🔥"),
                             "big": False})
    for t, skipped in rp.get("skips") or []:
        if skipped >= 20:
            out["labels"].append({"t": round(t, 2), "text": time_label(skipped, later=True)})
    if rp.get("rewind") and rp.get("hook"):
        out["labels"].append({"t": round(float(rp["hook"][1]), 2), "text": time_label(rp.get("rewind_s") or 30, later=False)})
    return out


def time_label(seconds: float, later: bool = True) -> str:
    s = float(seconds)
    if s < 50:
        txt = f"{int(round(s / 5.0) * 5) or 5} SECONDS"
    elif s < 90:
        txt = "1 MINUTE"
    else:
        txt = f"{int(round(s / 60.0))} MINUTES"
    return f"{txt} LATER" if later else f"{txt} EARLIER"
