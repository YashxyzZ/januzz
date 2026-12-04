"""Automatic sound design for a reel — the rules an editor follows, no AI.

1. Find the events: what he SAYS (Hinglish/English words like "mar gaya", "let's go", "risky", "kya?") and
   what he DOES (scream, laugh, hype) at the big moments, plus the ending.
2. Pick a sound for each event from your library (app/sounds.json + your files): e.g. a fail → "Wasted" /
   "Fahh" / "Moye Moye", something fishy → "Kuch toh gadbad hai Daya", he wins → "Mission Passed" / "Shabash
   Beta". No file for any of them yet → the closest built-in sound (only non-voice ones).
3. Place it where it doesn't cover his words: in the next pause after the line, never two within 4 s, about
   one meme per 15 s of reel (restraint is what makes them land).
4. Music: the mood of the story (sneaky / hype / funny / spicy / sad / chill / suspense) picks one of your
   tracks for that mood (or the built-in bed), starting after the hook with its beat drop lined up on the
   big moment. It sits low and ducks under his voice.
"""
from __future__ import annotations

import random
import re

from .. import tools
from . import beds, library, sfx

EVENT_WORDS = {
    "fail": r"mar gaya|mar gya|mar gye|gaya bhai|gya bhai|khatam|wasted|dead|died|haar gaya|game over|fail(?:ed)?|"
            r"no+o+|band baj|lag gaye|lag gayi|gayi bhains",
    "win": r"let'?s go+|lets go+|ho gaya|ho gya|jeet gaya|jeet gye|won|we did it|finally|badhiya|mast hai|shabash|"
           r"nailed|ez|easy peasy",
    # (a plain "kya?" / "what?" is just a question — only the stretched, shouted ones are a shock)
    "shock": r"oh my god|omg|what the|wha{2,}t|kya{2,}|are+ bhai|arey bhai|bhai bhai|no way|ye kya|holy|da{2,}mn",
    "sus": r"risky|fishy|fishi|sus|suspicious|gadbad|shady|danger|careful|dhyan se|chupke|hide",
    "spicy": r"beautiful|hot|sexy|kiss|date|girlfriend|bhabhi|cute|rizz|flirt|pyaar|darling|honey",
    "sad": r"sad|sorry|rona|dukh|emotional|cry|miss you",
    "funny": r"ha(?:ha)+|he(?:he)+|lol|lmao|\[laughter\]",
}
RX = {k: re.compile(rf"(?<![a-z])(?:{v})(?![a-z])") for k, v in EVENT_WORDS.items()}
PRIORITY = ["fail", "shock", "win", "sus", "spicy", "funny", "awkward", "sad", "twist", "hype", "ending"]
PREF = {
    "shock": ["fahh", "are-baap-re", "ohmagaa", "vine-boom", "ammi-bachalo", "anime-wow"],
    "fail": ["wasted", "fahh", "moye-moye", "emotional-damage", "bruh", "utha-le-re-baba", "metal-pipe", "oh-no",
             "le-beta", "kya-kar-raha", "sad-violin"],
    "win": ["mission-passed", "shabash-beta", "sheesh", "babu-bhaiya", "airhorn"],
    "sus": ["cid-gadbad", "among-us", "aayein", "dun-dun-dunn", "ammi-bachalo"],
    "awkward": ["aayein", "crickets", "bruh", "curb", "baingan"],
    "spicy": ["careless-whisper", "rizz", "anime-wow", "ohmagaa"],
    "funny": ["baingan", "le-beta", "kya-kar-raha", "vine-boom", "bruh", "metal-pipe"],
    "sad": ["moye-moye", "sad-violin", "bas-kar-pagle"],
    "twist": ["ek-dum-se", "dun-dun-dunn", "to-be-continued"],
    "hype": ["sheesh", "babu-bhaiya", "airhorn"],
    "ending": ["bruh", "vine-boom", "to-be-continued", "curb"],
}
# no file for any of an event's sounds yet → this built-in (non-voice) stand-in
STAND_IN = {"shock": "boom", "fail": "sad-trombone", "win": "tadaa", "sus": "dun-dun", "awkward": "crickets",
            "spicy": "shimmer", "funny": "bonk", "sad": "sad-trombone", "twist": "dun-dun", "hype": "airhorn",
            "ending": None}         # the end card already lands a boom — only a real meme file (Bruh…) here
SUGGEST = {"hype": ["murder-in-my-mind", "metamorphosis", "vaaroon-forever"], "funny": ["sigma-boy", "monkeys-spinning-monkeys"],
           "sneaky": ["sahara", "careless-whisper-song", "pink-panther"], "spicy": ["shararat", "chikni-chameli"],
           "romantic": ["gehra-hua", "saiyaara", "jhol"], "sad": ["saiyaara", "tum-hi-ho", "tera-mera-rishta"],
           "chill": ["bairan", "jhol", "gta-sa-theme"], "suspense": ["metamorphosis", "investigations"]}
