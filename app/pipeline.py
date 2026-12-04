"""The jobs: analyze a stream, ask the AI about more moments, render a clip. Plus chart data and facecam detection."""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import channel, fusion, ingest, novelty, store
from .ai import judge as judgemod
from .config import get_settings, load_gamepack
from .render import compose, facecam, story, whisper
from .signals import chat as chatmod
from .signals import crowd, media
from .signals import fit as fit_len
from .signals import transcript as trmod
from .signals import voice as voicemod
from .tools import Cancelled

DEFAULT_OPTIONS = {
    "clips": 8,            # how many clips you want
    "min_len": 15,         # seconds
    "max_len": 60,
    "target_len": 35,
    "chat": True,          # use live chat replay
    "comments": True,      # use comments that mention timestamps
    "captions": True,      # use YouTube captions (or Whisper for local files)
    "visual": True,        # measure on-screen action (downloads a 144p copy)
    "ai": False,           # let an AI judge the top moments (optional — needs an API key in Settings)
    "judge_count": 0,      # 0 = use the number in Settings
    "spoilers": "flag",    # flag | hide
    "credit": "",
    "permission": True,    # you have the creator's permission to post clips of this stream
}

JUDGE_FIELDS = ("judge", "start", "end", "category", "ai_cost", "ai_model", "judge_error", "orig_start", "orig_end")
CAT_FROM_CHAT = {"laugh": "funny", "hype": "reaction", "shock": "reaction", "fail": "fail", "clip": "reaction"}
LOCAL_TRANSCRIBE_LIMIT = 45 * 60


def clean_options(opts: dict | None) -> dict:
    o = dict(DEFAULT_OPTIONS)
    o.update({k: v for k, v in (opts or {}).items() if k in DEFAULT_OPTIONS})
    try:
        o["clips"] = int(min(30, max(1, int(o["clips"]))))
        o["min_len"] = float(min(170, max(5, float(o["min_len"]))))
        o["max_len"] = float(min(180, max(o["min_len"] + 5, float(o["max_len"]))))
        o["target_len"] = float(min(o["max_len"], max(o["min_len"], float(o["target_len"]))))
        o["judge_count"] = int(max(0, min(60, int(o["judge_count"] or 0))))
    except (TypeError, ValueError) as e:
        raise ValueError("Invalid clip length or count.") from e
    if o["spoilers"] not in ("flag", "hide"):
        o["spoilers"] = "flag"
    return o


def _fmt(t: float) -> str:
    t = int(max(0, t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Progress:
    """Combines progress from tasks that run at the same time into one bar."""

    def __init__(self, job, weights: dict, label: str):
        self.job, self.weights, self.label = job, {k: w for k, w in weights.items() if w > 0}, label
        self.done = {k: 0.0 for k in self.weights}
        self.lock = threading.Lock()

    def fn(self, name: str):
        def update(frac: float):
            if name not in self.done:
                return
            with self.lock:
                self.done[name] = max(self.done[name], float(frac))
                total = sum(self.weights.values()) or 1.0
                value = sum(self.done[k] * w for k, w in self.weights.items()) / total
                msg = self.label + " — " + " · ".join(f"{k} {int(v * 100)}%" for k, v in self.done.items())
            self.job.progress(value, msg)
        return update


def _merge_save(pid: str, moments: list[dict], fields=JUDGE_FIELDS) -> None:
    """Save AI results into the latest copy of moments.json (so 👍/👎 clicked meanwhile are kept)."""
    by_id = {m["id"]: m for m in moments}

    def apply(current):
        for m in current:
            src = by_id.get(m.get("id"))
            if src:
                for f in fields:
                    if f in src:
                        m[f] = src[f]
    store.update_moments(pid, apply)


def guess_category(mix: dict, sigs: dict) -> str:
    if mix:
        top = max(mix, key=mix.get)
        if mix[top] >= 3:
            return CAT_FROM_CHAT.get(top, top if top in ("romance", "emotional") else "other")
    # the streamer himself first: laughing = funny; screaming / hyped voice / jumping on cam = big reaction
    if sigs.get("laugh", 0) >= 3 and sigs.get("laugh", 0) >= sigs.get("scream", 0):
        return "funny"
    if max(sigs.get("scream", 0), sigs.get("excitement", 0), sigs.get("voice", 0), sigs.get("cam_action", 0)) >= 3:
        return "reaction"
    if sigs.get("motion", 0) >= 3:
        return "chaos"
    if sigs.get("loudness", 0) >= 3:
        return "reaction"
    return "other"


# --------------------------------------------------------------------------- romance / spicy & emotional

VIBES = ("romance", "emotional")
VIBE_CHIP = {"romance": "💕", "emotional": "🥺"}
SCREEN_FLOOR = {"romance": 0.45, "emotional": 0.45}   # CLIP probability where screen evidence starts to count


def _noisy_or(values) -> float:
    p = 1.0
    for v in values:
        p *= 1.0 - max(0.0, min(1.0, v))
    return 1.0 - p


def _speech_hits(tr: dict | None, start: float, end: float, rx) -> int:
    if not tr or rx is None:
        return 0
    text = " ".join(t for s, e, t in tr.get("segments") or [] if e >= start and s <= end).lower()
    return len(rx.findall(text))


def _speech_rx(pack: dict) -> dict:
    import re
    out = {}
    for k, words in (pack.get("speech_categories") or {}).items():
        out[k] = re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])") if words else None
    return out


