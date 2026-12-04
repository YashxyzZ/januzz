"""Hindi (Devanagari) → English letters, the way people type Hinglish ("thoda screen hide karna padega kya bhai").

YouTube's auto-captions write the streamer's Hindi in Devanagari. Januzz only ever shows English letters, so
the story editor runs those lines through this before showing them. Rough on purpose: it's for reading
along, not for captions (captions come from Whisper in Hinglish mode)."""
from __future__ import annotations

import re

_VOWELS = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
_SIGNS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
          "ौ": "au", "ॉ": "o", "ॅ": "e"}
_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
         "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh",
         "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v",
         "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l"}
_NUKTA = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f", "य": "y"}
_OTHER = {"ं": "n", "ँ": "n", "ः": "h", "।": ".", "॥": ".", "ॐ": "om"}
_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
_DEVA = re.compile("[ऀ-ॿ]")
_WORD = re.compile("[ऀ-ॿ]+")


def _word(w: str) -> str:
    # tokens: [letters, vowel, kind] — kind: "inh" (inherent a), "sign", "none" (virama), "v" (vowel/other)
    toks: list[list[str]] = []
    i, n = 0, len(w)
    while i < n:
        c = w[i]
        if c in _CONS:
            nukta = i + 1 < n and w[i + 1] == "़"
            cons = _NUKTA.get(c, _CONS[c]) if nukta else _CONS[c]
            i += 2 if nukta else 1
            nxt = w[i] if i < n else ""
            if nxt == "्":
                toks.append([cons, "", "none"])
                i += 1
            elif nxt in _SIGNS:
                toks.append([cons, _SIGNS[nxt], "sign"])
                i += 1
            else:
                toks.append([cons, "a", "inh"])
            continue
        if c in _VOWELS:
            toks.append(["", _VOWELS[c], "v"])
        elif c in ("ं", "ँ", "ः"):
            toks.append(["", _OTHER[c], "nasal"])
        elif c in _OTHER or c in _DIGITS:
            toks.append(["", _OTHER.get(c) or _DIGITS[c], "punct"])
        i += 1
    letters = [k for k, t in enumerate(toks) if t[2] != "punct"]
    if not letters:
        return "".join(t[1] for t in toks)
    last = letters[-1]
    # Hindi drops the inherent "a" at the end of a word (karna, yaar) …
    if toks[last][2] == "inh" and len(letters) > 1:
        toks[last][1] = ""
    # … and in the middle when a vowel comes before and a consonant + vowel after (kar-na, pah-le)
    k = len(letters) - 2
    while k >= 1:
        cur, prev, nxt = toks[letters[k]], toks[letters[k - 1]], toks[letters[k + 1]]
        if cur[2] == "inh" and prev[1] and nxt[0] and nxt[1] and nxt[2] != "nasal":
            cur[1] = ""
            k -= 2
        else:
            k -= 1
    s = "".join(t[0] + t[1] for t in toks)
    return s.replace("aa", "a") if len(s) > 3 else s


def latin(text: str | None) -> str:
    """Devanagari words → English letters; everything else unchanged."""
    if not text or not _DEVA.search(text):
        return text or ""
    return _WORD.sub(lambda m: _word(m.group(0)), text)
