"""Live chat replay → per-second chat activity and reaction types."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

_RENDERERS = {
    "liveChatTextMessageRenderer": "text",
    "liveChatPaidMessageRenderer": "paid",
    "liveChatPaidStickerRenderer": "paid",
    "liveChatMembershipItemRenderer": "member",
    "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer": "gift",
}
_AMOUNT_RE = re.compile(r"[\d.,]+")


def _runs_text(runs) -> str:
    out = []
    for r in runs or []:
        if "text" in r:
            out.append(r["text"])
        elif "emoji" in r:
            e = r["emoji"] or {}
            if e.get("isCustomEmoji"):
                sc = (e.get("shortcuts") or [""])[0]
                out.append(" " + sc.strip(":").lstrip("_") + " ")  # e.g. ":_kekw:" -> "kekw"
            else:
                out.append(e.get("emojiId") or (e.get("shortcuts") or [""])[0])
    return "".join(out)


def _amount(text: str) -> float:
    m = _AMOUNT_RE.search(text or "")
    if not m:
        return 0.0
    raw = m.group(0)
    if raw.count(",") and raw.count("."):
        raw = raw.replace(",", "")
    elif raw.count(","):
        raw = raw.replace(",", ".") if len(raw.split(",")[-1]) == 2 else raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return 0.0


def parse_live_chat(path: Path) -> list[tuple[float, str, str, str, float]]:
    """Returns [(seconds, author_id, text, kind, amount)] sorted by time."""
    msgs = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            rca = obj.get("replayChatItemAction") or {}
            try:
                t = int(rca.get("videoOffsetTimeMsec", "0")) / 1000.0
            except (TypeError, ValueError):
                continue
            if t < 0:
                continue
            for action in rca.get("actions") or []:
                item = (action.get("addChatItemAction") or {}).get("item") or {}
                for key, kind in _RENDERERS.items():
                    r = item.get(key)
                    if not r:
                        continue
                    author = r.get("authorExternalChannelId") or (r.get("authorName") or {}).get("simpleText", "")
                    if kind == "gift":
                        header = ((r.get("header") or {}).get("liveChatSponsorshipsHeaderRenderer") or {})
                        text = _runs_text((header.get("primaryText") or {}).get("runs"))
                    elif kind == "member":
                        text = _runs_text((r.get("headerSubtext") or {}).get("runs")) or \
                            _runs_text((r.get("message") or {}).get("runs"))
                    else:
                        text = _runs_text((r.get("message") or {}).get("runs"))
                    amount = _amount((r.get("purchaseAmountText") or {}).get("simpleText", "")) if kind == "paid" else 0.0
                    msgs.append((t, author, text.strip(), kind, amount))
                    break
    msgs.sort(key=lambda m: m[0])
    return msgs


class Lexicon:
    """Matches chat (or speech) text against reaction categories from the game pack."""

    def __init__(self, categories: dict):
        self.cats = []
        for name, spec in categories.items():
            words = spec.get("words") or []
            rx = re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])") if words else None
            self.cats.append((name, rx, list(spec.get("emojis") or []), float(spec.get("weight", 1.0))))

    def classify(self, text: str) -> list[str]:
        low = text.lower()
        hits = []
        for name, rx, emojis, _ in self.cats:
            if (rx and rx.search(low)) or any(e in text for e in emojis):
                hits.append(name)
        return hits

    def weight(self, name: str) -> float:
        for n, _, _, w in self.cats:
            if n == name:
                return w
        return 1.0


def chat_series(msgs, duration: float, lexicon: Lexicon) -> dict[str, np.ndarray]:
    n = max(1, int(np.ceil(duration)))
    rate = np.zeros(n, np.float32)
    paid = np.zeros(n, np.float32)
    emotion = np.zeros(n, np.float32)
    per_cat = {name: np.zeros(n, np.float32) for name, *_ in lexicon.cats}
    users: dict[int, set] = defaultdict(set)
    for t, author, text, kind, amount in msgs:
        i = int(t)
        if i >= n:
            continue
        rate[i] += 1
        users[i].add(author)
        if kind in ("paid", "member", "gift"):
            paid[i] += 1.0 + min(np.log1p(amount), 5.0) if amount else 1.0
        if text:
            for cat in lexicon.classify(text):
                per_cat[cat][i] += 1
                emotion[i] += lexicon.weight(cat)
    uniq = np.zeros(n, np.float32)
    for i, s in users.items():
        uniq[i] = len(s)
    out = {"chat_rate": rate, "chat_users": uniq, "chat_emotion": emotion, "chat_paid": paid}
    for name, arr in per_cat.items():
        out["cat_" + name] = arr
    return out


def sample(msgs, start: float, end: float, lexicon: Lexicon, k: int = 14) -> list[tuple[float, str]]:
    """Pick representative chat lines in a window: reactions first, no duplicates, short lines."""
    seen = set()
    scored = []
    for t, _, text, kind, _ in msgs:
        if t < start:
            continue
        if t > end:
            break
        clean = " ".join(text.split())[:120]
        key = clean.lower()
        if not clean or key in seen:
            continue
        seen.add(key)
        score = len(lexicon.classify(clean)) * 2 + (2 if kind != "text" else 0) + (1 if len(clean) > 12 else 0)
        scored.append((score, t, clean))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = sorted(scored[:k], key=lambda x: x[1])
    return [(round(t, 1), text) for _, t, text in picked]


def category_mix(series: dict[str, np.ndarray], start: float, end: float) -> dict[str, float]:
    s, e = int(start), int(end) + 1
    return {k[4:]: float(v[s:e].sum()) for k, v in series.items() if k.startswith("cat_")}