def score_vibes(m: dict, screen: dict | None, mix: dict, tr: dict | None, srx: dict) -> None:
    """Decide if a moment is romance/spicy or emotional from three independent clues:
    what's ON SCREEN (local CLIP model), what Kaustehh SAYS (transcript), and how CHAT reacts."""
    vibes = {}
    for k in VIBES:
        clues = {}
        if screen and screen.get(k) is not None:
            v = (float(screen[k]) - SCREEN_FLOOR[k]) / 0.3
            if v > 0:
                clues["screen"] = min(1.0, v)
        hits = _speech_hits(tr, m["start"], m["end"], srx.get(k))
        if hits:
            # Captions also contain the GAME characters' lines ("sorry", "baby"…), so words alone stay below
            # the 0.5 bar: they only tip a moment over together with the screen or chat.
            clues["talk"] = min(0.45, 0.15 * hits)
        c = float((mix or {}).get(k, 0))
        if c >= 1:
            clues["chat"] = min(1.0, c / 4.0)
        strength = _noisy_or(clues.values())
        if strength > 0:
            vibes[k] = {"strength": round(strength, 2), "from": sorted(clues, key=lambda x: -clues[x])}
    m["vibes"] = vibes
    best = max(vibes, key=lambda k: vibes[k]["strength"], default=None)
    m["vibe"] = best if best and vibes[best]["strength"] >= 0.5 else None
    m["spicy"] = m["vibe"] == "romance"
    if m["vibe"]:
        m["category"] = m["vibe"]
        src = {"screen": "on screen", "talk": "his talk", "chat": "chat"}
        chip = f"{VIBE_CHIP[m['vibe']]} " + " + ".join(src[s] for s in vibes[m["vibe"]]["from"])
        m["why"] = [chip] + [w for w in (m.get("why") or []) if not w.startswith(VIBE_CHIP[m["vibe"]])][:3]


def nominate_vibe_moments(moments: list[dict], hs: np.ndarray, zs: dict, weights: dict, duration: float,
                          opts: dict, curves: dict, seg_s, seg_e, per_kind: int = 4) -> list[dict]:
    """Romance and emotional scenes are often QUIET, so the hype curve can miss them. Add the strongest
    scenes from the screen check / chat / talk as extra candidates (they still have to prove themselves)."""
    added = []
    min_len = float(opts.get("min_len", 15))
    max_len = float(opts.get("max_len", 60))
    target = float(opts.get("target_len") or (min_len + max_len) / 2)
    for kind in VIBES:
        curve = curves.get(kind)
        if curve is None or not len(curve):
            continue
        sm = fusion.smooth(np.asarray(curve, np.float32), 9)
        for p in fusion._peaks(sm, per_kind * 3, int(max(min_len, 25)), 0.5)[: per_kind * 3]:
            s, e = fusion.shape_window(p, hs, duration, min_len, max_len, target, seg_s, seg_e)
            if any(min(e, m["end"]) - max(s, m["start"]) > 0.35 * min(e - s, m["end"] - m["start"])
                   for m in moments + added):
                continue
            sigs = fusion.signals_at(zs, p)
            added.append({"peak": float(p), "start": s, "end": e, "hype": round(float(hs[p]), 3) if p < len(hs) else 0.0,
                          "signals": sigs, "why": fusion.why_chips(sigs, weights), "nominated": kind})
            if sum(1 for a in added if a["nominated"] == kind) >= per_kind:
                break
    return added


def _window_source(p: dict, settings: dict, log=None) -> tuple[str, list[str]]:
    """Where to read sharper frames for the screen check: a 360p stream link, or the local file."""
    src = p["source"]
    if src["kind"] == "local":
        return src["path"], []
    st = ingest.resolve(src["url"], settings, max_height=360, video_only=True, log=log)[0]
    args = ingest._input_args(st, 0.0)
    return st["url"], args[: args.index("-ss")]


def check_screens(p: dict, moments: list[dict], settings: dict, job, scan: dict | None) -> dict[str, dict]:
    """Sharper (360p) screen check of the moments most likely to be shared; falls back to the quick scan."""
    out: dict[str, dict] = {}
    if scan:
        for m in moments:
            a, b = int(m["start"]), int(m["end"]) + 1
            out[m["id"]] = {k: float(np.max(scan["scene_" + k][a:b])) if b > a else 0.0 for k in VIBES}
    todo = sorted(moments, key=lambda m: (not m.get("nominated"), -m.get("hype", 0)))[:24]
    try:
        source, hdr = _window_source(p, settings, job.log)
    except Exception as e:
        job.log(f"Screen check: couldn't open the stream in 360p ({str(e)[:150]}) — using the quick scan only.")
        return out
    from .signals import vision
    done = 0

    def one(m):
        return m["id"], vision.check_window(source, m["start"], m["end"], headers=hdr, cancel=job.cancel)

    with ThreadPoolExecutor(max_workers=3) as ex:
        for fut in [ex.submit(one, m) for m in todo]:
            try:
                mid, res = fut.result()
                if res.get("frames"):
                    out[mid] = {k: res[k] for k in VIBES}   # the sharper look replaces the quick scan
            except Cancelled:
                raise
            except Exception as e:
                job.log(f"Screen check skipped one moment: {str(e)[:150]}")
            done += 1
            job.progress(done / len(todo), f"Checked the screen for {done} of {len(todo)} moments")
    return out


