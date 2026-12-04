"""The streamer's own reactions, separated from the game.

A clip goes viral because of the *streamer*: him shouting, laughing, hyping, raging. Overall loudness can't
tell that apart from an explosion, and plain voice detection can't tell him apart from a GTA character
talking in a cutscene. So, in one pass over the audio (5-minute blocks, low memory):

1. Silero voice detector: which seconds contain speech.
2. Voice fingerprints (WeSpeaker): which of that speech is HIM. The streamer is the one voice that keeps
   coming back all stream; game characters are many voices that come and go.
3. His voice band loudness, pitch and strain, compared with his own normal voice: how LOUD and how EXCITED.
4. YAMNet sound recognition: laughing, screaming/shouting/yelling/gasping. These only count when he is the
   one active around that moment, so an NPC screaming in a cutscene doesn't count.

Roughly 1–1.5 minutes per hour of stream on a laptop CPU.
"""
from __future__ import annotations

import math

import numpy as np

from .. import tools
from . import fit

RATE = 16000
FRAME = 640            # 40 ms analysis frames
HOP = 320              # every 20 ms → 50 frames per second
NFFT = 1280            # 2×FRAME: the autocorrelation from this FFT has no wrap-around
BLOCK_S = 300          # decode + analyse 5 minutes at a time
F0_MIN, F0_MAX = 70.0, 500.0
PRINT_LEN = int(1.6 * RATE)      # voice-fingerprint window
PRINT_STEP = int(3.0 * RATE)     # one fingerprint every 3 s of speech
YAM_HOP = 0.48                   # YAMNet frame step (s)
STREAMER_SIM = 0.42              # similarity to his voice print above which it's him
GAME_SIM = 0.25                  # below this it's clearly someone else (a game character)


def _block_features(a: np.ndarray, off: int, n: int, out: dict, vad_opts, models: dict, log) -> None:
    """Fill per-second features for one block of audio that starts at second `off`."""
    from faster_whisper import vad
    if len(a) < FRAME * 2:
        return
    segs = vad.get_speech_timestamps(a, vad_opts)
    mask = np.zeros(len(a), bool)
    for seg in segs:
        mask[seg["start"]:seg["end"]] = True

    # --- what kind of sound (laugh / scream …), every 0.48 s
    if models.get("yamnet"):
        try:
            from . import audio_models as am
            sc = am.sound_scores(a)
            idx = am.reaction_classes()
            for k, cols in idx.items():
                v = sc[:, cols].max(axis=1)
                secs = np.minimum(off + (np.arange(len(v)) * YAM_HOP + 0.48).astype(int), n - 1)
                np.maximum.at(out[k], secs, v.astype(np.float32))
        except Exception as e:      # model missing / download blocked: keep going without it
            models["yamnet"] = False
            log(f"Sound recognition (laugh/scream) skipped: {str(e)[:160]}")

    # --- voice fingerprints of the speech in this block
    if models.get("speaker"):
        try:
            from . import audio_models as am
            starts = [s for seg in segs for s in range(seg["start"], seg["end"] - PRINT_LEN + 1, PRINT_STEP)]
            sess = am._session("wespeaker_resnet34_LM.onnx")
            name = sess.get_inputs()[0].name
            for i in range(0, len(starts), 16):
                batch = starts[i:i + 16]
                feats = np.stack([am.fbank(a[s:s + PRINT_LEN]) for s in batch])
                e = sess.run(None, {name: feats})[0]
                e /= np.linalg.norm(e, axis=1, keepdims=True) + 1e-9
                out["prints"].append(e.astype(np.float32))
                out["print_t"].extend(off + s / RATE for s in batch)
        except Exception as e:
            models["speaker"] = False
            log(f"Streamer-voice recognition skipped: {str(e)[:160]}")

    # --- loudness / pitch / strain of the speech
    idx = np.arange(0, len(a) - FRAME, HOP)
    centers = idx + FRAME // 2
    spoken = mask[centers]
    secs = off + centers // RATE
    np.add.at(out["speech"], np.minimum(secs, n - 1), spoken.astype(np.float32) / (RATE / HOP))
    if not spoken.any():
        return
    sel = idx[spoken]
    ssec = np.minimum(secs[spoken], n - 1)
    win = np.hanning(FRAME).astype(np.float32)
    freqs = np.fft.rfftfreq(NFFT, 1.0 / RATE)
    band = (freqs >= 250) & (freqs <= 3500)
    low = (freqs >= 250) & (freqs < 1000)
    high = (freqs >= 2000) & (freqs <= 5000)
    lag_lo, lag_hi = int(RATE / F0_MAX), int(RATE / F0_MIN)
    db = np.empty(len(sel), np.float32)
    bright = np.empty(len(sel), np.float32)
    f0 = np.full(len(sel), np.nan, np.float32)
    for c in range(0, len(sel), 4000):                       # chunks keep the FFT memory small
        X = a[sel[c:c + 4000, None] + np.arange(FRAME)] * win
        P = np.abs(np.fft.rfft(X, NFFT, axis=1)) ** 2
        db[c:c + 4000] = 10.0 * np.log10(P[:, band].sum(axis=1) + 1e-10)
        bright[c:c + 4000] = np.log10((P[:, high].sum(axis=1) + 1e-10) / (P[:, low].sum(axis=1) + 1e-10))
        ac = np.fft.irfft(P, NFFT, axis=1)[:, :lag_hi + 1]   # autocorrelation → pitch
        r0 = ac[:, 0] + 1e-9
        seg = ac[:, lag_lo:lag_hi + 1]
        best = seg.argmax(axis=1)
        strength = seg[np.arange(len(seg)), best] / r0
        f0[c:c + 4000] = np.where(strength > 0.45, RATE / (best + lag_lo), np.nan)
    for s in np.unique(ssec):
        m = ssec == s
        out["db"][s] = float(np.percentile(db[m], 90))       # his loudest syllables in that second
        out["bright"][s] = float(np.median(bright[m]))
        v = f0[m]
        v = v[~np.isnan(v)]
        if len(v) >= 3:
            out["f0"][s] = float(np.median(v))