_dur_cache: dict[str, float] = {}


def _len(path) -> float:
    k = str(path)
    if k not in _dur_cache:
        try:
            _dur_cache[k] = float(tools.media_info(path).get("duration") or 1.0)
        except Exception:
            _dur_cache[k] = 1.0
    return _dur_cache[k]


def find_events(words: list, rp: dict, category: str, react_kind: str) -> list[dict]:
    """[{t, event, why}] in reel seconds."""
    out = []
    ws = [w for w in words if w[0] >= 0]
    for i, w in enumerate(ws):
        # the last three words, ending with this one (so a phrase fires when its last word is said)
        txt = " ".join(x[2] for x in ws[max(0, i - 2):i + 1]).lower()
        prev = " ".join(x[2] for x in ws[max(0, i - 2):i]).lower()
        for ev, rx in RX.items():
            if rx.search(txt) and not rx.search(prev):
                said = " ".join(x[2] for x in ws[max(0, i - 2):i + 1]).strip(",.!? ")
                out.append({"t": round(float(w[1]), 2), "event": ev, "why": f"he says “{said}”"})
                break
        # a question to chat followed by silence = awkward
        if "?" in w[2] and re.search(r"guys|gais|chat|kya|koi", txt):
            nxt = ws[i + 1][0] if i + 1 < len(ws) else w[1] + 9
            if nxt - w[1] >= 1.0:
                out.append({"t": round(float(w[1]), 2), "event": "awkward", "why": "question… silence"})
    main = rp.get("main")
    if main is not None:
        # what he SAYS at the big moment decides what kind of moment it is ("fishy" → sus, "mar gaya" → fail);
        # otherwise how he reacts (scream → shock, laugh → funny) or the moment's type
        said = [e for e in out if main - 3.0 <= e["t"] <= main + 3.5 and e["event"] != "awkward"]
        if said:
            best = min(said, key=lambda e: PRIORITY.index(e["event"]))
            best["main"] = True
            best["why"] = f"his big reaction — {best['why']}"
        else:
            ev = {"scream": "shock", "laugh": "funny"}.get(react_kind) or \
                {"fail": "fail", "romance": "spicy", "funny": "funny", "emotional": "sad", "skill": "win"}.get(category) or \
                ("shock" if react_kind == "excited" else None)
            if ev:
                out.append({"t": round(main + 0.25, 2), "event": ev, "why": "his big reaction", "main": True})
    if rp.get("duration"):
        out.append({"t": round(max(0.0, rp["duration"] - 1.1), 2), "event": "ending", "why": "last beat"})
    # one event per 3 s window: keep the most important
    out.sort(key=lambda e: (e["t"], PRIORITY.index(e["event"]) if e["event"] in PRIORITY else 99))
    kept: list[dict] = []
    for e in out:
        clash = next((k for k in kept if abs(k["t"] - e["t"]) < 3.0), None)
        if clash is None:
            kept.append(e)
        elif not clash.get("main") and (PRIORITY.index(e["event"]) < PRIORITY.index(clash["event"]) or e.get("main")):
            kept[kept.index(clash)] = e
    return kept


def _gap_after(t: float, words: list, need: float, limit: float = 2.5) -> float | None:
    """First moment ≥ t with `need` seconds free of his words (within `limit` s)."""
    x = t
    for s, e, _ in sorted(words):
        if e <= x:
            continue
        if s >= x + need:
            break
        x = max(x, e + 0.05)
        if x - t > limit:
            return None
    return x if x - t <= limit else None


def choose(event: str, rng: random.Random, used: set) -> dict | None:
    """A sound for an event: your file (first of the editor's picks you have, a little variety) or a stand-in."""
    have = {p["id"]: p for p in library.patches_for(event)}
    ranked = [have[i] for i in PREF.get(event, []) if i in have and i not in used]
    ranked += [p for i, p in have.items() if i not in PREF.get(event, []) and i not in used]   # your custom ones
    if ranked:
        pick = rng.choice(ranked[:2]) if len(ranked) > 1 and rng.random() < 0.35 else ranked[0]
        return {"sound": f"lib:{pick['id']}", "path": pick["path"], "label": pick["name"], "voice": bool(pick.get("voice")),
                "gain": 0.85 if pick.get("voice") else 0.6}
    kind = STAND_IN.get(event)
    if kind and kind not in used:
        return {"sound": kind, "path": sfx.path(kind), "label": sfx.KINDS.get(kind, kind).split(" — ")[0] + " (built-in)",
                "voice": False, "gain": sfx.GAIN.get(kind, 0.5)}
    return None