def auto_hook(tr: dict | None, peak: float, speech_rx: list[str]) -> str:
    """No-AI hook: the most excited thing the streamer says around the peak (max 7 words)."""
    if not tr:
        return ""
    import re
    rx = re.compile(r"(?<![a-z0-9])(?:" + "|".join(speech_rx) + r")(?![a-z0-9])") if speech_rx else None
    best, best_score = "", -1.0
    for s, e, text in tr["segments"]:
        if e < peak - 8 or s > peak + 4 or len(text.split()) < 2:
            continue
        score = (len(rx.findall(text.lower())) * 2 if rx else 0) + text.count("!") - abs((s + e) / 2 - peak) / 10
        if score > best_score:
            best, best_score = text, score
    words = best.replace("[", "").replace("]", "").split()
    return " ".join(words[:7]).strip(" ,.")


def listen_to_moments(moments: list[dict], audio_path, settings: dict, job, limit: int = 25) -> dict | None:
    """Transcribe only the top moments (not the whole stream) in the chosen caption language — fast on CPU,
    and gives every moment a readable snippet and hook in Hinglish/English."""
    mode = settings.get("caption_language", "hinglish")
    # the hypest moments, plus every romance/emotional candidate (quiet, but his words decide them)
    top = sorted(moments, key=lambda m: (not m.get("nominated"), -m.get("hype", 0)))
    top = [m for m in top if m.get("nominated")][:8] + [m for m in top if not m.get("nominated")][:limit]
    job.stage("listen", f"Listening to the top {len(top)} moments ({mode} captions)…")
    words, segs = [], []
    for i, m in enumerate(top):
        job.check()
        s = max(0.0, m["start"] - 2.0)
        try:
            res = whisper.transcribe(audio_path, settings.get("whisper_model", "small"),
                                     settings.get("whisper_device", "cpu"), mode, cancel=job.cancel,
                                     start=s, length=(m["end"] + 2.0) - s)
        except Cancelled:
            raise
        except Exception as e:
            job.log(f"Whisper skipped one moment: {str(e)[:200]}")
            continue
        words += [[round(a + s, 3), round(b + s, 3), w] for a, b, w in res["words"]]
        segs += [[round(a + s, 3), round(b + s, 3), t] for a, b, t in res["segments"]]
        job.progress((i + 1) / len(top), f"Listened to {i + 1} of {len(top)} moments")
    if not words:
        return None
    words.sort(key=lambda w: w[0])
    segs.sort(key=lambda x: x[0])
    job.log(f"Transcribed {len(top)} moments ({mode}): {len(words):,} words")
    return {"words": words, "segments": segs, "partial": True, "mode": mode}


def _plain_text(tr: dict | None, start: float, end: float, limit: int = 320) -> str:
    if not tr:
        return ""
    return " ".join(t for s, e, t in tr["segments"] if e >= start and s <= end)[:limit]


def repair_foreign_text(project: dict) -> bool:
    """Streams analyzed before the caption-language fix can hold Bengali/Arabic text (from YouTube's
    misdetected auto-captions) in their saved hooks, titles and snippets. Swap those for English fallbacks
    once, so nothing foreign shows up or gets rendered. Returns True if the stream should be re-analyzed
    to get proper Hinglish hooks."""
    pid = project["id"]
    tr = store.read_json(store.project_dir(pid) / "transcript.json")
    stale = bool(tr) and trmod.english_only(tr) is None
    pack = load_gamepack(get_settings().get("game_pack"))
    labels = {c["id"]: c["label"] for c in pack["categories"]}

    def fallback(m):
        return f"{labels.get((m or {}).get('category'), 'Hype')} moment — {channel.creator(project.get('source'))['name']}"

    moments = store.load_moments(pid)
    if any(trmod.is_foreign(m.get(k)) for m in moments for k in ("snippet", "auto_hook", "auto_title")):
        def fix(ms):
            for m in ms:
                if trmod.is_foreign(m.get("snippet")):
                    m["snippet"] = ""
                if trmod.is_foreign(m.get("auto_hook")):
                    m["auto_hook"] = ""
                if trmod.is_foreign(m.get("auto_title")):
                    m["auto_title"] = fallback(m)
        store.update_moments(pid, fix)
        moments = store.load_moments(pid)
        stale = True
    by_id = {m["id"]: m for m in moments}
    for c in store.list_clips(pid):
        hook = ((c.get("edit") or {}).get("hook") or {}).get("text")
        words = (c.get("edit") or {}).get("words_override") or []
        meta_bad = any(trmod.is_foreign(v) for v in (c.get("meta") or {}).values() if isinstance(v, str))
        if not (trmod.is_foreign(c.get("title")) or trmod.is_foreign(hook) or meta_bad
                or any(trmod.is_foreign(w[2]) for w in words)):
            continue
        m = by_id.get(c.get("moment_id"))

        def fixc(cl, m=m):
            if trmod.is_foreign(cl.get("title")):
                cl["title"] = fallback(m)
            ed = cl.setdefault("edit", {})
            if trmod.is_foreign((ed.get("hook") or {}).get("text")):
                ed["hook"]["text"] = ""
            if any(trmod.is_foreign(w[2]) for w in ed.get("words_override") or []):
                ed["words_override"] = None
            if cl.get("meta"):
                cl["meta"] = compose._meta(project, cl, m)
            cl["needs_rerender"] = True
        store.update_clip(pid, c["id"], fixc)
        stale = True
    return stale


