"""Built-in background music beds, composed by code (numpy only) — original, copyright-free, ~30 s loops.

They are the fallback when you haven't added your own trending tracks for a mood (Sounds page). Each bed
starts quiet and has a "drop" (where the beat comes in) — the auto-editor lines the drop up with the big
moment of the reel.

  phonk     130 BPM  dark cowbell + 808 — fights, chases, crazy driving (gaming edits)
  funny     124 BPM  bouncy plucks + tuba bass — goofy moments, laughing
  sneaky     96 BPM  pizzicato walking bass + finger snaps — sus / risky / sneaking
  smooth     92 BPM  R&B keys + snaps — spicy / flirty / club
  sad        72 BPM  soft piano — emotional, fails that hurt
  chill      84 BPM  lo-fi keys + dusty drums — exploring, calm driving
  suspense   90 BPM  drone + ticking clock — tense, horror, waiting
"""
from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

from ..config import DATA_DIR

SR = 44100
OUT_DIR = DATA_DIR / "sfx_builtin"
VERSION = 3
MOOD_BED = {"hype": "phonk", "funny": "funny", "sneaky": "sneaky", "spicy": "smooth", "romantic": "smooth",
            "sad": "sad", "chill": "chill", "suspense": "suspense"}
NAMES = {"phonk": "Januzz Phonk (built-in)", "funny": "Januzz Bouncy (built-in)", "sneaky": "Januzz Sneaky (built-in)",
         "smooth": "Januzz Smooth (built-in)", "sad": "Januzz Sad Piano (built-in)", "chill": "Januzz Lo-fi (built-in)",
         "suspense": "Januzz Suspense (built-in)"}