def memes(words: list, rp: dict, category: str, react_kind: str, seed: str, structural: list) -> tuple[list, list]:
    """Meme sounds placed on the events. Returns (cues, events)."""
    rng = random.Random(seed)
    events = find_events(words, rp, category, react_kind)
    dur = float(rp.get("duration") or 0)
    budget = max(1, int(round(dur / 15.0)))
    cues, used = [], set()
    order = sorted(events, key=lambda e: (not e.get("main"), PRIORITY.index(e["event"]) if e["event"] in PRIORITY else 99, e["t"]))
    for e in order:
        if len(cues) >= budget + (1 if e["event"] == "ending" else 0):
            break
        c = choose(e["event"], rng, used)
        if not c:
            continue
        length = _len(c["path"])
        main_t = rp.get("main")
        start_t = max(e["t"], main_t + 0.3) if e.get("main") and main_t is not None else e["t"]
        if c["voice"]:
            at = _gap_after(start_t, words, min(1.3, length) * 0.75)
            if at is None:
                c = choose(e["event"], rng, used | {c["sound"].split(":")[-1]})
                if not c or c["voice"]:
                    continue
                at = start_t
        else:
            at = start_t
        if e.get("main") and not c["voice"] and main_t is not None:
            at = main_t                       # a hit-type sound lands ON the big moment (replaces the built-in hit)
        if e["event"] == "ending":
            at = max(0.0, dur - min(length, 1.6) - 0.05)
        if at >= dur - 0.2 or any(abs(at - x["t"]) < 4.0 for x in cues):
            continue
        if not e.get("main") and main_t is not None and abs(at - main_t) < 3.0:
            continue                          # leave the big moment its own space
        if any(abs(at - s["t"]) < 1.0 for s in structural if (s.get("sound") or s.get("kind")) != "riser") \
                and not e.get("main"):
            continue
        cues.append({"t": round(at, 2), **{k: c[k] for k in ("sound", "label", "voice", "gain")}, "path": str(c["path"]),
                     "event": e["event"], "why": e["why"]})
        used.add(c["sound"].split(":")[-1])
    return cues, events


def mood_of(category: str, vibe: str, react_kind: str, events: list) -> str:
    ev = {e["event"] for e in events}
    if category == "funny" or react_kind == "laugh" or category == "fail":
        return "funny"
    if category == "emotional" or vibe == "emotional":
        return "sad"
    if vibe == "romance" or category == "romance":
        return "sneaky" if "sus" in ev else "spicy"
    if "sus" in ev:
        return "sneaky"
    if category in ("chaos", "boss", "skill") or react_kind == "scream":
        return "hype"
    if category == "reaction" and react_kind == "excited":
        return "hype"
    if category == "wow":
        return "chill"
    return "chill"


def music(rp: dict, mood: str, seed: str, gain: float, choice: str | None = None) -> dict | None:
    """The background track: your pick, else one of your tracks for the mood, else the built-in bed.
    Starts after the hook; its drop lands on the big moment."""
    rng = random.Random("music:" + seed)
    path = name = credit = None
    drop = 0.0
    if choice and choice not in ("auto", "off"):
        if choice.startswith("bed:") and choice[4:] in beds.BEDS:
            path, drop = beds.path(choice[4:])
            name = beds.NAMES[choice[4:]]
        else:
            f = library.file_for(choice)
            e = library.entry(choice) or {}
            if f:
                path, name, credit = f, e.get("name", f.stem), e.get("credit")
                drop = library.drop_time(f)
    if path is None:
        mine = library.music_for(mood)
        if mine:
            pick = rng.choice(mine)
            path, name, credit = pick["path"], pick["name"], pick.get("credit")
            drop = library.drop_time(path)
        else:
            bed = beds.MOOD_BED.get(mood, "chill")
            path, drop = beds.path(bed)
            name = beds.NAMES[bed]
    dur = float(rp.get("duration") or 0)
    start = float(rp["hook"][1]) if rp.get("hook") else 0.0      # music comes in when the story starts
    main = rp.get("main")
    offset = 0.0
    if drop > 0:
        if main is not None and 0 <= drop - (main - start):
            offset = drop - (main - start)       # the beat drops exactly on the big moment
        elif main is not None:
            offset = max(0.0, drop - 0.6)        # big moment comes late: start right at the drop (full groove)
    if start >= dur - 2.0:
        return None
    return {"path": str(path), "name": name, "credit": credit, "offset": round(max(0.0, offset), 2),
            "start": round(max(0.0, start), 2), "gain": gain, "mood": mood}


def suggestion(mood: str) -> dict | None:
    """A trending track that fits, for adding inside Instagram when you post (best for reach)."""
    for eid in SUGGEST.get(mood, []):
        e = library.entry(eid)
        if e:
            return {"id": eid, "name": e["name"], "search": e.get("search", e["name"])}
    return None