def load_context(project: dict, lexicon) -> dict:
    pdir = store.project_dir(project["id"])
    chat_path = pdir / "source" / "chat.live_chat.json"
    msgs = chatmod.parse_live_chat(chat_path) if chat_path.exists() else []
    return {"chat": msgs, "transcript": trmod.english_only(store.read_json(pdir / "transcript.json")), "lexicon": lexicon,
            "chat_lag": int((project.get("signals") or {}).get("chat_lag") or 0)}


# --------------------------------------------------------------------------- analysis job

def run_analysis(job) -> None:
    pid = job.pid
    settings = get_settings()
    pack = load_gamepack(settings.get("game_pack"))
    lexicon = chatmod.Lexicon(pack["chat_lexicon"])
    p = store.load_project(pid)
    opts = p["options"]
    pdir = store.project_dir(pid)
    work = pdir / "source"
    work.mkdir(parents=True, exist_ok=True)
    src = p["source"]
    t0 = time.time()
    # Start clean: an old transcript may be in the wrong language (YouTube once heard Hinglish as Arabic).
    (pdir / "transcript.json").unlink(missing_ok=True)
    for old in work.glob("captions*.*"):
        old.unlink(missing_ok=True)

    # 1) what is this video?
    if src["kind"] == "url":
        job.stage("probe", "Reading the stream's info…")
        info = ingest.probe(src["url"], settings, log=job.log)
        who = channel.creator(info)
        if not who["own"]:
            job.log(f"This stream is from {who['name']} ({who['handle']}), not {channel.CHANNEL['name']} — clipping it anyway. "
                    "Make sure you have the creator's permission before posting their clips.")
        if info["live_status"] == "is_live":
            raise ingest.IngestError(
                f"\"{info['title']}\" is LIVE right now. Januzz analyzes finished streams: come back when it has "
                "ended and YouTube has processed the VOD (usually within a few hours), then click Re-analyze.")
        if info["live_status"] == "is_upcoming":
            raise ingest.IngestError("This stream hasn't started yet. Analyze it after it has ended.")
        if not info["duration"]:
            raise ingest.IngestError("Couldn't read the video length.")
        if info["live_status"] == "post_live":
            job.log("The stream just ended — YouTube may still be processing it, so chat replay or parts of the "
                    "video can be missing for a few hours.")
        src = info
        store.update_project(pid, lambda o: o.update(source=src, title=src["title"]))
        p["source"] = src
        job.log(f"{src['title']} · {src['channel']} · {_fmt(src['duration'])} · heatmap: "
                f"{'yes' if src['heatmap'] else 'no'} · chat replay: {'yes' if src['has_live_chat'] else 'no'} · "
                f"captions: {src['caption'][1] if src['caption'] else 'none'}")
    duration = float(src["duration"])

    # 2) light downloads (never the full HD video)
    paths: dict[str, Path | None] = {}
    comments: list[dict] = []
    cam_box = None
    if src["kind"] == "url":
        job.stage("download", "Downloading chat, captions, audio and a tiny 144p copy (not the HD video)…")
        tasks = {"audio": 2.0}
        if opts["chat"] and src.get("has_live_chat"):
            tasks["chat"] = 4.0
        if opts["captions"] and src.get("caption"):
            tasks["captions"] = 0.3
        if opts["comments"] and (src.get("extractor") or "").lower().startswith("youtube"):
            tasks["comments"] = 0.7
        if opts["visual"]:
            tasks["video"] = 2.0
            tasks["webcam"] = 0.3
        prog = Progress(job, tasks, "Downloading")

        def fetch(name):
            if name == "webcam":
                return find_webcam(p, duration, settings, job.log)
            if name == "chat":
                return ingest.download_chat(src["url"], work, settings, duration, log=job.log, cancel=job.cancel,
                                            on_frac=prog.fn("chat"))
            if name == "captions":
                return ingest.download_captions(src["url"], tuple(src["caption"]), work, settings, log=job.log,
                                                cancel=job.cancel)
            if name == "comments":
                return ingest.fetch_comments(src["url"], settings, 400, log=job.log)
            if name == "audio":
                return ingest.download_audio(src["url"], work, settings, log=job.log, cancel=job.cancel,
                                             on_frac=prog.fn("audio"))
            return ingest.download_proxy(src["url"], work, settings, log=job.log, cancel=job.cancel,
                                         on_frac=prog.fn("video"))

        with ThreadPoolExecutor(max_workers=len(tasks)) as ex:
            futures = {name: ex.submit(fetch, name) for name in tasks}
            for name, f in futures.items():
                try:
                    res = f.result()
                    prog.fn(name)(1.0)
                    if name == "comments":
                        comments = res or []
                    elif name == "webcam":
                        cam_box = res
                    else:
                        paths[name] = res
                except Cancelled:
                    job.cancel.set()
                    raise
                except Exception as e:
                    if name == "audio":
                        job.cancel.set()
                        raise
                    job.log(f"Skipped {name}: {str(e)[:300]}")
    else:
        paths["audio"] = Path(src["path"])
        paths["video"] = Path(src["path"]) if opts["visual"] else None
        if opts["visual"]:
            try:
                cam_box = find_webcam(p, duration, settings, job.log)
            except Exception as e:
                job.log(f"Skipped webcam detection: {str(e)[:200]}")
        if opts["captions"] and whisper.available() and not (pdir / "transcript.json").exists():
            if duration <= LOCAL_TRANSCRIBE_LIMIT:
                job.stage("transcribe", f"Transcribing speech with Whisper ({settings.get('whisper_model')}) — "
                                        "this can take a few minutes on CPU…")
                tr_local = whisper.transcribe(src["path"], settings.get("whisper_model", "small"),
                                              settings.get("whisper_device", "cpu"),
                                              settings.get("caption_language", "hinglish"), cancel=job.cancel,
                                              on_frac=job.progress, duration=duration)
                store.write_json(pdir / "transcript.json", tr_local)
            else:
                job.log("Video is longer than 45 min — skipping full transcription (captions are still made per clip).")

    # 3) per-second signals
    job.stage("signals", "Listening for the streamer's voice, measuring his webcam, the game and chat…")
    raw: dict[str, np.ndarray] = {}
    extra: dict[str, np.ndarray] = {}
    sp = Progress(job, {"audio": 1.0, "voice": 4.0, "video": 1.0 if paths.get("video") else 0.0}, "Analyzing")
    his_voice = None
    with ThreadPoolExecutor(max_workers=3) as ex:
        fa = ex.submit(media.loudness, paths["audio"], duration, job.cancel, sp.fn("audio"))
        fvo = ex.submit(voicemod.analyze, paths["audio"], duration, job.cancel, sp.fn("voice"), job.log)
        fv = (ex.submit(media.motion, paths["video"], duration, job.cancel, sp.fn("video"), cam_box)
              if paths.get("video") else None)
        raw["loudness"] = fa.result()
        try:
            vres = fvo.result()
            for k in ("voice", "excitement", "laugh", "scream"):
                if k in vres:
                    raw[k] = vres[k]
            his_voice = vres.get("streamer")
            if his_voice is not None:          # who talks when — the story cut reads these later
                extra["his"] = np.asarray(his_voice, np.float32)
                if vres.get("game") is not None:
                    extra["game_talk"] = np.asarray(vres["game"], np.float32)
            info = vres.get("info") or {}
            energy = {"laughs": int(info.get("laughs", 0)), "screams": int(info.get("screams", 0)),
                      "his_talk": round(float(info.get("his", info.get("talking", 0))), 3)}
            energy["calm"] = bool(info.get("sounds")) and energy["laughs"] + energy["screams"] < 3
            store.update_project(pid, lambda o: o.update(energy=energy))
            msg = f"Streamer voice: someone talks {info.get('talking', 0) * 100:.0f}% of the stream"
            if "his" in info:
                msg += (f" — {channel.creator(src)['name']} {info['his'] * 100:.0f}%, game characters "
                        f"{info['game'] * 100:.0f}% (cutscene dialogue is ignored)")
            msg += f" · heard {info.get('laughs', 0)} s of laughing, {info.get('screams', 0)} s of screaming/shouting"
            job.log(msg + ("" if "voice" in vres else " — too little of his voice, using overall sound instead"))
        except Cancelled:
            raise
        except Exception as e:
            job.log(f"Skipped streamer-voice analysis: {str(e)[:200]}")
        if fv is not None:
            try:
                raw["motion"], _scene, cam_motion = fv.result()
                if cam_motion is not None:
                    raw["cam_action"] = cam_motion
            except Cancelled:
                raise
            except Exception as e:
                job.log(f"Skipped on-screen action: {str(e)[:200]}")
    if "cam_action" in raw and his_voice is not None and float(his_voice.sum()) > 20:
        # webcam movement only counts around HIS voice: real reactions come with sound, while credits or
        # full-screen game footage covering the webcam spot never do
        near = np.convolve(fit_len(his_voice, len(raw["cam_action"])), np.ones(7, np.float32), mode="same") > 0
        cm = raw["cam_action"]
        raw["cam_action"] = np.where(near, cm, np.minimum(cm, float(np.median(cm)))).astype(np.float32)
    msgs = []
    if paths.get("chat"):
        msgs = chatmod.parse_live_chat(paths["chat"])
        cs = chatmod.chat_series(msgs, duration, lexicon)
        for k in ("chat_rate", "chat_users", "chat_emotion", "chat_paid"):
            raw[k] = cs[k]
        extra.update({k: v for k, v in cs.items() if k.startswith("cat_")})
        job.log(f"Chat replay: {len(msgs):,} messages")
    hm = crowd.heatmap_series(src.get("heatmap") or [], duration)
    if hm is not None:
        raw["heatmap"] = hm
    if comments:
        cser, mentions = crowd.comment_series(comments, duration)
        job.log(f"Comments: read {len(comments)}, found {mentions} timestamp mentions")
        if cser is not None:
            raw["comments"] = cser
    tr = None
    if paths.get("captions"):
        tr = trmod.load(paths["captions"])
        if tr:
            store.write_json(pdir / "transcript.json", tr)
            job.log(f"Captions: {len(tr['words']):,} words")
    if tr is None:
        tr = trmod.english_only(store.read_json(pdir / "transcript.json"))
    if tr:
        sp_series = trmod.speech_series(tr, duration, pack.get("speech_words", []))
        if sp_series is not None and his_voice is not None and float(his_voice.sum()) > 20:
            # captions also contain the game characters' lines — count excited words only when HE talks
            near = np.convolve(fit_len(his_voice, len(sp_series)), np.ones(5, np.float32), mode="same") > 0
            sp_series = sp_series * near
        if sp_series is not None and float(sp_series.max()) > 0:
            raw["speech"] = sp_series
    np.savez_compressed(pdir / "signals.npz", **{k: np.asarray(v, np.float32) for k, v in {**raw, **extra}.items()})

    # 4) hype curve → moments
    job.stage("moments", "Finding the hype peaks…")
    weights = settings["weights"]
    zs, meta = fusion.normalize(raw, duration)
    if not zs:
        raise RuntimeError("No usable signals were found in this video (is the audio silent?).")
    seg_s, seg_e = trmod.boundaries(tr)
    moments, hype = fusion.find_moments(zs, weights, duration, opts, seg_s, seg_e)
    np.savez_compressed(pdir / "signals_z.npz", **{"z_" + k: v for k, v in zs.items()})
    lag = int(meta.get("chat_lag") or 0)

    # 4b) romance / spicy & emotional scenes: quick screen scan of the whole stream + chat + words
    scan = None
    if settings.get("scene_check", True) and paths.get("video") and opts["visual"]:
        from .signals import vision
        if vision.available():
            job.stage("scenes", "Checking the screen for romance/spicy & emotional scenes (free local model)…")
            try:
                scan = vision.scan(paths["video"], duration, cancel=job.cancel, on_frac=job.progress)
            except Cancelled:
                raise
            except Exception as e:
                job.log(f"Skipped the screen check: {str(e)[:200]}")
    srx = _speech_rx(pack)
    curves = {}
    for k in VIBES:
        parts = []
        if scan:
            parts.append(np.clip((scan["scene_" + k] - SCREEN_FLOOR[k]) / 0.3, 0, 1))
        if ("cat_" + k) in extra:
            c = fusion._shift_earlier(np.asarray(extra["cat_" + k], np.float32), lag)
            parts.append(np.clip(fusion.smooth(c, 20) * 20 / 4.0, 0, 1))
        if tr and not tr.get("partial") and srx.get(k):
            hits = np.zeros(len(hype), np.float32)
            for s, e, text in tr["segments"]:
                n_hits = len(srx[k].findall(text.lower()))
                if n_hits and int(s) < len(hits):
                    hits[int(s)] += n_hits
            parts.append(0.45 * np.clip(fusion.smooth(hits, 20) * 20 / 3.0, 0, 1))  # never nominates alone
        if parts:
            curves[k] = np.max(np.stack([fit_len(x, len(hype)) for x in parts]), axis=0)
    extra_moments = nominate_vibe_moments(moments, hype, zs, weights, duration, opts, curves, seg_s, seg_e)
    if extra_moments:
        job.log(f"Added {len(extra_moments)} romance/emotional candidates that were quieter than the hype peaks")
        moments += extra_moments

    if tr is None and opts["captions"] and whisper.available() and moments:
        tr = listen_to_moments(moments, paths["audio"], settings, job, limit=min(25, max(12, opts["clips"] * 2)))
        if tr:
            store.write_json(pdir / "transcript.json", tr)
    for i, m in enumerate(moments, 1):
        m["id"] = f"m{i:02d}"
    screens = {}
    if scan is not None:
        job.stage("scenes", "Taking a sharper look at the best moments' screens…")
        screens = check_screens(p, moments, settings, job, scan)
    for m in moments:
        mix = chatmod.category_mix(extra, m["start"] + lag, m["end"] + lag) if extra else {}
        m["chat_mix"] = {k: int(v) for k, v in mix.items() if v}
        m["category"] = guess_category(mix, m["signals"])
        if screens.get(m["id"]):
            m["screen"] = {k: round(float(v), 3) for k, v in screens[m["id"]].items()}
        score_vibes(m, screens.get(m["id"]), mix, tr, srx)
        m["snippet"] = _plain_text(tr, m["start"], m["end"])
        m["auto_hook"] = auto_hook(tr, m["peak"], pack.get("speech_words", []))
        cat = next((c for c in pack["categories"] if c["id"] == m["category"]), None)
        emoji = {"funny": " 😂", "romance": " 😍", "emotional": " 🥺"}.get(m["category"], "")
        m["auto_title"] = (f"{m['auto_hook']}{emoji}" if m["auto_hook"] else "") \
            or f"{cat['label'] if cat else 'Hype'} moment — {channel.creator(src)['name']}"
        m["chat_sample"] = ([[round(t - lag, 1), text] for t, text in
                             chatmod.sample(msgs, m["start"] + lag, m["end"] + lag, lexicon, 8)] if msgs else [])
    stories = story.group(moments, duration)      # moments of one event → one story (condensed at render)
    fusion.rank(moments, weights)
    store.save_moments(pid, moments)
    multi = [s for s in stories if len(s["members"]) > 1]
    if multi:
        job.log(f"Stories: {len(multi)} events with several highlights (e.g. "
                f"{_fmt(multi[0]['start'])}–{_fmt(multi[0]['end'])}) — each becomes one reel that tells the whole story")
    store.update_project(pid, lambda o: o.update(signals=meta, counts={"moments": len(moments), "chat": len(msgs),
                                                                         "comments": len(comments)}))
    job.log(f"Found {len(moments)} candidate moments · signals used: {', '.join(meta['available'])}"
            + (f" · chat delay {lag}s" if msgs else ""))
    nv = {k: sum(1 for m in moments if m.get("vibe") == k) for k in VIBES}
    if any(nv.values()):
        job.log(f"Moment types: {nv['romance']} romance/spicy (⚠ may be age-restricted) · {nv['emotional']} emotional")

    # 5) AI judge
    if opts["ai"] and moments:
        count = int(opts.get("judge_count") or settings.get("judge_count") or 20)
        job.stage("judge", f"AI ({judgemod.describe(settings)}) is reviewing the top {min(count, len(moments))} moments…")
        ctx = {"chat": msgs, "transcript": tr, "lexicon": lexicon, "chat_lag": lag}
        res = judgemod.judge_moments(p, moments, ctx, settings, job, count, float(settings.get("budget_usd") or 3.0),
                                     on_update=lambda: _merge_save(pid, moments))
        _merge_save(pid, moments)
        store.update_project(pid, lambda o: o.update(ai_cost=round(float(o.get("ai_cost") or 0) + res["cost"], 5),
                                                     ai={**res, "model": judgemod.describe(settings)}))

    # 6) rank (+ uniqueness across all your streams)
    job.stage("rank", "Ranking and checking what's unique across your streams…")
    try:
        novelty.recompute()
    except Exception as e:
        job.log(f"Uniqueness check skipped: {str(e)[:200]}")
    store.update_moments(pid, lambda ms: fusion.rank(ms, weights, opts["spoilers"] == "hide"))
    store.update_project(pid, lambda o: o.update(analyzed=time.time(), analysis_seconds=round(time.time() - t0, 1)))
    job.log(f"Analysis finished in {time.time() - t0:.0f}s")