def _f(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _t(d: float) -> np.ndarray:
    return np.arange(int(SR * d)) / SR


class Mix:
    def __init__(self, seconds: float):
        self.L = np.zeros(int(SR * seconds) + SR)
        self.R = np.zeros_like(self.L)

    def add(self, x: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
        i = int(at * SR)
        if i >= len(self.L) or len(x) == 0:
            return
        x = x[: len(self.L) - i] * gain
        a = (pan + 1) * math.pi / 4
        self.L[i:i + len(x)] += x * math.cos(a) * 1.41
        self.R[i:i + len(x)] += x * math.sin(a) * 1.41

    def out(self, seconds: float) -> np.ndarray:
        n = int(SR * seconds)
        st = np.stack([self.L[:n], self.R[:n]], axis=1)
        fade = int(SR * 0.02)
        st[:fade] *= np.linspace(0, 1, fade)[:, None]
        st[-fade:] *= np.linspace(1, 0, fade)[:, None]
        peak = float(np.max(np.abs(st))) or 1.0
        return st * (0.89 / peak)


def _band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """FFT band-pass (soft edges)."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    m = 1 / (1 + (lo / np.maximum(f, 1)) ** 4) / (1 + (f / hi) ** 4)
    return np.fft.irfft(X * m, len(x))


def _harm(freq: float, d: float, nh: int = 16, slope: float = 1.0, bright: float = 0.0, odd: bool = False,
          detune: float = 0.0) -> np.ndarray:
    """Additive tone: harmonics with 1/k^slope amplitude; `bright` > 0 makes upper harmonics die faster
    (a natural 'filter closing' like a pluck or a brass note)."""
    t = _t(d)
    out = np.zeros_like(t)
    for k in range(1, nh + 1):
        if odd and k % 2 == 0:
            continue
        if k * freq > SR * 0.45:
            break
        amp = 1.0 / k ** slope
        if bright:
            amp = amp * np.exp(-t * bright * (k - 1))
        out += amp * np.sin(2 * np.pi * k * freq * (1 + detune) * t + k * 0.7)
    return out


def _env(n: int, a: float = 0.005, r: float = 0.05, decay: float = 0.0) -> np.ndarray:
    t = np.arange(n) / SR
    e = np.minimum(1, t / max(a, 1e-4))
    if decay:
        e = e * np.exp(-t * decay)
    rr = min(n, int(SR * r))
    if rr > 0:
        e[-rr:] *= np.linspace(1, 0, rr)
    return e


# ---------------------------------------------------------------- instruments
def kick(d=0.45, punch=1.0):
    t = _t(d)
    f = 45 + 95 * np.exp(-t * 28)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * (6 / d))
    x[: int(SR * 0.003)] += 0.5 * punch
    return np.tanh(1.6 * x)


def k808(note: float, d=0.9, glide_to: float | None = None):
    t = _t(d)
    f0 = _f(note)
    f = f0 if glide_to is None else f0 + (_f(glide_to) - f0) * np.clip((t - d * 0.45) / (d * 0.4), 0, 1)
    f = f + 60 * np.exp(-t * 40)
    x = np.sin(2 * np.pi * np.cumsum(np.broadcast_to(f, t.shape)) / SR) * np.exp(-t * 2.2)
    return np.tanh(2.2 * x) * _env(len(t), 0.002, 0.05)


def snare(d=0.2, tone=185):
    t = _t(d)
    n = _band(np.random.default_rng(3).standard_normal(len(t)), 900, 7000) * np.exp(-t * 22)
    return 0.8 * n / (np.max(np.abs(n)) or 1) + 0.5 * np.sin(2 * np.pi * tone * t) * np.exp(-t * 30)


def clap(d=0.25):
    t = _t(d)
    rng = np.random.default_rng(5)
    n = _band(rng.standard_normal(len(t)), 800, 5000)
    e = np.zeros_like(t)
    for off in (0.0, 0.011, 0.022):
        e += np.where(t >= off, np.exp(-(t - off) * 120), 0)
    e += np.where(t >= 0.03, 0.6 * np.exp(-(t - 0.03) * 18), 0)
    x = n * e
    return x / (np.max(np.abs(x)) or 1)


def hat(d=0.06, open_=False):
    t = _t(0.25 if open_ else d)
    n = _band(np.random.default_rng(7).standard_normal(len(t)), 7000, 16000)
    x = n * np.exp(-t * (14 if open_ else 70))
    return x / (np.max(np.abs(x)) or 1)


def cowbell(note: float, d=0.28):
    t = _t(d)
    f = _f(note)
    x = np.sign(np.sin(2 * np.pi * f * t)) + 0.8 * np.sign(np.sin(2 * np.pi * f * 1.48 * t))
    x = _band(x, 500, 4500) * np.exp(-t * 11)
    return x / (np.max(np.abs(x)) or 1)


def snap(d=0.08):
    t = _t(d)
    n = _band(np.random.default_rng(11).standard_normal(len(t)), 1800, 6000) * np.exp(-t * 70)
    return n / (np.max(np.abs(n)) or 1) + 0.3 * np.sin(2 * np.pi * 1400 * t) * np.exp(-t * 90)


def shaker(d=0.09):
    t = _t(d)
    n = _band(np.random.default_rng(13).standard_normal(len(t)), 5000, 12000) * np.sin(np.pi * t / d) ** 2
    return n / (np.max(np.abs(n)) or 1)


def pluck(note: float, d=0.45, bright=14.0):
    x = _harm(_f(note), d, nh=14, slope=1.2, bright=bright)
    return x * _env(len(x), 0.002, 0.04, decay=5.5)


def piano(note: float, d=1.8):
    f = _f(note)
    t = _t(d)
    x = (np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) * np.exp(-t * 3)
         + 0.12 * np.sin(6 * np.pi * f * t) * np.exp(-t * 5) + 0.05 * np.sin(2 * np.pi * f * 4.02 * t) * np.exp(-t * 7))
    return x * _env(len(t), 0.004, 0.3, decay=1.9)


def epiano(note: float, d=1.2):
    f = _f(note)
    t = _t(d)
    x = np.sin(2 * np.pi * f * t + 0.6 * np.sin(2 * np.pi * f * t) * np.exp(-t * 4)) * (1 + 0.18 * np.sin(2 * np.pi * 4.5 * t))
    return x * _env(len(t), 0.006, 0.25, decay=1.6)


def tuba(note: float, d=0.22):
    x = _harm(_f(note), d, nh=8, slope=1.6, bright=6.0)
    return x * _env(len(x), 0.01, 0.05)


def pad(notes, d):
    t = _t(d)
    x = np.zeros_like(t)
    for n in notes:
        for det in (-0.004, 0.0, 0.004):
            x += _harm(_f(n), d, nh=6, slope=1.5, detune=det) / 3
    att = np.minimum(1, t / (d * 0.35))
    rel = np.minimum(1, (d - t) / (d * 0.3))
    return x * att * rel / max(1, len(notes))


def crackle(d):
    rng = np.random.default_rng(17)
    x = _band(rng.standard_normal(int(SR * d)), 1000, 9000) * 0.012
    pops = rng.random(int(SR * d)) < 6 / SR
    x[pops] += rng.uniform(-0.9, 0.9, pops.sum())
    return x


# ---------------------------------------------------------------- the beds
def _grid(bpm: float):
    beat = 60.0 / bpm
    return beat, beat * 4


def phonk():
    beat, bar = _grid(130)
    bars = 32
    m = Mix(bar * bars)
    mel = [73, 76, 78, 76, 73, 71, 73, 76, 78, 80, 78, 76, 73, 76, 71, 69]   # C# minor-ish cowbell riff
    for b in range(bars):
        for i in range(8):
            t = b * bar + i * beat / 2
            note = mel[(b % 2) * 8 + i]
            m.add(cowbell(note - 12), t, 0.32 if b >= 4 else 0.24, pan=0.25 if i % 2 else -0.25)
            m.add(hat(), t, 0.16 if b >= 4 else 0.08, pan=0.4)
        if b >= 4:
            for q in (0, 2.5):
                m.add(kick(), b * bar + q * beat, 0.9)
            for q in (1, 3):
                m.add(clap(), b * bar + q * beat, 0.55, pan=-0.1)
            root = [37, 37, 40, 35][(b // 2) % 4]
            m.add(k808(root, d=beat * 1.9), b * bar, 0.8)
            m.add(k808(root, d=beat * 1.4, glide_to=root + 5 if b % 4 == 3 else None), b * bar + 2.5 * beat, 0.7)
            if b % 4 == 3:
                for s in range(4):
                    m.add(hat(), b * bar + 3 * beat + s * beat / 4, 0.18, pan=0.4)
    return m.out(bar * bars), 4 * bar


def funny():
    beat, bar = _grid(124)
    bars = 32
    m = Mix(bar * bars)
    chords = [[65, 69, 72], [70, 74, 77], [72, 76, 79], [65, 69, 72]]       # F  Bb  C  F
    bass = [41, 46, 48, 41]
    mel = [72, 74, 76, 77, 76, 74, 72, 69, 70, 72, 74, 72, 70, 69, 67, 65]
    for b in range(bars):
        c = chords[b % 4]
        for q in range(4):
            m.add(tuba(bass[b % 4] + (0 if q % 2 == 0 else 7)), b * bar + q * beat, 0.55)
            if b >= 2:
                m.add(shaker(), b * bar + q * beat + beat / 2, 0.18, pan=0.5)
        for q in (1, 3):
            m.add(snap(), b * bar + q * beat, 0.3 if b >= 2 else 0.0, pan=-0.3)
        if b >= 2:
            for i in range(8):
                if (b + i) % 3 != 2:
                    m.add(pluck(mel[(b % 2) * 8 + i], d=0.35), b * bar + i * beat / 2, 0.42, pan=0.2)
        m.add(pluck(c[0] - 12, d=0.5) + pluck(c[1] - 12, d=0.5) + pluck(c[2] - 12, d=0.5), b * bar + beat, 0.18, pan=-0.2)
    return m.out(bar * bars), 2 * bar


def sneaky():
    beat, bar = _grid(96)
    bars = 24
    m = Mix(bar * bars)
    walk = [38, None, 41, None, 45, 43, None, 41, 38, None, 41, 43, None, 44, 45, None]
    for b in range(bars):
        for i in range(8):
            n = walk[(b % 2) * 8 + i]
            if n is not None:
                m.add(pluck(n, d=0.28, bright=10), b * bar + i * beat / 2, 0.7)
        for q in (1, 3):
            m.add(snap(), b * bar + q * beat, 0.45 if b >= 2 else 0.25, pan=0.3)
        if b >= 2 and b % 2 == 1:
            for k, n in enumerate([69, 70, 71, 72]):
                m.add(pluck(n, d=0.25, bright=18), b * bar + 2 * beat + k * beat / 2, 0.28, pan=-0.35)
        if b >= 4 and b % 4 == 0:
            m.add(pad([50, 53, 57], bar * 4), b * bar, 0.18)
    return m.out(bar * bars), 2 * bar


def smooth():
    beat, bar = _grid(92)
    bars = 24
    m = Mix(bar * bars)
    prog = [[62, 65, 69, 72, 76], [55, 59, 65, 69, 76], [60, 64, 67, 71, 74], [57, 61, 64, 67, 70]]   # Dm9 G13 Cmaj9 A7
    bass = [38, 43, 36, 45]
    for b in range(bars):
        ch = prog[b % 4]
        for q in (0, 2.5):
            x = sum(epiano(n, d=beat * 2.2) for n in ch) / len(ch)
            m.add(x, b * bar + q * beat, 0.5, pan=-0.15)
        if b >= 2:
            m.add(k808(bass[b % 4] + 12, d=beat * 1.8), b * bar, 0.55)
            m.add(kick(d=0.35, punch=0.4), b * bar, 0.6)
            m.add(kick(d=0.35, punch=0.4), b * bar + 2.75 * beat, 0.45)
            for q in (1, 3):
                m.add(snap(), b * bar + q * beat, 0.4, pan=0.25)
            for i in range(8):
                m.add(hat(), b * bar + i * beat / 2 + (0.04 if i % 2 else 0), 0.1, pan=0.45)
    return m.out(bar * bars), 2 * bar


def sad():
    beat, bar = _grid(72)
    bars = 18
    m = Mix(bar * bars)
    prog = [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]]     # Am F C G
    for b in range(bars):
        ch = prog[b % 4]
        arp = [ch[0], ch[1], ch[2], ch[1] + 12, ch[2], ch[1]]
        for i, n in enumerate(arp):
            m.add(piano(n, d=2.0), b * bar + i * (bar / 6), 0.38, pan=-0.2 + 0.08 * i)
        m.add(piano(ch[0] - 12, d=bar * 1.1), b * bar, 0.42)
        if b >= 4:
            m.add(pad([n + 12 for n in ch], bar), b * bar, 0.22, pan=0.2)
    return m.out(bar * bars), 4 * bar


def chill():
    beat, bar = _grid(84)
    bars = 22
    m = Mix(bar * bars)
    prog = [[65, 69, 72, 76], [64, 67, 71, 74], [62, 65, 69, 72], [60, 64, 67, 71]]   # Fmaj7 Em7 Dm7 Cmaj7
    m.add(crackle(bar * bars), 0, 0.12)
    for b in range(bars):
        ch = prog[b % 4]
        x = sum(epiano(n, d=bar * 0.95) for n in ch) / len(ch)
        m.add(x, b * bar, 0.55, pan=-0.1)
        m.add(epiano(ch[-1] + 12, d=beat), b * bar + 2.5 * beat, 0.18, pan=0.3)
        if b >= 2:
            m.add(_band(kick(d=0.4, punch=0.2), 30, 900), b * bar, 0.8)
            m.add(_band(kick(d=0.4, punch=0.2), 30, 900), b * bar + 2.5 * beat, 0.55)
            for q in (1, 3):
                m.add(_band(snare(), 200, 3500), b * bar + q * beat, 0.4)
            for i in range(8):
                m.add(hat(), b * bar + i * beat / 2 + (0.07 if i % 2 else 0), 0.08, pan=0.35)
    return m.out(bar * bars), 2 * bar


def suspense():
    beat, bar = _grid(90)
    bars = 22
    m = Mix(bar * bars)
    total = bar * bars
    t = _t(total)
    drone = (np.sin(2 * np.pi * _f(26) * t) + 0.6 * np.sin(2 * np.pi * _f(33) * t)) * (0.7 + 0.3 * np.sin(2 * np.pi * 0.11 * t))
    m.add(drone * np.minimum(1, t / 3), 0, 0.5)
    for b in range(bars):
        for q in range(4):
            tick = _band(np.random.default_rng(19).standard_normal(int(SR * 0.03)), 2500, 9000) * np.exp(-_t(0.03) * 150)
            m.add(tick / (np.max(np.abs(tick)) or 1), b * bar + q * beat, 0.22 if q % 2 == 0 else 0.15, pan=0.5 if q % 2 else -0.5)
        if b % 4 == 0 and b >= 4:
            m.add(kick(d=1.2, punch=0.6), b * bar, 0.9)
        if b >= 8:
            m.add(pad([74, 75], bar), b * bar, min(0.3, 0.12 + 0.015 * (b - 8)))
    return m.out(total), 4 * bar


BEDS = {"phonk": phonk, "funny": funny, "sneaky": sneaky, "smooth": smooth, "sad": sad, "chill": chill,
        "suspense": suspense}


def path(name: str) -> tuple[Path, float]:
    """The bed's WAV (made on first use) and where its drop is (seconds)."""
    fn = BEDS[name]
    p = OUT_DIR / f"bed_{name}_v{VERSION}.wav"
    meta = p.with_suffix(".drop")
    if not p.exists() or not meta.exists():
        np.random.seed(0)
        x, drop = fn()
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        tmp.replace(p)
        meta.write_text(f"{drop:.3f}", encoding="utf-8")
    return p, float(meta.read_text(encoding="utf-8") or 0)
