"""Story cut — the whole story in one reel (30–60 s), automatically.

A reel that shows one loud second and then nothing loses people. Reels that get watched to the end are tiny
stories: where are we → what's about to happen → the big moment → how he reacts → a closing beat. On stream
that story is spread over 1–5 minutes with lots of nothing in between. So:

1. group()  Moments that belong to one event (one strip-club visit, one boss fight: windows ≤ 60 s apart,
            ≤ 5 min in total) share one STORY range, plus ~35 s before it for the setup.
2. beats()  The story range is cut into beats: each of his sentences, each game line, each burst of action.
            Built from the analysis data (voice detector + his voice fingerprint + captions) — no
            transcription needed, so the plan is instant and identical in the editor and in the render.
3. plan()   Keeps the beats that carry the story: every big reaction WITH what caused it and what he says
            right after, a setup line at the start, a closing line, then the best of the rest until the reel
            has the right length (auto 25–58 s, or 30/45/60/90 s). Never cuts mid-sentence.
The renderer then adds the reel grammar: cold-open hook, "⏩ 2 MIN LATER" labels on big time skips, and
sound hits + flash + emoji on the beats that matter (render/sfx.py, render/compose.py).
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import Path

import numpy as np

from .. import fusion, store
from ..config import get_settings, load_gamepack
from ..signals import transcript as trmod
from ..signals.translit import latin

VERSION = 1
LINK_GAP = 60.0          # moments closer than this belong to the same event
MAX_SPAN = 300.0         # one story covers at most 5 minutes of stream
LEAD = 35.0              # context before the first moment: where are we, what's he about to do
TAIL = 12.0              # aftermath after the last moment
AUTO_MIN, AUTO_MAX = 25.0, 58.0
LENGTHS = (30, 45, 60, 90)
MAX_BEAT = 7.0           # longer speech is split so the plan can keep just the good part
MERGE_GAP = 1.0          # kept beats closer than this play straight through (no jump cut)
BORING = 0.35            # beats worth less than this are never kept unless you ask for them
ROLE_LABEL = {"setup": "Setup", "build": "Build-up", "trigger": "What happened", "peak": "Big moment",
              "reaction": "His reaction", "ending": "Ending", "extra": "Good part", "manual": "You kept this"}
QUESTION = re.compile(r"\?|(?<![a-z])(kya|kyu|kyun|kaise|kaun|kahan|kidhar|what|why|how|where|who|is it|"
                      r"should|guys|dekho|chalo|let'?s|ab|abhi)(?![a-z])")
# Words only the streamer says (game characters speak English): a line with these — or written in Hindi
# script by YouTube's captions — is HIM, even when his voice fingerprint wasn't sure.
HIS_WORDS = re.compile(r"(?<![a-z])(bhai|bhaiya|yaar|yar|guys|gais|chat|arre|are yaar|kya|kyu|nahi|nahin|haan|"
                       r"chalo|dekho|matlab|accha|acha|bas|abhi|mujhe|hum|apan|aapan|kar raha|ho gaya|padega)(?![a-z])")
LAUGH_TEXT = re.compile(r"\[laughter\]|\[laughs?\]|haha|hehe|😂")
_DEVA = re.compile("[ऀ-ॿ]")

_vad_cache: dict[tuple, list] = {}
_vad_lock = threading.Lock()


# ----------------------------------------------------------------------------- 1) group moments into stories

def group(moments: list[dict], duration: float) -> list[dict]:
    """Give every moment m["story"] = {id, start, end, members, lead}. Moments of one event share it.
    Returns the stories (one dict each, also referenced from the moments)."""
    ms = sorted((m for m in moments if "start" in m and "end" in m), key=lambda m: m["start"])
    groups: list[list[dict]] = []
    for m in ms:
        cur = groups[-1] if groups else None
        if cur:
            c_end = max(x["end"] for x in cur)
            c_start = min(x["start"] for x in cur)
            if m["start"] - c_end <= LINK_GAP and max(m["end"], c_end) - c_start <= MAX_SPAN:
                cur.append(m)
                continue
        groups.append([m])
    stories = []
    dur = float(duration or 0) or 1e12
    for i, g in enumerate(groups, 1):
        lead = max(g, key=lambda m: (m.get("score") or 0.0, m.get("hype") or 0.0))
        info = {"id": f"s{i:02d}", "start": round(max(0.0, min(m["start"] for m in g) - LEAD), 2),
                "end": round(min(dur, max(m["end"] for m in g) + TAIL), 2),
                "members": [m["id"] for m in sorted(g, key=lambda m: m["start"])], "lead": lead["id"]}
        for m in g:
            m["story"] = dict(info)
        stories.append(info)
    return stories


# ----------------------------------------------------------------------------- analysis data for a range

def audio_file(project: dict) -> Path | None:
    src = project.get("source") or {}
    if src.get("kind") == "local" and src.get("path") and Path(src["path"]).is_file():
        return Path(src["path"])
    d = store.project_dir(project["id"]) / "source"
    for pat in ("audio.*", "upload.*"):
        for f in sorted(d.glob(pat)):
            if f.is_file() and f.suffix.lower() not in (".part", ".ytdl", ".json", ".tmp"):
                return f
    return None


def speech_regions(project: dict, start: float, end: float) -> list[tuple[float, float]]:
    """Where anyone talks in [start, end] (Silero voice detector on the stream audio), stream seconds."""
    key = (project["id"], round(start, 1), round(end, 1))
    with _vad_lock:
        if key in _vad_cache:
            return _vad_cache[key]
    cache_f = store.project_dir(project["id"]) / "story" / f"vad_{key[1]}_{key[2]}.json"
    got = store.read_json(cache_f)
    if got is None:
        got = []
        path = audio_file(project)
        if path is not None:
            try:
                from faster_whisper import vad
                from . import whisper
                a = whisper._load_audio(path, None, start, end - start)
                opts = vad.VadOptions(threshold=0.45, min_speech_duration_ms=200, min_silence_duration_ms=300,
                                      speech_pad_ms=60)
                got = [[round(start + s["start"] / 16000, 2), round(start + s["end"] / 16000, 2)]
                       for s in vad.get_speech_timestamps(a, opts)]
                store.write_json(cache_f, got)
            except Exception:
                got = []
    regions = [(float(a), float(b)) for a, b in got]
    with _vad_lock:
        if len(_vad_cache) > 64:
            _vad_cache.clear()
        _vad_cache[key] = regions
    return regions


def curves(project: dict) -> dict:
    """Per-second curves the planner reads (whole stream). Missing signals are simply absent."""
    pdir = store.project_dir(project["id"])
    out: dict = {}
    zs = {}
    zf = pdir / "signals_z.npz"
    if zf.exists():
        with np.load(zf) as z:
            zs = {k[2:]: z[k].astype(np.float32) for k in z.files}
    n = max([len(v) for v in zs.values()] + [int(math.ceil(float((project.get("source") or {}).get("duration") or 0)))] + [1])

    def get(k):
        v = zs.get(k)
        if v is None:
            return None
        return np.pad(v, (0, max(0, n - len(v))), constant_values=float(v[-1]) if len(v) else 0.0)[:n]

    weights = get_settings().get("weights") or {}
    out["hype"] = fusion.hype_curve(zs, weights) if zs else np.zeros(n, np.float32)
    out["hype"] = np.pad(out["hype"], (0, max(0, n - len(out["hype"]))))[:n]
    reacts = [fusion._boost(get(k)) for k in fusion.REACTION_KEYS if get(k) is not None]
    out["react"] = np.max(np.stack(reacts), axis=0) if reacts else np.zeros(n, np.float32)
    chats = [get(k) for k in ("chat_rate", "chat_emotion", "chat_users") if get(k) is not None]
    out["chat"] = np.max(np.stack(chats), axis=0) if chats else np.zeros(n, np.float32)
    acts = [get(k) for k in ("loudness", "motion") if get(k) is not None]
    out["action"] = np.max(np.stack(acts), axis=0) if acts else np.zeros(n, np.float32)
    out["laugh"] = get("laugh") if get("laugh") is not None else np.zeros(n, np.float32)
    # who talks: saved masks (new analyses) or his voice curve (-1 = not him)
    raw = {}
    rf = pdir / "signals.npz"
    if rf.exists():
        with np.load(rf) as r:
            raw = {k: r[k].astype(np.float32) for k in r.files if k in ("his", "game_talk")}
    if "his" in raw:
        his = np.pad(raw["his"], (0, max(0, n - len(raw["his"]))))[:n]
    else:
        v, e = get("voice"), get("excitement")
        his = np.zeros(n, np.float32)
        for c in (v, e):
            if c is not None:
                his = np.maximum(his, (np.abs(c + 1.0) > 0.05).astype(np.float32))
    out["his"] = his
    out["game"] = (np.pad(raw["game_talk"], (0, max(0, n - len(raw["game_talk"]))))[:n]
                   if "game_talk" in raw else None)
    out["n"] = n
    return out


def transcript(project: dict) -> dict | None:
    """Any transcript we have (YouTube captions or Whisper) — Hindi lines shown in English letters."""
    return store.read_json(store.project_dir(project["id"]) / "transcript.json")


# ----------------------------------------------------------------------------- 2) beats

def _span(arr: np.ndarray, a: float, b: float, fn=np.max, default: float = 0.0) -> float:
    i, j = max(0, int(math.floor(a))), min(len(arr), int(math.ceil(b)))
    if j <= i:
        return default
    return float(fn(arr[i:j]))


def _words_in(words: list, a: float, b: float) -> list:
    return [w for w in words if w[1] > a + 0.05 and w[0] < b - 0.05]


def _split_speech(a: float, b: float, his: np.ndarray, words: list) -> list[tuple[float, float]]:
    """One stretch of continuous talk → pieces: where the speaker changes, and so no piece is > MAX_BEAT s."""
    cuts = [a]
    i0, i1 = int(math.floor(a)), int(math.ceil(b))
    hv = his[max(0, i0):max(0, min(len(his), i1))] > 0.5
    for k in range(2, len(hv) - 1):          # a speaker change that lasts at least 2 s
        if hv[k] != hv[k - 1] and hv[k] == hv[min(len(hv) - 1, k + 1)]:
            t = i0 + k
            if t - cuts[-1] >= 1.2 and b - t >= 1.2:
                cuts.append(float(t))
    # captions switching between Hindi script and English = he stops, a game character starts (or back)
    ws = _words_in(words, a, b)
    flags = [bool(_DEVA.search(w[2])) for w in ws]
    for k in range(2, len(ws) - 1):
        if flags[k] != flags[k - 1] and flags[k] == flags[k + 1] and flags[k - 1] == flags[k - 2]:
            t = round((ws[k - 1][1] + ws[k][0]) / 2, 2)
            if all(abs(t - c) >= 1.0 for c in cuts) and t - a >= 0.8 and b - t >= 0.8:
                cuts.append(t)
    for w in ws:                             # YouTube marks a new speaker with ">>"
        if w[2].strip() == ">>":
            t = round(float(w[0]), 2)
            if all(abs(t - c) >= 0.8 for c in cuts) and t - a >= 0.6 and b - t >= 0.6:
                cuts.append(t)
    cuts = sorted(set(cuts))
    cuts.append(b)
    pieces = []
    for x, y in zip(cuts, cuts[1:]):
        stack = [(x, y)]
        while stack:
            p, q = stack.pop()
            if q - p <= MAX_BEAT:
                pieces.append((p, q))
                continue
            ws = _words_in(words, p, q)
            gaps = [(ws[k + 1][0] - ws[k][1], (ws[k][1] + ws[k + 1][0]) / 2) for k in range(len(ws) - 1)]
            lo, hi = p + 0.3 * (q - p), p + 0.7 * (q - p)
            mid = [g for g in gaps if lo <= g[1] <= hi]
            cut = max(mid)[1] if mid else (p + q) / 2
            stack += [(cut, q), (p, cut)]
    return sorted(pieces)


def beats(project: dict, start: float, end: float, cur: dict | None = None, tr: dict | None = None) -> list[dict]:
    """Cut [start, end] into beats (stream seconds) with what we know about each one."""
    cur = cur or curves(project)
    tr = tr if tr is not None else transcript(project)
    words = [w for w in ((tr or {}).get("words") or []) if w[1] > start and w[0] < end]
    regions = speech_regions(project, start, end)
    if not regions and words:                          # no audio file: use the captions' timing
        regions = [(float(w[0]), float(w[1])) for w in words]
    merged: list[list[float]] = []
    for a, b in sorted(regions):
        a, b = max(start, a), min(end, b)
        if b - a < 0.15:
            continue
        if merged and a - merged[-1][1] < 0.3:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    his = cur["his"]
    out: list[dict] = []
    for a, b in merged:
        for p, q in _split_speech(a, b, his, words):
            out.append({"a": round(p, 2), "b": round(q, 2), "kind": "talk"})
    # bursts of action where nobody talks (a crash, gunfire, a jump scare)
    act, hs = cur["action"], cur["hype"]
    h80 = float(np.percentile(hs, 80)) if len(hs) else 1.0
    t = start
    edges = [(start, start)] + [(a, b) for a, b in merged] + [(end, end)]
    for (pa, pb), (na, nb) in zip(edges, edges[1:]):
        g0, g1 = pb, na
        if g1 - g0 < 1.5:
            continue
        s = int(math.floor(g0))
        hot = [k for k in range(s, int(math.ceil(g1))) if 0 <= k < len(act) and (act[k] >= 1.3 or hs[k] >= max(h80, 0.5))]
        runs: list[list[int]] = []
        for k in hot:
            if runs and k - runs[-1][1] <= 1:
                runs[-1][1] = k
            else:
                runs.append([k, k])
        for r0, r1 in runs:
            a2, b2 = max(g0, r0 - 0.5), min(g1, r1 + 1.5)
            if b2 - a2 >= 1.0:
                out.append({"a": round(a2, 2), "b": round(min(b2, a2 + 4.0), 2), "kind": "action"})
        t = g1
    out.sort(key=lambda x: x["a"])
    game = cur.get("game")
    for i, bt in enumerate(out):
        a, b = bt["a"], bt["b"]
        bt["id"] = i
        ws = _words_in(words, a, b)
        raw = " ".join(w[2] for w in ws)
        text = " ".join(latin(raw).replace(">>", "").split())
        bt["text"] = text[:160]
        bt["words"] = len(ws)
        if bt["kind"] == "talk":
            hf = _span(his, a, b, np.mean)
            gf = _span(game, a, b, np.mean) if game is not None else 1.0 - hf
            bt["kind"] = "his" if hf >= 0.5 else ("game" if gf >= 0.4 or hf < 0.2 else "his")
            n_deva = sum(1 for w in ws if _DEVA.search(w[2]))
            n_his = len(HIS_WORDS.findall(text.lower()))
            if n_deva >= max(1, 0.4 * len(ws)) or (n_his and (n_his + n_deva) >= 0.2 * max(1, len(ws))):
                bt["kind"] = "his"
            elif ws and n_deva == 0 and n_his == 0 and len(ws) >= 6 and hf < 0.8 and _DEVA.search(
                    " ".join(w[2] for w in words if abs(w[0] - a) < 60)):
                bt["kind"] = "game"   # he talks Hindi in this stream; a long all-English line is the game
        bt["react"] = round(_span(cur["react"], a - 0.5, b + 1.5), 2)
        bt["hype"] = round(_span(hs, a, b + 1), 2)
        bt["chat"] = round(_span(cur["chat"], a, b + 6), 2)
        bt["act"] = round(_span(act, a, b), 2)
        bt["laugh"] = round(max(_span(cur["laugh"], a - 0.5, b + 1.0), 0.5 if LAUGH_TEXT.search(raw.lower()) else 0.0), 2)
    # his short bursts with little pauses ("guys … guys … is it risky, guys?") are one thought: join them
    joined: list[dict] = []
    for bt in out:
        prev = joined[-1] if joined else None
        if prev and prev["kind"] == bt["kind"] == "his" and bt["a"] - prev["b"] <= 2.0 \
                and bt["b"] - prev["a"] <= MAX_BEAT and (prev["b"] - prev["a"] < 2.5 or bt["b"] - bt["a"] < 2.5):
            prev["b"] = bt["b"]
            prev["text"] = (prev["text"] + " " + bt["text"]).strip()[:160]
            prev["words"] += bt["words"]
            for k in ("react", "hype", "chat", "act", "laugh"):
                prev[k] = max(prev[k], bt[k])
            continue
        joined.append(bt)
    for i, bt in enumerate(joined):
        bt["id"] = i
    return joined


def _score(bts: list[dict], cur: dict, start: float, end: float, kw, main: float | None = None) -> None:
    hs = cur["hype"]
    seg = hs[max(0, int(start)):max(int(start) + 1, int(end))]
    hmed = float(np.median(seg)) if len(seg) else 0.0
    hp95 = float(np.percentile(seg, 95)) if len(seg) else 1.0
    hden = max(0.3, hp95 - hmed)
    for bt in bts:
        d = bt["b"] - bt["a"]
        text = (bt.get("text") or "").lower()
        v = 1.0 * min(1.6, max(0.0, (bt["react"] - 0.8) / 3.0))
        v += 0.6 * min(1.5, max(0.0, (bt["hype"] - hmed) / hden))
        v += 0.3 * min(1.0, max(0.0, (bt["chat"] - 1.0) / 3.0))
        v += 0.6 * min(1.0, bt["laugh"] / 0.5)
        hits = len(kw.findall(text)) if (kw and text) else 0
        v += 0.25 * min(2, hits)
        q = bool(QUESTION.search(text)) if text else False
        if bt["kind"] == "his":
            v += 0.35 + (0.1 if q else 0.0) + (0.15 if re.search(r"(?<![a-z])(guys|gais|chat)(?![a-z])", text) else 0.0)
            if main is not None:      # his lines around the big moment carry the story
                v += 0.35 * max(0.0, 1.0 - abs((bt["a"] + bt["b"]) / 2 - main) / 20.0)
        elif bt["kind"] == "game":
            v += 0.12 + (0.1 if bt["words"] >= 5 else 0.0)
        else:
            v += 0.4 * min(1.5, max(0.0, (bt["act"] - 1.0) / 2.0))
        if d < 0.8:
            v *= 0.5
        bt["question"] = q
        bt["v"] = round(v, 3)


# ----------------------------------------------------------------------------- 3) the plan

def _peaks(members: list[dict], cur: dict, start: float, end: float) -> list[list[float]]:
    """Where the big moments are: each member moment's peak, moved onto his reaction, plus any strong reaction
    the moment list missed. [[t, strength]], strongest first."""
    react = cur["react"]
    out: list[list[float]] = []
    for m in members:
        p = float(m.get("peak", (m["start"] + m["end"]) / 2))
        if not (start <= p <= end):
            continue
        i0, i1 = max(0, int(p) - 4), min(len(react), int(p) + 5)
        if i1 > i0 and float(react[i0:i1].max()) > 1.5:
            p = float(i0 + int(np.argmax(react[i0:i1]))) + 0.5
        out.append([round(p, 2), float(m.get("score") or 20.0)])
    i0, i1 = max(0, int(start)), min(len(react), int(end))
    seg = react[i0:i1]
    for k in np.argsort(seg)[::-1][:12]:
        r = float(seg[k])
        if r < 3.0:
            break
        t = i0 + int(k) + 0.5
        if all(abs(t - p) > 8 for p, _ in out):
            out.append([round(t, 2), 10.0 * r])
    out.sort(key=lambda x: -x[1])
    return out


def _beat_at(bts: list[dict], t: float) -> dict | None:
    inside = [b for b in bts if b["a"] - 0.3 <= t <= b["b"] + 0.3]
    if inside:
        return max(inside, key=lambda b: b["v"])
    near = [b for b in bts if abs((b["a"] + b["b"]) / 2 - t) <= 3.0]
    return min(near, key=lambda b: abs((b["a"] + b["b"]) / 2 - t)) if near else None


def _overlap(a: float, b: float, ranges) -> float:
    return max([0.0] + [max(0.0, min(b, y) - max(a, x)) for x, y in (ranges or [])])


def plan(project: dict, start: float, end: float, members: list[dict], *, target="auto", keep=None, drop=None,
         hook_len: float = 0.0, cur: dict | None = None, tr: dict | None = None) -> dict:
    """Choose the beats of [start, end] that tell the story in about `target` seconds.

    keep / drop: [[a, b], …] stream seconds you picked by hand (beats overlapping them are forced in / out).
    Returns {"range", "target", "beats" (all, with keep + role), "segments" [[a, b, role]], "peaks",
    "main_peak", "duration", "skips" [[after_segment_index, seconds_skipped]]}."""
    cur = cur or curves(project)
    pack = load_gamepack(get_settings().get("game_pack"))
    sw = pack.get("speech_words") or []
    kw = re.compile(r"(?<![a-z0-9])(?:" + "|".join(sw) + r")(?![a-z0-9])") if sw else None
    bts = beats(project, start, end, cur, tr)
    peaks = _peaks(members, cur, start, end)
    _score(bts, cur, start, end, kw, peaks[0][0] if peaks else None)
    for bt in bts:
        bt["role"], bt["keep"], bt["must"] = None, False, 0
        if _overlap(bt["a"], bt["b"], drop) > 0.5 * (bt["b"] - bt["a"]):
            bt["dropped"] = True
        if _overlap(bt["a"], bt["b"], keep) > 0.5 * (bt["b"] - bt["a"]):
            bt["role"], bt["must"] = "manual", 3

    def mark(bt, role, prio):
        if bt is None or bt.get("dropped"):
            return
        if bt["must"] < prio:
            bt["must"] = prio
            if bt["role"] != "manual":
                bt["role"] = role

    # the big moments: the beat itself, what caused it (≤ 8 s before), what he says right after (≤ 5 s)
    groups = []
    top = peaks[0][1] if peaks else 1.0
    for rank, (t, strength) in enumerate(peaks[:4]):
        pb = _beat_at(bts, t)
        if pb is None:
            continue
        # a smaller moment only counts as a highlight if something really happens there
        if rank > 0 and pb["v"] < 0.6 and pb["react"] < 1.5 and strength < 0.6 * top:
            continue
        prio = 2 if rank == 0 else 1
        g = [pb]
        before = [b for b in bts if b["b"] <= pb["a"] + 0.05 and b["b"] >= pb["a"] - 8.0]
        acc, n_before = 0.0, 0
        for b in sorted(before, key=lambda b: -b["b"]):
            if acc + (b["b"] - b["a"]) > (7.0 if rank == 0 else 4.5) or n_before >= 3 \
                    or (b["v"] < BORING * 0.6 and b["kind"] == "action"):
                break
            g.append(b)
            acc += b["b"] - b["a"]
            n_before += 1
        after = [b for b in bts if b["a"] >= pb["b"] - 0.05 and b["a"] <= pb["b"] + 5.0 and b["kind"] != "game"]
        acc = 0.0
        for b in sorted(after, key=lambda b: b["a"]):
            if acc + (b["b"] - b["a"]) > 6.0:
                break
            g.append(b)
            acc += b["b"] - b["a"]
        groups.append((prio, t, g))
        mark(pb, "peak", prio)
        for b in g[1:]:
            mark(b, "trigger" if b["b"] <= pb["a"] + 0.05 else "reaction", prio)

    # setup: one of his early lines (where are we / what is he about to do), plus the line after it
    first = min([t for _, t, _ in groups] or [end])
    early = [b for b in bts if b["b"] <= first - 4.0 and b["kind"] in ("his", "game") and b["words"] >= 2]
    if not early:
        early = [b for b in bts if b["b"] <= first - 4.0 and b["kind"] == "his"]
    story_from = start
    if early:
        span = max(1.0, first - start)

        def setup_score(b):
            return b["v"] + (0.5 if b["kind"] == "his" else 0.0) + (0.3 if b.get("question") else 0.0) \
                + 0.5 * (1.0 - (b["a"] - start) / span)
        su = max(early, key=setup_score)
        mark(su, "setup", 2)
        story_from = su["a"]          # the story starts with the setup: nothing earlier unless you pick it
        nxt = [b for b in bts if 0 <= b["a"] - su["b"] <= 0.8 and b["kind"] != "action"]
        if nxt and (su["b"] - su["a"]) < 4.0:
            mark(nxt[0], "setup", 1)
        # one more early line between the setup and the first moment (the build-up)
        mid = [b for b in bts if su["b"] + 2.0 <= b["a"] and b["b"] <= first - 6.0 and b["kind"] == "his"]
        if mid:
            mark(max(mid, key=lambda b: b["v"]), "build", 1)
    # ending: something he says after the last big moment
    last_peak = max([t for _, t, _ in groups] or [start])
    late = [b for b in bts if b["a"] >= last_peak + 3.0 and b["kind"] == "his" and b["v"] >= BORING]
    if late:
        mark(max(late, key=lambda b: b["v"] - 0.02 * (b["a"] - last_peak)), "ending", 1)

    # how long: the important parts + the good parts, within the auto range — or the length you chose
    good = sum(b["b"] - b["a"] for b in bts if (b["must"] or b["v"] >= 0.55) and not b.get("dropped"))
    if str(target).isdigit() and int(target) > 0:
        tgt = float(target)
    else:
        tgt = float(min(AUTO_MAX, max(AUTO_MIN, good)))
    budget = max(8.0, tgt - (hook_len or 0.0))

    chosen: set[int] = set()
    total = 0.0

    def cost(b) -> float:
        d = b["b"] - b["a"]
        joined = any(abs(b["a"] - bts[j]["b"]) <= MERGE_GAP or abs(bts[j]["a"] - b["b"]) <= MERGE_GAP for j in chosen)
        return d + (0.0 if joined else 0.6)

    def take(b) -> None:
        nonlocal total
        if b["id"] in chosen or b.get("dropped"):
            return
        total += cost(b)
        chosen.add(b["id"])

    for b in [b for b in bts if b["must"] >= 3]:        # yours, always
        take(b)
    order = sorted([b for b in bts if b["must"] == 2], key=lambda b: (b["role"] != "peak", -b["v"]))
    for b in order:
        if b["role"] == "peak" or total + cost(b) <= budget * 1.15:
            take(b)
    for prio, t, g in sorted(groups, key=lambda x: (-x[0], 0)):
        if prio >= 2:
            continue
        need = sum(cost(b) for b in g if b["id"] not in chosen)
        if total + need <= budget:
            for b in g:
                take(b)
    for b in sorted([b for b in bts if b["must"] == 1 and b["id"] not in chosen], key=lambda b: -b["v"]):
        if total + cost(b) <= budget:
            take(b)
    # the best of the rest: his lines and bursts of action (a game line only if he reacts to it), from the
    # setup on — a random cutscene line out of context doesn't help the story
    rest = [b for b in bts if b["id"] not in chosen and not b.get("dropped") and b["v"] >= BORING
            and b["a"] >= story_from - 0.05 and (b["a"] <= last_peak + 45.0 or b["v"] >= 1.2)
            and (b["kind"] != "game" or b["react"] >= 1.5 or b["laugh"] >= 0.4)]
    while rest:
        best = max(rest, key=lambda b: b["v"] / max(1.5, cost(b)))
        rest.remove(best)
        if total + cost(best) <= budget:
            take(best)
            if best["role"] is None:
                best["role"] = "extra"
    # finish the sentence: a kept line that stops mid-thought gets the line right after it
    for _ in range(2):
        for b in sorted((bts[j] for j in list(chosen)), key=lambda b: b["a"]):
            if re.search(r"[.!?…]\s*$", b.get("text") or "") or not b.get("text"):
                continue
            nxt = next((x for x in bts if 0 <= x["a"] - b["b"] <= 0.6 and x["id"] not in chosen
                        and not x.get("dropped") and x["kind"] != "action"), None)
            if nxt is not None and nxt["b"] - nxt["a"] <= 5.0 and total + cost(nxt) <= budget * 1.15:
                take(nxt)
                nxt["role"] = nxt["role"] or b["role"]
    # over budget (your picks + the must-haves): drop the weakest optional beats
    while total > budget * 1.2:
        opt = [bts[j] for j in chosen if bts[j]["must"] < 2]
        if not opt:
            break
        worst = min(opt, key=lambda b: b["v"])
        chosen.discard(worst["id"])
        total -= worst["b"] - worst["a"]

    for b in bts:
        b["keep"] = b["id"] in chosen
        if b["keep"] and not b["role"]:
            b["role"] = "extra"
        if not b["keep"] and b["role"] not in ("manual",):
            b["role"] = b["role"] if b["must"] else None
    segs = segments([b for b in bts if b["keep"]], start, end)
    skips = [[i, round(segs[i + 1][0] - segs[i][1], 1)] for i in range(len(segs) - 1) if segs[i + 1][0] - segs[i][1] >= 6]
    main = peaks[0][0] if peaks else None
    if main is not None and not any(a - 0.3 <= main <= b + 0.3 for a, b, _ in segs):
        main = None
    for b in bts:
        b.pop("must", None)
    return {"version": VERSION, "range": [round(start, 2), round(end, 2)], "target": round(tgt, 1),
            "auto": not (str(target).isdigit() and int(target) > 0), "beats": bts, "segments": segs,
            "peaks": peaks[:4], "main_peak": main,
            "duration": round(sum(b - a for a, b, _ in segs), 2), "skips": skips}


def segments(kept: list[dict], start: float, end: float) -> list[list]:
    """Kept beats → play ranges: beats closer than MERGE_GAP play straight through; a little air around
    speech so words are never clipped."""
    out: list[list] = []
    for b in sorted(kept, key=lambda b: b["a"]):
        a, z, role = b["a"] - 0.12, b["b"] + 0.22, b["role"] or "extra"
        if out and a - out[-1][1] <= MERGE_GAP:
            out[-1][1] = max(out[-1][1], z)
            if role in ("peak", "manual") or out[-1][2] == "extra":
                out[-1][2] = role
            continue
        out.append([a, z, role])
    for s in out:
        s[0], s[1] = round(max(start, s[0]), 2), round(min(end, s[1]), 2)
    return [s for s in out if s[1] - s[0] >= 0.5]


def react_kind(project: dict, t: float | None) -> str:
    """How he reacts around stream second t: scream | laugh | excited | calm."""
    if t is None:
        return "calm"
    zf = store.project_dir(project["id"]) / "signals_z.npz"
    if not zf.exists():
        return "calm"
    with np.load(zf) as z:
        def mx(k):
            key = "z_" + k
            if key not in z.files:
                return 0.0
            v = z[key]
            i0, i1 = max(0, int(t) - 2), min(len(v), int(t) + 3)
            return float(v[i0:i1].max()) if i1 > i0 else 0.0
        if mx("scream") > 1.5:
            return "scream"
        if mx("laugh") > 1.5:
            return "laugh"
        if max(mx("excitement"), mx("voice")) > 2.0:
            return "excited"
    return "calm"


def his_only(project: dict, words: list, placed, offset: float, rng: tuple[float, float]) -> list:
    """Drop caption words spoken by game characters (the game shows its own subtitles) — keep his.
    words are in reel seconds; placed maps source → reel ((a, b, out_start), source = offset + a)."""
    try:
        bts = beats(project, rng[0], rng[1])
    except Exception:
        return words
    if not bts:
        return words
    out = []
    for s, e, w in words:
        ts = None
        for a, b, o in placed:
            if o - 0.01 <= s < o + (b - a):
                ts = offset + a + (s - o)
                break
        kind = None
        if ts is not None:
            for bt in bts:
                if bt["a"] - 0.2 <= ts <= bt["b"] + 0.2:
                    kind = bt["kind"]
                    if kind == "his":
                        break
        if kind != "game":
            out.append([s, e, w])
    return out


def describe(p: dict) -> str:
    """One line for the job log."""
    src = p["range"][1] - p["range"][0]
    m, s = divmod(int(src), 60)
    roles = {}
    for a, b, r in p["segments"]:
        roles[r] = roles.get(r, 0) + 1
    big = sum(1 for _, _, r in p["segments"] if r == "peak")
    return (f"Story cut: {m}:{s:02d} of stream → {p['duration']:.0f}s in {len(p['segments'])} parts "
            f"({big} big moment{'s' if big != 1 else ''}, {len(p['skips'])} time skip{'s' if len(p['skips']) != 1 else ''})")
