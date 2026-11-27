"""Per-second signals extracted from a stream (chat, audio, video, heatmap, comments, transcript)."""
from __future__ import annotations

import numpy as np


def fit(a, n: int, fill: float = 0.0) -> np.ndarray:
    """Return a float32 array of exactly n values (cut or padded)."""
    a = np.asarray(a if a is not None else [], dtype=np.float32)
    if len(a) >= n:
        return a[:n].copy()
    return np.concatenate([a, np.full(n - len(a), fill, dtype=np.float32)])