def _rz(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Robust z-score of x against the values in ref (his normal voice)."""
    if len(ref) < 10:
        return np.zeros_like(x)
    med = float(np.median(ref))
    mad = float(np.median(np.abs(ref - med))) * 1.4826 or float(np.std(ref)) or 1.0
    return (x - med) / max(mad, 1e-6)


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    if r <= 0 or not mask.any():
        return mask.copy()
    k = np.ones(2 * r + 1, np.float32)
    return np.convolve(mask.astype(np.float32), k, mode="same") > 0


def analyze(path, duration: float, cancel=None, on_frac=None, log=None, use_models: bool = True) -> dict[str, np.ndarray]:
    """Per-second streamer signals:
       voice       how loud HE is talking (voice band, only while he speaks)
       excitement  louder + higher + more strained than his normal voice
       laugh       he (or someone right next to his talking) is laughing   0..1
       scream      screaming / shouting / yelling / gasping around his talk 0..1
       streamer    1 where he is talking, 0 elsewhere  (used to ignore game dialogue in captions)
       speech_frac share of each second with any speech (0..1)
    plus 'info' with a few numbers for the job log."""
    from faster_whisper import vad
    log = log or (lambda *_: None)
    n = max(1, int(math.ceil(duration)))
    out = {"speech": np.zeros(n, np.float32), "db": np.full(n, np.nan, np.float32),
           "f0": np.full(n, np.nan, np.float32), "bright": np.full(n, np.nan, np.float32),
           "laugh": np.zeros(n, np.float32), "scream": np.zeros(n, np.float32), "prints": [], "print_t": []}
    models = {"yamnet": use_models, "speaker": use_models}
    if use_models:
        try:
            from . import audio_models as am
            am._session("yamnet.onnx"); am.reaction_classes()
        except Exception as e:
            models["yamnet"] = False
            log(f"Sound recognition (laugh/scream) unavailable: {str(e)[:160]}")
        try:
            from . import audio_models as am
            am._session("wespeaker_resnet34_LM.onnx")
        except Exception as e:
            models["speaker"] = False
            log(f"Streamer-voice recognition unavailable: {str(e)[:160]}")
    opts = vad.VadOptions(threshold=0.5, min_speech_duration_ms=150, min_silence_duration_ms=250, speech_pad_ms=60)
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(path), "-vn",
           "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    block_bytes = RATE * 2 * BLOCK_S
    buf, off = b"", 0
    with tools.stream_stdout(cmd, cancel) as proc:
        while True:
            chunk = proc.stdout.read(block_bytes - len(buf))
            if chunk:
                buf += chunk
            if len(buf) >= block_bytes or (not chunk and len(buf) >= 2):
                usable = len(buf) - len(buf) % 2
                a = np.frombuffer(buf[:usable], np.int16).astype(np.float32) / 32768.0
                if off < n:
                    _block_features(a, off, n, out, opts, models, log)
                off += len(a) // RATE
                buf = b""
                if on_frac:
                    on_frac(min(1.0, off / n))
            if cancel is not None and cancel.is_set():
                raise tools.Cancelled()
            if not chunk:
                break

    speech = np.clip(out["speech"], 0, 1)
    talking = (speech >= 0.2) & ~np.isnan(out["db"])
    info = {"talking": float(talking.mean())}
    res = {"speech_frac": speech}

    # ---- who is talking: him, or a game character?
    his = talking.copy()
    game = np.zeros(n, bool)
    if out["prints"]:
        from . import audio_models as am
        P = np.concatenate(out["prints"])
        sim, _ = am.find_main_voice(P, STREAMER_SIM)
        spk = np.full(n, np.nan, np.float32)
        for t, s in zip(out["print_t"], sim):
            a0, b0 = int(t), min(n, int(t + PRINT_LEN / RATE) + 1)
            cur = spk[a0:b0]
            spk[a0:b0] = np.where(np.isnan(cur), s, np.maximum(cur, s))
        known = ~np.isnan(spk)
        # seconds with speech but no fingerprint (short words): take the nearest fingerprint within 3 s
        if known.any():
            ki = np.where(known)[0]
            for i in np.where(talking & ~known)[0]:
                j = ki[np.argmin(np.abs(ki - i))]
                if abs(j - i) <= 3:
                    spk[i] = spk[j]
        his = talking & (np.nan_to_num(spk, nan=STREAMER_SIM) >= STREAMER_SIM)
        game = talking & (np.nan_to_num(spk, nan=1.0) < GAME_SIM)
        info.update(prints=int(len(P)), his=float(his.mean()), game=float(game.mean()))
    res["streamer"] = his.astype(np.float32)
    res["game"] = game.astype(np.float32)     # a game character talking (the story cut uses both)

    # ---- laugh / scream count only around HIS activity (not an NPC screaming in a cutscene)
    near_him = _dilate(his, 3) & ~(game & ~_dilate(his, 1))
    for k in ("laugh", "scream"):
        v = out[k] * near_him
        if float(v.max()) > 0.05:
            res[k] = v.astype(np.float32)
    info["sounds"] = bool(models.get("yamnet"))
    info["laughs"] = int(((res.get("laugh", np.zeros(n)) > 0.3)).sum())
    info["screams"] = int(((res.get("scream", np.zeros(n)) > 0.3)).sum())

    if his.sum() < 20:          # (almost) no streamer voice found — leave voice signals out
        res["info"] = info
        return {k: (fit(v, n) if isinstance(v, np.ndarray) else v) for k, v in res.items()}
    db = out["db"]
    floor = float(np.percentile(db[his], 5))
    zl = np.clip(_rz(np.nan_to_num(db, nan=floor), db[his]), -2, 6)
    # already measured against HIS normal talking (0 = his usual voice, 3+ = clearly shouting);
    # silence / game voices = -1 so they never look like a reaction
    res["voice"] = np.where(his, zl, -1.0).astype(np.float32)
    f0 = out["f0"]
    has_f0 = his & ~np.isnan(f0)
    if has_f0.sum() >= 10:
        med = np.nanmedian(f0[has_f0])
        semis = 12.0 * np.log2(np.where(np.isnan(f0), med, f0) / med)
        zp = np.clip(_rz(semis, semis[has_f0]), -2, 6)
    else:
        zp = np.zeros(n, np.float32)
    br = out["bright"]
    zb = np.clip(_rz(np.nan_to_num(br, nan=float(np.nanmedian(br[his]))), br[his]), -2, 6)
    excite = 0.45 * zl + 0.35 * zp + 0.20 * zb
    res["excitement"] = np.where(his, excite * np.sqrt(speech), -1.0).astype(np.float32)
    res["info"] = info
    return {k: (fit(v, n) if isinstance(v, np.ndarray) else v) for k, v in res.items()}
