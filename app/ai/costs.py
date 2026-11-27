"""Turn token usage into dollars for the cost meter (list prices; other providers are shown as $0)."""
from __future__ import annotations

from ..config import MODEL_PRICES


def usd(usage: dict) -> float:
    model = str(usage.get("model") or "")
    price = MODEL_PRICES.get(model)
    if not price:
        for k, v in MODEL_PRICES.items():  # e.g. a dated or suffixed id
            if model.startswith(k):
                price = v
                break
    if not price:
        return 0.0
    p_in, p_out, p_cr, p_cw = price
    return (usage.get("input", 0) * p_in + usage.get("output", 0) * p_out
            + usage.get("cache_read", 0) * p_cr + usage.get("cache_write", 0) * p_cw) / 1_000_000