# --------------------------------------------------------------------------- other jobs

def run_judge_more(job, count: int) -> None:
    pid = job.pid
    settings = get_settings()
    pack = load_gamepack(settings.get("game_pack"))
    p = store.load_project(pid)
    ctx = load_context(p, chatmod.Lexicon(pack["chat_lexicon"]))
    moments = store.load_moments(pid)
    for m in moments:
        m.pop("judge_error", None)
    order = sorted([m for m in moments if not m.get("judge")], key=lambda m: -m.get("score", 0))
    if not order:
        job.log("Every moment has already been reviewed.")
        return
    job.stage("judge", f"AI ({judgemod.describe(settings)}) is reviewing {min(count, len(order))} more moments…")
    res = judgemod.judge_moments(p, order, ctx, settings, job, count, float(settings.get("budget_usd") or 3.0),
                                 on_update=lambda: _merge_save(pid, moments))
    _merge_save(pid, moments, JUDGE_FIELDS)
    store.update_project(pid, lambda o: o.update(ai_cost=round(float(o.get("ai_cost") or 0) + res["cost"], 5)))
    try:
        novelty.recompute()
    except Exception as e:
        job.log(f"Uniqueness check skipped: {str(e)[:200]}")
    weights = settings["weights"]
    store.update_moments(pid, lambda ms: fusion.rank(ms, weights, p["options"].get("spoilers") == "hide"))


