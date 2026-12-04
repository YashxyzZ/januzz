"""Turn per-second signals into a hype curve, then into ranked clip windows.

Every signal is compared with the stream's own normal level ("robust z-score"):
0 = normal, 3 = very unusual, 6+ = extreme. Chat is shifted earlier because viewers
react a few seconds after something happens (stream delay + typing time).
"""
from __future__ import annotations

import math

import numpy as np

from .config import DEFAULT_WEIGHTS, SIGNAL_LABELS
from .signals import fit

CHAT_KEYS = ("chat_rate", "chat_users", "chat_emotion", "chat_paid")
GLOBAL_BASELINE = {"heatmap", "comments"}   # compared with the whole stream, not the last 10 minutes
Z_MIN, Z_MAX = -3.0, 8.0
# Rare events are already a strength (0..1 probability, or hits per second). A "compared with normal" score
# would turn every tiny blip into ×8, so they get a direct scale instead: value × factor, capped at 8.
EVENT_SCALE = {"laugh": 13.0, "scream": 13.0, "speech": 3.0}
PRENORM = {"voice", "excitement"}
PRENORM_GAIN = 2.4
SCALE_FLOOR = {"cam_action": 1.0, "motion": 1.0, "loudness": 0.8}
Z_CAP = {"cam_action": 3.5}   # a tiny, noisy webcam crop is a supporting clue, never the headline
# minimum "one step" per 10 s window: ~5 messages in 10 s is a real burst on a small channel, 12+ is big
CHAT_ABS = {"chat_rate": 1.5, "chat_users": 1.2, "chat_emotion": 1.2, "chat_paid": 0.6}
# The streamer's own reaction — what a reel is really about.
REACTION_KEYS = ("laugh", "scream", "excitement", "voice")


def smooth(x: np.ndarray, win: int) -> np.ndarray:
    if win <= 1 or len(x) == 0:
        return x.astype(np.float32)
    k = np.ones(int(win), np.float32) / float(win)
    return np.convolve(x, k, mode="same").astype(np.float32)


