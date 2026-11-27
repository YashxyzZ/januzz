"""YouTube "Most replayed" heatmap and comments that mention timestamps."""
from __future__ import annotations

import math
import re

import numpy as np

_TS_RE = re.compile(r"(?<![\d:])(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?![\d:])")


def heatmap_series(heatmap: list[dict], duration: float) -> np.ndarray | None:
    if not heatmap:
        return None
    n = max(1, int(math.ceil(duration)))
    arr = np.zeros(n, np.float32)
    for seg in heatmap:
        s = max(0, int(seg.get("start_time", 0)))
        e = min(n, int(math.ceil(seg.get("end_time", 0))))
        if e > s:
            arr[s:e] = np.maximum(arr[s:e], float(seg.get("value", 0)))
    return arr


def comment_series(comments: list[dict], duration: float) -> tuple[np.ndarray | None, int]:
    """Each timestamp mention (e.g. '1:23:45 lmao') adds a vote at that second, weighted by likes."""
    if not comments:
        return None, 0
    n = max(1, int(math.ceil(duration)))
    arr = np.zeros(n, np.float32)
    mentions = 0
    for c in comments:
        weight = 1.0 + math.log1p(max(0, int(c.get("likes") or 0)))
        for h, m, s in _TS_RE.findall(c.get("text") or ""):
            t = int(h or 0) * 3600 + int(m) * 60 + int(s)
            if 0 <= t < n:
                arr[t] += weight
                mentions += 1
    if mentions == 0:
        return None, 0
    kernel = np.exp(-0.5 * (np.arange(-12, 13) / 5.0) ** 2).astype(np.float32)
    return np.convolve(arr, kernel, mode="same").astype(np.float32), mentions
