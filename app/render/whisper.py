"""Word-by-word transcription with faster-whisper (runs on CPU).

Caption language modes (Settings → Captions):
  hinglish  what the streamer says, written in English letters — Hindi/Marathi words romanized
            ("arre bhai, aapan masti wale"), English words as they are. Default.
  english   everything translated into English.
  original  each language in its own script (Hindi in Devanagari, etc.).

Audio is decoded by ffmpeg into raw 16 kHz samples and handed to Whisper as an array, so we don't
depend on faster-whisper's PyAV decoder (newer PyAV releases broke its open() call)."""
from __future__ import annotations

import os
import threading

import numpy as np

from .. import tools
from ..tools import Cancelled

# A short Hinglish example steers Whisper to write Hindi/Marathi speech in English letters.
HINGLISH_HINT = ("Haan bhai, chalo GTA khelte hain. Kya kar raha hai tu? Bahut maza aa raha hai yaar, let's go! "
                 "Arre bhai, ye dekho, kitni mast car hai. Aapan ata jaato.")
MODES = ("hinglish", "english", "original")

_models: dict[tuple, object] = {}
_lock = threading.Lock()


def available() -> bool:
    return tools.has_module("faster_whisper")


def _model(size: str, device: str):
    from faster_whisper import WhisperModel
    key = (size, device)
    if key not in _models:
        compute = "int8" if device == "cpu" else "float16"
        _models[key] = WhisperModel(size, device=device, compute_type=compute,
                                    cpu_threads=max(4, (os.cpu_count() or 8) - 2))
    return _models[key]


def _load_audio(media_path, cancel=None, start: float | None = None, duration: float | None = None) -> np.ndarray:
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error"]
    if start is not None:
        cmd += ["-ss", f"{max(0.0, start):.3f}"]
    cmd += ["-i", str(media_path)]
    if duration is not None:
        cmd += ["-t", f"{max(0.1, duration):.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    chunks = []
    with tools.stream_stdout(cmd, cancel) as proc:
        while True:
            b = proc.stdout.read(1 << 20)
            if not b:
                break
            chunks.append(b)
    data = b"".join(chunks)
    return np.frombuffer(data[: len(data) - len(data) % 4], dtype=np.float32).copy()


def _mode_args(mode: str, hint: str = "") -> dict:
    if mode == "english":
        return {"task": "translate"}
    if mode == "original":
        return {}
    words = (HINGLISH_HINT + " " + (hint or "")).strip()
    return {"language": "en", "hotwords": words[:400]}  # hinglish


def transcribe(media_path, size: str = "small", device: str = "cpu", mode: str = "hinglish",
               cancel=None, on_frac=None, duration: float | None = None,
               start: float | None = None, length: float | None = None, hint: str = "") -> dict:
    """Returns {"words": [[start, end, word]], "segments": [[start, end, text]], "language": str}.
    With start/length only that part of the file is transcribed (times stay relative to `start`).
    hint: words that are likely said (names, game terms) — helps Whisper spell them right."""
    audio = _load_audio(media_path, cancel, start, length)
    if audio.size < 1600:  # under 0.1 s of audio
        return {"words": [], "segments": [], "language": None}
    with _lock:  # one transcription at a time keeps memory use predictable
        model = _model(size, device)
        segments, info = model.transcribe(audio, word_timestamps=True, vad_filter=True, beam_size=3,
                                          condition_on_previous_text=False, **_mode_args(mode, hint))
        words, segs = [], []
        total = duration or length
        for seg in segments:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            seg_words = [[round(w.start, 3), round(w.end, 3), w.word.strip()] for w in (seg.words or []) if w.word.strip()]
            words.extend(seg_words)
            segs.append([round(seg.start, 3), round(seg.end, 3), seg.text.strip()])
            if on_frac and total:
                on_frac(min(1.0, seg.end / total))
        return {"words": words, "segments": segs, "language": getattr(info, "language", None)}