def robust_z(x: np.ndarray, mode: str = "rolling", win_s: int = 600, bin_s: int = 10) -> np.ndarray:
    x = np.asarray(x, np.float64)
    n = len(x)
    if n == 0:
        return x.astype(np.float32)
    spread_floor = max(1e-6, 0.05 * float(np.std(x)))
    if mode == "global" or n < 3 * bin_s:
        med = float(np.median(x))
        mad = max(float(np.median(np.abs(x - med))), spread_floor, 0.5 * float(np.std(x)) / 1.4826)
        return ((x - med) / (1.4826 * mad)).astype(np.float32)
    nb = int(math.ceil(n / bin_s))
    xb = np.pad(x, (0, nb * bin_s - n), mode="edge").reshape(nb, bin_s).mean(axis=1)
    w = max(3, int(win_s // bin_s) | 1)
    half = w // 2
    xp = np.pad(xb, (half, half), mode="reflect" if nb > half else "edge")
    win = np.lib.stride_tricks.sliding_window_view(xp, w)
    med_b = np.median(win, axis=1)
    mad_b = np.median(np.abs(win - med_b[:, None]), axis=1)
    gmad = float(np.median(np.abs(x - np.median(x))))
    mad_b = np.maximum(mad_b, max(spread_floor, 0.5 * gmad))
    med = np.repeat(med_b, bin_s)[:n]
    mad = np.repeat(mad_b, bin_s)[:n]
    return ((x - med) / (1.4826 * mad)).astype(np.float32)


def estimate_chat_lag(chat: np.ndarray, ref: np.ndarray, max_lag: int = 25) -> tuple[int, float]:
    """Find how many seconds chat trails the action (best match between chat bursts and loud moments)."""
    n = min(len(chat), len(ref))
    if n < 120:
        return 6, 0.0
    a, b = smooth(chat[:n], 3), smooth(ref[:n], 3)
    best_lag, best_r = 6, -1.0
    for lag in range(0, max_lag + 1):
        x, y = a[lag:], b[: n - lag]
        if np.std(x) < 1e-6 or np.std(y) < 1e-6:
            continue
        r = float(np.corrcoef(x, y)[0, 1])
        if r > best_r:
            best_lag, best_r = lag, r
    if best_r < 0.05:
        return 6, best_r
    return int(min(max(best_lag, 2), max_lag)), best_r


def _shift_earlier(x: np.ndarray, lag: int) -> np.ndarray:
    if lag <= 0:
        return x
    return np.concatenate([x[lag:], np.zeros(lag, x.dtype)])


def normalize(raw: dict[str, np.ndarray], duration: float) -> tuple[dict[str, np.ndarray], dict]:
    """raw per-second signals -> z-scored, chat-lag-aligned signals."""
    n = max(1, int(math.ceil(duration)))
    sig = {k: fit(v, n) for k, v in raw.items() if v is not None and k in DEFAULT_WEIGHTS}
    meta: dict = {"chat_lag": 0, "chat_lag_corr": None}
    if "chat_rate" in sig and float(sig["chat_rate"].sum()) > 0:
        ref = "voice" if "voice" in sig else ("loudness" if "loudness" in sig else None)  # chat answers HIM
        if ref:
            lag, r = estimate_chat_lag(robust_z(sig["chat_rate"]), robust_z(sig[ref]))
        else:
            lag, r = 6, None
        meta["chat_lag"], meta["chat_lag_corr"] = lag, r
        for k in CHAT_KEYS:
            if k in sig:
                sig[k] = _shift_earlier(sig[k], lag)
    zs = {}
    for k, v in sig.items():
        if float(np.max(v) - np.min(v)) < 1e-6:
            continue  # flat signal (e.g. no chat at all) — ignore it
        if k in EVENT_SCALE:
            zs[k] = np.clip(smooth(v, 2) * EVENT_SCALE[k], 0, Z_MAX).astype(np.float32)
            continue
        if k in PRENORM:      # already "compared with his own normal voice" in signals/voice.py
            # his normal talking = 0; his voice varies a lot, so even shouting is only ~1.5 there —
            # stretch the positive side so his top ~1% reads as a clear spike (~4)
            sv = smooth(v, 2)
            zs[k] = np.clip(np.where(sv > 0, sv * PRENORM_GAIN, sv), Z_MIN, Z_MAX).astype(np.float32)
            continue
        if k in CHAT_ABS:     # chat: bursts over 10 s, and on a small channel one message is not hype
            v10 = smooth(v, 10) * 10.0
            med = float(np.median(v10))
            sc = max(1.4826 * float(np.median(np.abs(v10 - med))), float(np.std(v10)), CHAT_ABS[k])
            zs[k] = np.clip((v10 - med) / sc, Z_MIN, Z_MAX).astype(np.float32)
            continue
        if k in SCALE_FLOOR:  # mostly-still signals (a static webcam): don't let tiny wiggles score ×8
            med = float(np.median(v))
            sc = max(1.4826 * float(np.median(np.abs(v - med))), SCALE_FLOOR[k] * float(np.std(v)), 1e-6)
            zs[k] = np.clip((v - med) / sc, Z_MIN, Z_CAP.get(k, Z_MAX)).astype(np.float32)
            continue
        zs[k] = np.clip(robust_z(v, "global" if k in GLOBAL_BASELINE else "rolling"), Z_MIN, Z_MAX).astype(np.float32)
    meta["available"] = sorted(zs)
    return zs, meta


def _boost(z: np.ndarray) -> np.ndarray:
    """Make spikes count: up to 1 stays as is, beyond that grows faster; quiet stays mildly negative.
    A single huge laugh or scream should beat a minute of 'slightly above normal' on everything."""
    z = np.asarray(z, np.float32)
    return np.where(z > 1.0, 1.0 + np.maximum(z - 1.0, 0.0) ** 1.35, np.maximum(z, -1.0)).astype(np.float32)


def hype_curve(zs: dict[str, np.ndarray], weights: dict) -> np.ndarray:
    keys = [k for k in zs if weights.get(k, 0) > 0]
    if not keys:
        n = len(next(iter(zs.values()))) if zs else 0
        return np.zeros(n, np.float32)
    total = sum(weights[k] for k in keys)
    h = sum(weights[k] * _boost(zs[k]) for k in keys) / total
    # the streamer's single strongest reaction on top (so one scream isn't averaged away)
    rk = [k for k in REACTION_KEYS if k in zs and weights.get(k, 0) > 0]
    if rk:
        peak = np.max(np.stack([_boost(zs[k]) for k in rk]), axis=0)
        h = h + 0.35 * np.maximum(peak - 1.0, 0.0)
        # surprise: he goes from calm to exploding (vs his level 10–40 s before)
        react = smooth(np.max(np.stack([zs[k] for k in rk]), axis=0), 3)
        n = len(react)
        past = np.full(n, np.nan, np.float32)
        for i in range(0, n, 5):
            lo, hi = max(0, i - 40), max(0, i - 10)
            if hi > lo:
                past[i:i + 5] = np.median(react[lo:hi])
        surprise = np.maximum(react - np.nan_to_num(past, nan=0.0) - 1.5, 0.0)
        h = h + 0.25 * surprise
    return smooth(h.astype(np.float32), 3)


def _peaks(curve: np.ndarray, k: int, min_gap: int, floor: float) -> list[int]:
    order = np.argsort(curve)[::-1]
    taken = np.zeros(len(curve), bool)
    out: list[int] = []
    for idx in order:
        if curve[idx] < floor or len(out) >= k:
            break
        lo, hi = max(0, idx - min_gap), min(len(curve), idx + min_gap + 1)
        if taken[lo:hi].any():
            continue
        taken[idx] = True
        out.append(int(idx))
    return out


def _snap(t: float, points: np.ndarray, lo: float, hi: float) -> float:
    if len(points) == 0:
        return t
    cand = points[(points >= t - lo) & (points <= t + hi)]
    if len(cand) == 0:
        return t
    return float(cand[np.argmin(np.abs(cand - t))])


def shape_window(p: int, hs: np.ndarray, duration: float, min_len: float, max_len: float, target: float,
                 seg_starts: np.ndarray, seg_ends: np.ndarray) -> tuple[float, float]:
    n = len(hs)
    # Reels must get to the point: a short lead-in (the trigger) before the peak, more room after it
    # for the reaction and the aftermath — not 20 s of build-up.
    thr = hs[p] * 0.4 if hs[p] > 0 else 0.0
    j = p
    while j > 0 and (p - j) < 0.45 * max_len and hs[j - 1] > thr:   # where the reaction starts rising
        j -= 1
    start = min(j - 4, p - 0.3 * target)
    end = p + 0.55 * target
    i = int(end)
    while i < n - 1 and (i - start) < max_len and hs[i] > thr:      # the reaction is still going
        i += 1
    end = max(end, i + 2)
    if end - start > max_len:
        start = max(start, end - max_len)
        start = min(start, p - 3)
        end = start + max_len
    if end - start < min_len:
        pad = (min_len - (end - start)) / 2
        start, end = start - pad, end + pad
    start = _snap(start, seg_starts, 4.0, 1.5)   # begin on the start of a sentence
    end = _snap(end, seg_ends, 1.5, 4.0)         # finish at the end of a sentence
    start, end = max(0.0, start), min(float(duration), end)
    if end - start < min_len:
        if start <= 0:
            end = min(float(duration), start + min_len)
        else:
            start = max(0.0, end - min_len)
    return round(start, 2), round(end, 2)


def signals_at(zs: dict[str, np.ndarray], t: int, radius: int = 3) -> dict[str, float]:
    out = {}
    for k, v in zs.items():
        lo, hi = max(0, t - radius), min(len(v), t + radius + 1)
        out[k] = round(float(v[lo:hi].max()), 2) if hi > lo else 0.0
    return out


def signal_score(sigs: dict[str, float], weights: dict) -> float:
    keys = [k for k in sigs if weights.get(k, 0) > 0]
    if not keys:
        return 0.0
    total = sum(weights[k] for k in keys)
    return sum(weights[k] * sigs[k] for k in keys) / total


def why_chips(sigs: dict[str, float], weights: dict, n: int = 4) -> list[str]:
    ranked = sorted(((weights.get(k, 0) * v, k, v) for k, v in sigs.items() if v >= 1.5), reverse=True)
    return [f"{SIGNAL_LABELS.get(k, k)} ×{v:.1f}" for _, k, v in ranked[:n]]


def find_moments(zs: dict[str, np.ndarray], weights: dict, duration: float, opts: dict,
                 seg_starts: np.ndarray, seg_ends: np.ndarray) -> tuple[list[dict], np.ndarray]:
    hs = hype_curve(zs, weights)
    if len(hs) == 0:
        return [], hs
    min_len = float(opts.get("min_len", 15))
    max_len = float(opts.get("max_len", 60))
    target = float(opts.get("target_len") or (min_len + max_len) / 2)
    want = int(opts.get("clips", 8))
    k = int(min(max(want * 3, 12), 80))
    gap = int(max(min_len * 0.8, 25))
    floor = max(float(np.quantile(hs, 0.80)), 0.3)
    peaks = _peaks(hs, k, gap, floor)
    if len(peaks) < want:  # quiet stream: relax the threshold
        peaks = _peaks(hs, k, gap, float(np.quantile(hs, 0.5)))
    moments: list[dict] = []
    for p in peaks:
        s, e = shape_window(p, hs, duration, min_len, max_len, target, seg_starts, seg_ends)
        if any(min(e, m["end"]) - max(s, m["start"]) > 0.35 * min(e - s, m["end"] - m["start"]) for m in moments):
            continue  # largely the same footage as a stronger moment
        sigs = signals_at(zs, p)
        moments.append({"peak": float(p), "start": s, "end": e, "hype": round(float(hs[p]), 3),
                        "signals": sigs, "why": why_chips(sigs, weights)})
    return moments, hs


def reaction_strength(sigs: dict) -> float:
    """0..1: how hard the streamer himself reacts (laughing, screaming, hyped voice, jumping on cam)."""
    vals = [sigs.get(k, 0.0) for k in REACTION_KEYS]
    top = max(vals) if vals else 0.0
    return max(0.0, min(1.0, (top - 0.5) / 4.5))


def final_score(m: dict, weights: dict) -> float:
    sigs = m.get("signals") or {}
    boosted = {k: float(_boost(np.array([v]))[0]) for k, v in sigs.items()}
    sig = signal_score(boosted, weights)
    sig100 = 100.0 * (1.0 - math.exp(-max(sig, 0.0) / 3.5))
    react = reaction_strength(sigs)
    sig100 = 0.72 * sig100 + 28.0 * react          # the streamer's own reaction weighs heavily
    nov = m.get("novelty")
    nov100 = 50.0 if nov is None else 100.0 * nov
    j = m.get("judge")
    if j:
        score = 0.45 * sig100 + 0.45 * float(min(100, max(0, j.get("virality", 50)))) + 0.10 * nov100
        if not j.get("keep", True):
            score *= 0.6
    else:
        score = 0.9 * sig100 + 0.1 * nov100
    # Romance/spicy and emotional moments get a lift — a big one only when he actually reacts to them
    # (a strip-club scene he ignores is not a viral reel; one he loses it over is).
    vibe = m.get("vibe")
    if vibe:
        strength = float(((m.get("vibes") or {}).get(vibe) or {}).get("strength", 0.5))
        score += strength * (6.0 + 16.0 * react)
    if m.get("feedback") == "up":
        score += 8
    elif m.get("feedback") == "down":
        score -= 25
    return round(max(0.0, min(100.0, score)), 1)


def story_bonus(moments: list[dict]) -> None:
    """Moments of one event share a story (render/story.py). A story with several highlights makes a better
    reel than one spike, so its best moment (the "lead", shown as the story's card) gets a small lift."""
    by_story: dict[str, list[dict]] = {}
    for m in moments:
        m.pop("story_bonus", None)
        sid = (m.get("story") or {}).get("id")
        if sid:
            by_story.setdefault(sid, []).append(m)
    for ms in by_story.values():
        ms.sort(key=lambda m: -(m.get("score") or 0.0))
        lead = ms[0]
        lead_score = max(1.0, float(lead.get("score") or 0.0))
        extra = sum(min(1.0, float(m.get("score") or 0.0) / lead_score) for m in ms[1:] if (m.get("score") or 0) >= 12)
        b = round(min(6.0, 3.0 * extra), 1)
        if b > 0:
            lead["story_bonus"] = b
            lead["score"] = round(min(100.0, float(lead.get("score") or 0.0) + b), 1)
        for m in ms:
            m["story"]["lead"] = lead["id"]
            m["in_story"] = None if m is lead else lead["id"]


def rank(moments: list[dict], weights: dict, hide_spoilers: bool = False) -> list[dict]:
    for m in moments:
        m["score"] = final_score(m, weights)
        m["hidden"] = bool(hide_spoilers and (m.get("judge") or {}).get("spoiler"))
    story_bonus(moments)
    moments.sort(key=lambda m: (m.get("hidden", False), -m["score"]))
    for i, m in enumerate(moments, 1):
        m["rank"] = i
    return moments
