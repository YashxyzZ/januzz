"""Two small audio models that run on the CPU (downloaded once into %USERPROFILE%\\Januzz\\models):

- YAMNet (Google, Apache-2.0): recognises 521 kinds of sound every 0.48 s — we use Laughter, Screaming,
  Shout, Yell, Gasp, Crying… so Januzz hears *reactions*, not just loudness.   (~16 MB)
- WeSpeaker ResNet34 (WeNet, CC-BY-4.0): a "voice fingerprint" for a few seconds of speech. Januzz uses it to
  tell the streamer's own voice apart from game characters talking in cutscenes.   (~27 MB)
"""
from __future__ import annotations

import csv
import threading
from pathlib import Path

import numpy as np
import requests

from ..config import HOME

MODEL_DIR = HOME / "models"
FILES = {
    "yamnet.onnx": "https://huggingface.co/zeropointnine/yamnet-onnx/resolve/main/yamnet.onnx",
    "yamnet_class_map.csv": "https://huggingface.co/zeropointnine/yamnet-onnx/resolve/main/yamnet_class_map.csv",
    "wespeaker_resnet34_LM.onnx": "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx",
}
REACTIONS = {
    "laugh": ["Laughter", "Belly laugh", "Giggle", "Chuckle, chortle", "Snicker"],
    "scream": ["Screaming", "Shout", "Yell", "Whoop", "Bellow", "Gasp"],
}

_lock = threading.Lock()
_sessions: dict = {}


class AudioModelError(RuntimeError):
    pass


def _file(name: str) -> Path:
    p = MODEL_DIR / name
    if p.exists() and p.stat().st_size > 1000:
        return p
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".part")
    try:
        with requests.get(FILES[name], stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
    except requests.RequestException as e:
        tmp.unlink(missing_ok=True)
        raise AudioModelError(f"Couldn't download {name}: {e}") from e
    tmp.replace(p)
    return p


def _session(name: str):
    with _lock:
        if name not in _sessions:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = 4
            so.log_severity_level = 3
            _sessions[name] = ort.InferenceSession(str(_file(name)), so, providers=["CPUExecutionProvider"])
        return _sessions[name]


# --------------------------------------------------------------------------- YAMNet: what kind of sound

_class_idx: dict[str, list[int]] | None = None


def reaction_classes() -> dict[str, list[int]]:
    global _class_idx
    if _class_idx is None:
        rows = list(csv.reader(open(_file("yamnet_class_map.csv"), encoding="utf-8")))[1:]
        names = [r[2] for r in rows]
        _class_idx = {k: [names.index(n) for n in v if n in names] for k, v in REACTIONS.items()}
    return _class_idx


def sound_scores(wav16k: np.ndarray) -> np.ndarray:
    """[frames, 521] class scores, one frame every 0.48 s."""
    if len(wav16k) < 16000:
        wav16k = np.pad(wav16k, (0, 16000 - len(wav16k)))
    return _session("yamnet.onnx").run(None, {"waveform": wav16k.astype(np.float32)})[0]


# --------------------------------------------------------------------------- WeSpeaker: whose voice

_mel: np.ndarray | None = None


def _mel_banks(n_mels=80, n_fft=512, sr=16000, low=20.0, high=8000.0) -> np.ndarray:
    """Kaldi-style triangular mel filterbank (the features the speaker model was trained on)."""
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(low), mel(high)
    centers = np.linspace(lo, hi, n_mels + 2)
    bins = mel(np.arange(n_fft // 2) * sr / n_fft)
    banks = np.zeros((n_mels, n_fft // 2), np.float32)
    for m in range(n_mels):
        l, c, r = centers[m], centers[m + 1], centers[m + 2]
        up = (bins - l) / (c - l)
        down = (r - bins) / (r - c)
        banks[m] = np.maximum(0.0, np.minimum(up, down))
    return banks


def fbank(wav16k: np.ndarray) -> np.ndarray:
    """80-dim log-mel features, 25 ms frames every 10 ms, with mean normalisation (CMN)."""
    global _mel
    if _mel is None:
        _mel = _mel_banks()
    x = wav16k.astype(np.float32) * 32768.0
    n = 1 + (len(x) - 400) // 160
    if n < 10:
        return np.zeros((0, 80), np.float32)
    fr = np.lib.stride_tricks.sliding_window_view(x, 400)[::160][:n].copy()
    fr -= fr.mean(axis=1, keepdims=True)
    fr[:, 1:] -= 0.97 * fr[:, :-1].copy()
    fr[:, 0] *= 0.03
    fr *= np.hamming(400).astype(np.float32)
    p = np.abs(np.fft.rfft(fr, 512, axis=1)) ** 2
    f = np.log(np.maximum(p[:, :256] @ _mel.T, 1.1920929e-07))
    return (f - f.mean(axis=0, keepdims=True)).astype(np.float32)


def voice_print(wav16k: np.ndarray) -> np.ndarray | None:
    """Unit-length 256-d voice fingerprint for ~1.5–4 s of speech."""
    f = fbank(wav16k)
    if len(f) < 80:
        return None
    s = _session("wespeaker_resnet34_LM.onnx")
    e = s.run(None, {s.get_inputs()[0].name: f[None]})[0][0]
    return e / (np.linalg.norm(e) + 1e-9)


def find_main_voice(prints: np.ndarray, thr: float = 0.42) -> tuple[np.ndarray, np.ndarray]:
    """Which fingerprints belong to the person who talks the most (the streamer)?
    Game characters are many different voices that come and go; the streamer is one voice that keeps
    coming back. Start from the print with the most look-alikes, then refine the centre a few times.
    Returns (similarity to the streamer for every print, the streamer's centre)."""
    if len(prints) == 0:
        return np.zeros(0, np.float32), np.zeros(256, np.float32)
    S = prints @ prints.T
    seed = int(np.argmax((S > thr).sum(axis=1)))
    centre = prints[seed]
    for _ in range(4):
        sim = prints @ centre
        members = prints[sim > thr]
        if len(members) < 3:
            break
        centre = members.mean(axis=0)
        centre /= np.linalg.norm(centre) + 1e-9
    return (prints @ centre).astype(np.float32), centre.astype(np.float32)
