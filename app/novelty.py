"""Cross-stream novelty: is this moment one-of-a-kind, or did other streamers have the same thing?

Each moment is described by text (the AI's one-line summary, or its transcript). We compare every
moment with moments from OTHER projects (TF-IDF + cosine similarity):
  novelty = 1 - (similarity to the closest moment in another stream)
  first   = no similar moment in another stream happened earlier in real-world time
"""
from __future__ import annotations

import math
import re
from collections import Counter

import numpy as np

from . import store

_STOP = set("""the a an and or of to in on at is it its this that with for as was were be been are am i you he she
they we his her their my your our me him them from by not no so just like get got go going gets did does do
has have had what when where who why how all any can could would should will about into out up down over then
than there here very really now one two some more most much too also oh yeah okay ok gonna wanna lets let
streamer stream chat clip moment player game""".split())


def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) > 2 and w not in _STOP]


def _doc_text(m: dict) -> str:
    j = m.get("judge") or {}
    return " ".join(x for x in (j.get("summary"), j.get("title"), m.get("snippet")) if x)


def recompute() -> int:
    projects = store.list_projects()
    docs = []  # (pid, index, abs_time, tokens)
    per_project = {}
    for p in projects:
        moments = store.load_moments(p["id"])
        per_project[p["id"]] = moments
        start_ts = p.get("source", {}).get("start_ts") or p.get("created", 0)
        for i, m in enumerate(moments):
            toks = _tokens(_doc_text(m))
            if len(toks) >= 3:
                docs.append((p["id"], i, float(start_ts) + float(m.get("peak", 0)), toks))
    if len({d[0] for d in docs}) < 2:
        return 0  # need at least two streams to compare
    df = Counter()
    for d in docs:
        df.update(set(d[3]))
    vocab = {w: i for i, w in enumerate(df)}
    n = len(docs)
    mat = np.zeros((n, len(vocab)), np.float32)
    for r, d in enumerate(docs):
        tf = Counter(d[3])
        for w, c in tf.items():
            mat[r, vocab[w]] = (1 + math.log(c)) * (math.log((n + 1) / (df[w] + 1)) + 1)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    mat /= np.maximum(norms, 1e-9)
    sims = mat @ mat.T
    pids = np.array([d[0] for d in docs])
    times = np.array([d[2] for d in docs])
    updates: dict[str, dict[str, dict]] = {}
    for r, (pid, idx, t, _) in enumerate(docs):
        other = pids != pid
        row = np.where(other, sims[r], -1.0)
        best = float(row.max()) if other.any() else 0.0
        similar = np.where(other & (sims[r] >= 0.45))[0]
        mid = per_project[pid][idx].get("id")
        updates.setdefault(pid, {})[mid] = {
            "novelty": round(max(0.0, 1.0 - max(best, 0.0)), 3),
            "first_seen": bool(len(similar) > 0 and all(times[k] >= t for k in similar)),
            "similar_count": int(len(similar)),
        }

    for pid, by_id in updates.items():
        def apply(moments, by_id=by_id):  # merge into the latest copy (feedback may have changed)
            for m in moments:
                if m.get("id") in by_id:
                    m.update(by_id[m["id"]])
        store.update_moments(pid, apply)
    return n