def run_render(job, cid: str) -> None:
    compose.render_clip(store.load_project(job.pid), cid, get_settings(), job)


def ensure_stories(project: dict) -> bool:
    """Streams analyzed before story cuts existed: group their moments into stories now (instant).
    Returns True if the moments changed."""
    pid = project["id"]
    ms = store.load_moments(pid)
    if not ms or all(m.get("story") for m in ms):
        return False
    weights = get_settings()["weights"]
    dur = float((project.get("source") or {}).get("duration") or 0)
    hide = (project.get("options") or {}).get("spoilers") == "hide"

    def apply(moments):
        story.group(moments, dur)
        fusion.rank(moments, weights, hide)
    store.update_moments(pid, apply)
    return True


def story_plan(project: dict, start: float, end: float, target="auto", keep=None, drop=None,
               hook: bool = True, hook_len: float = 2.0) -> dict:
    """The story cut for a range, for the editor (the render makes exactly the same one)."""
    moments = store.load_moments(project["id"])
    members = [m for m in moments if start <= float(m.get("peak", -1)) <= end]
    hl = min(3.0, max(1.0, float(hook_len or 2.0))) if hook else 0.0
    p = story.plan(project, start, end, members, target=target, keep=keep, drop=drop, hook_len=hl)
    p["hook_len"] = hl
    p["summary"] = story.describe(p)
    return p


