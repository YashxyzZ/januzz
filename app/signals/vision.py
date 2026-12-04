"""Free, local "what's on screen" check for romance/spicy and emotional scenes (CLIP, runs on the CPU).

CLIP compares a frame with short descriptions ("two people kissing", "a person crying", "a car driving on a
road in a video game"…) and says which fits best. We describe plenty of ordinary game scenes too, so a
normal driving or shooting frame lands there instead of being called romantic.

The model (~154 MB, quantized ONNX) downloads once into %USERPROFILE%\\Januzz\\models\\clip and is reused.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from pathlib import Path

import numpy as np
import requests

from .. import tools
from ..config import HOME
from . import fit

REPO = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/"
FILES = {"vision.onnx": "onnx/vision_model_quantized.onnx", "text.onnx": "onnx/text_model_quantized.onnx",
         "tokenizer.json": "tokenizer.json"}
MODEL_DIR = HOME / "models" / "clip"
SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)

ROMANCE = ["two people kissing", "a couple kissing passionately", "a romantic couple hugging closely",
           "a woman in a bikini", "a sexy woman in lingerie", "a woman dancing on a pole in a strip club",
           "a stripper giving a lap dance", "a man and a woman in bed together", "a flirty romantic date",
           "a sexy woman posing seductively"]
EMOTIONAL = ["a person crying", "a sad emotional scene", "a funeral with mourners", "a heartbroken man",
             "an emotional reunion hug"]
NEUTRAL = ["a car driving on a road", "a sports car in a city", "a gunfight", "a police chase", "an explosion",
           "a man running down a street", "a man walking in a city", "a city street at night", "a beach with palm trees",
           "a motorcycle ride", "a helicopter flying over a city", "a game menu", "a loading screen", "a map screen",
           "a phone screen in a game", "a character customization screen", "a shop interior", "a dark room",
           "a desert landscape", "a boss fight with a monster", "a sword fight", "a platformer level",
           "a man talking", "a crowd of people", "a building interior", "a gas station", "a boat on the water",
           "a black screen", "a pixel art game", "a chat overlay on a stream",
           # just-chatting / webcam shots and look-alikes of romance scenes, so they don't count as romance
           "a young man sitting in a gaming chair", "a young man talking to his webcam", "a man laughing",
           "a man with his hands on his head", "a man wearing sunglasses", "a bar with neon lights",
           "a nightclub with people standing", "a living room", "two men talking", "a woman walking",
           "a woman talking to a man", "a kitchen", "a bedroom with nobody in it"]
TEMPLATE = "a video game screenshot of {}"


class VisionError(RuntimeError):
    pass


_lock = threading.Lock()
_state: dict = {}


def _download() -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name, remote in FILES.items():
        p = MODEL_DIR / name
        if p.exists() and p.stat().st_size > 1000:
            continue
        tmp = p.with_suffix(p.suffix + ".part")
        try:
            with requests.get(REPO + remote, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        except requests.RequestException as e:
            tmp.unlink(missing_ok=True)
            raise VisionError(f"Couldn't download the screen-check model ({name}): {e}") from e
        tmp.replace(p)


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
        return True
    except ImportError:
        return False


def _load():
    with _lock:
        if _state.get("ready"):
            return _state
        _download()
        import onnxruntime as ort
        from tokenizers import Tokenizer
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        vis = ort.InferenceSession(str(MODEL_DIR / "vision.onnx"), so, providers=["CPUExecutionProvider"])
        txt = ort.InferenceSession(str(MODEL_DIR / "text.onnx"), so, providers=["CPUExecutionProvider"])
        tok = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
        prompts = ROMANCE + EMOTIONAL + NEUTRAL
        key = hashlib.sha1("|".join(prompts).encode()).hexdigest()[:12]
        cache = MODEL_DIR / f"prompts_{key}.npy"
        if cache.exists():
            temb = np.load(cache)
        else:
            rows = []
            in_name = [i.name for i in txt.get_inputs()]
            for ptxt in prompts:
                ids = np.array([tok.encode(TEMPLATE.format(ptxt)).ids], np.int64)
                feed = {"input_ids": ids}
                if "attention_mask" in in_name:
                    feed["attention_mask"] = np.ones_like(ids)
                outs = dict(zip([o.name for o in txt.get_outputs()], txt.run(None, feed)))
                rows.append(outs.get("text_embeds", next(iter(outs.values())))[0])
            temb = np.stack(rows).astype(np.float32)
            temb /= np.linalg.norm(temb, axis=1, keepdims=True)
            np.save(cache, temb)
        _state.update(ready=True, vis=vis, temb=temb, n_rom=len(ROMANCE), n_emo=len(EMOTIONAL),
                      vis_in=vis.get_inputs()[0].name, vis_out=[o.name for o in vis.get_outputs()])
        return _state


def _prep(rgb: np.ndarray) -> np.ndarray:
    """HxWx3 uint8 → CLIP input: shortest side 224 (bicubic), center crop, normalize."""
    import cv2
    h, w = rgb.shape[:2]
    s = SIZE / min(h, w)
    img = cv2.resize(rgb, (max(SIZE, round(w * s)), max(SIZE, round(h * s))), interpolation=cv2.INTER_CUBIC)
    h, w = img.shape[:2]
    y, x = (h - SIZE) // 2, (w - SIZE) // 2
    img = img[y:y + SIZE, x:x + SIZE].astype(np.float32) / 255.0
    return ((img - MEAN) / STD).transpose(2, 0, 1)


def score_frames(frames: list[np.ndarray]) -> np.ndarray:
    """For each RGB frame: [romance, emotional] probability (0..1)."""
    if not frames:
        return np.zeros((0, 2), np.float32)
    st = _load()
    out = []
    for c in range(0, len(frames), 16):
        batch = np.stack([_prep(f) for f in frames[c:c + 16]]).astype(np.float32)
        res = dict(zip(st["vis_out"], st["vis"].run(None, {st["vis_in"]: batch})))
        emb = res.get("image_embeds", next(iter(res.values())))
        emb = emb / np.linalg.norm(emb, axis=1, keepdims=True)
        logits = 100.0 * emb @ st["temb"].T
        p = np.exp(logits - logits.max(axis=1, keepdims=True))
        p /= p.sum(axis=1, keepdims=True)
        r, e = st["n_rom"], st["n_emo"]
        out.append(np.stack([p[:, :r].sum(axis=1), p[:, r:r + e].sum(axis=1)], axis=1))
    return np.concatenate(out).astype(np.float32)


def _frames_from(path_or_url: str, start: float, length: float, every: float, width: int,
                 headers: list[str] | None = None, cancel=None) -> list[tuple[float, np.ndarray]]:
    """Decode one frame every `every` seconds from [start, start+length] as RGB arrays."""
    h = int(round(width * 9 / 16 / 2) * 2)
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", *(headers or []),
           "-ss", f"{max(0.0, start):.3f}", "-i", str(path_or_url)]
    if length > 0:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-an", "-sn", "-vf", f"fps=1/{every:g},scale={width}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{h}:(ow-iw)/2:(oh-ih)/2", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    fsz = width * h * 3
    frames, rest, i = [], b"", 0
    with tools.stream_stdout(cmd, cancel) as proc:
        while True:
            data = proc.stdout.read(fsz * 16)
            if not data:
                break
            data = rest + data
            k = len(data) // fsz
            rest = data[k * fsz:]
            for j in range(k):
                frames.append((start + (i + 0.5) * every, np.frombuffer(data[j * fsz:(j + 1) * fsz], np.uint8).reshape(h, width, 3)))
                i += 1
    return frames


def scan(proxy_path, duration: float, every: float = 4.0, cancel=None, on_frac=None) -> dict[str, np.ndarray]:
    """Whole-stream pass over the small analysis copy: per-second romance / emotional likelihood (0..1).
    Low resolution, so it only *nominates* scenes; check_windows() looks again in better quality."""
    frames = _frames_from(str(proxy_path), 0.0, 0.0, every, 256, cancel=cancel)
    n = max(1, int(math.ceil(duration)))
    rom, emo = np.zeros(n, np.float32), np.zeros(n, np.float32)
    for c in range(0, len(frames), 64):
        if cancel is not None and cancel.is_set():
            raise tools.Cancelled()
        part = frames[c:c + 64]
        sc = score_frames([f for _, f in part])
        for (t, _), (r, e) in zip(part, sc):
            lo, hi = int(max(0, t - every / 2)), int(min(n, t + every / 2 + 1))
            rom[lo:hi] = np.maximum(rom[lo:hi], r)
            emo[lo:hi] = np.maximum(emo[lo:hi], e)
        if on_frac:
            on_frac(min(1.0, (c + len(part)) / max(1, len(frames))))
    return {"scene_romance": fit(rom, n), "scene_emotional": fit(emo, n)}


def check_window(source: str, start: float, end: float, headers: list[str] | None = None, every: float = 3.0,
                 cancel=None) -> dict:
    """Look at sharper frames (360p, one every ~3 s) of one moment: romance / emotional likelihood in it.
    A spicy scene can last only a few seconds, so the best frame counts — as long as another frame in the
    moment also leans that way (one odd frame alone doesn't decide)."""
    length = max(1.0, end - start)
    step = max(every, length / 16)
    got = _frames_from(source, start, length, step, 384, headers=headers, cancel=cancel)
    if not got:
        return {"romance": 0.0, "emotional": 0.0, "frames": 0}
    sc = score_frames([f for _, f in got])

    def pick(col):
        a = np.sort(sc[:, col])[::-1]
        if len(a) == 1:
            return float(a[0])
        return float(a[0]) if a[1] >= 0.3 else float(a[1])

    return {"romance": round(pick(0), 3), "emotional": round(pick(1), 3), "frames": len(got)}