def rerank(pid: str) -> list[dict]:
    p = store.load_project(pid)
    weights = get_settings()["weights"]
    return store.update_moments(pid, lambda ms: fusion.rank(ms, weights, (p or {}).get("options", {}).get("spoilers") == "hide"))


# --------------------------------------------------------------------------- chart + facecam

LANES = [("hype", "Hype"), ("laugh", "He laughs"), ("scream", "He screams"), ("voice", "Streamer voice"), ("excitement", "Streamer hype"), ("cam_action", "Webcam reaction"),
         ("chat_rate", "Chat speed"), ("chat_emotion", "Chat reactions"), ("heatmap", "Most replayed"),
         ("comments", "Comment timestamps"), ("speech", "Excited words"), ("loudness", "Game & overall sound"),
         ("motion", "Game action")]


def chart(pid: str, max_points: int = 1600) -> dict | None:
    zf = store.project_dir(pid) / "signals_z.npz"
    if not zf.exists():
        return None
    with np.load(zf) as z:
        zs = {f[2:]: z[f] for f in z.files if f.startswith("z_")}
    if not zs:
        return None
    n = len(next(iter(zs.values())))
    step = max(1, math.ceil(n / max_points))
    weights = get_settings()["weights"]
    lanes = []
    for key, label in LANES:
        arr = fusion.hype_curve(zs, weights) if key == "hype" else zs.get(key)
        if arr is None:
            continue
        pad = (-len(arr)) % step
        pooled = np.pad(arr, (0, pad), mode="edge").reshape(-1, step).max(axis=1)
        vals = np.clip((pooled + 1.0) / 7.0, 0, 1)
        lanes.append({"key": key, "label": label, "values": [round(float(v), 3) for v in vals]})
    return {"duration": n, "step": step, "lanes": lanes}


def find_webcam(p: dict, duration: float, settings: dict, log=None) -> dict | None:
    """The streamer's webcam box (for 'Webcam reaction'), from a few 720p frames spread over the stream.
    Reuses a box found earlier for this stream."""
    if (p.get("facecam") or {}).get("w"):
        return p["facecam"]
    fdir = store.project_dir(p["id"]) / "frames"
    frames = []
    for i, f in enumerate((0.2, 0.35, 0.5, 0.65, 0.8, 0.9)):
        out = fdir / f"webcam_{i}.jpg"
        try:
            ingest.grab_frame(p, max(1.0, duration * f), out, settings, max_height=720, log=log)
            frames.append(out)
        except Cancelled:
            raise
        except Exception:
            continue
    if not frames:
        return None
    box = facecam.detect(frames)
    if box:
        store.update_project(p["id"], lambda o: o.update(facecam=box))
        if log:
            log(f"Found the webcam at x {box['x']:.0%}, y {box['y']:.0%} ({box['w']:.0%} wide) — measuring his reactions in it")
    elif log:
        log("No fixed webcam found in this stream — skipping 'Webcam reaction'")
    return box


def detect_facecam(pid: str) -> dict | None:
    p = store.load_project(pid)
    settings = get_settings()
    moments = store.load_moments(pid)
    duration = float(p["source"]["duration"])
    times = [m["peak"] for m in sorted(moments, key=lambda m: -m.get("score", 0))[:4]]
    times += [duration * f for f in (0.15, 0.4, 0.65, 0.85)]
    frames = []
    fdir = store.project_dir(pid) / "frames"
    for i, t in enumerate(times[:8]):
        out = fdir / f"facecam_{i}.jpg"
        try:
            ingest.grab_frame(p, min(max(1.0, t), max(1.0, duration - 1)), out, settings, max_height=720)
            frames.append(out)
        except Exception:
            continue
    if not frames:
        raise facecam.FacecamError("Couldn't grab frames from the video.")
    box = facecam.detect(frames)
    store.update_project(pid, lambda o: o.update(facecam=box))
    return box
