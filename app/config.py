"""Paths, user settings and constants.

Code lives wherever this folder is. Everything heavy (downloads, renders, settings)
lives in JANUZZ_HOME (default: C:\\Users\\<you>\\Januzz) so it stays out of
OneDrive and other synced folders.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
WEB_DIR = ROOT_DIR / "web"
GAMEPACK_DIR = APP_DIR / "gamepacks"

HOME = Path(os.environ.get("JANUZZ_HOME") or (Path.home() / "Januzz"))
DATA_DIR = HOME / "data"            # ffmpeg runs with this as its working folder
PROJECTS_DIR = DATA_DIR / "projects"
FONTS_DIR = DATA_DIR / "fonts"
SETTINGS_FILE = HOME / "settings.json"

HOST = os.environ.get("JANUZZ_HOST", "127.0.0.1")
PORT = int(os.environ.get("JANUZZ_PORT", "8766"))

# Januzz's home channel: its streams fill the home page, and its handle + face logo brand the clips.
# Links from ANY other YouTube channel work too — those clips credit that channel's own @handle.
CHANNEL = {
    "name": "Kaustehh",
    "handle": "@Kaustehh",
    "id": "UC_2il7r-t_st4PPtYNgb1rg",
    "url": "https://www.youtube.com/@Kaustehh",
}

# How much each signal counts in the hype score (editable in Settings).
# Tuned for a small, growing channel: little chat and usually no "Most replayed" yet,
# so the streamer's own voice and the game action count for more.
# Streamer first (~50%): what makes a reel go viral is HIM — shouting, hype, laughing, reacting on camera.
# Crowd ~35% (chat, most replayed, comments). Game sound and on-screen action only ~15%.
DEFAULT_WEIGHTS = {
    "laugh": 1.7,          # he laughs (sound recognition, only around HIS voice)
    "scream": 1.6,         # he screams / shouts / yells / gasps
    "excitement": 1.5,     # his voice gets louder, higher and more intense than normal
    "voice": 1.1,          # he talks loud (his voice only — game characters are recognised and ignored)
    "cam_action": 0.5,     # he moves a lot on his webcam (only counts around his voice)
    "speech": 0.5,         # excited words he says
    "chat_rate": 0.6,      # messages per second
    "chat_users": 0.4,     # different people chatting per second
    "chat_emotion": 0.8,   # laugh / hype / shock / fail / romance emotes and words
    "chat_paid": 0.2,      # Super Chats, memberships, gifts
    "heatmap": 0.7,        # YouTube "Most replayed"
    "comments": 0.5,       # comments that mention a timestamp
    "loudness": 0.5,       # overall sound — mostly the game (explosions, music)
    "motion": 0.4,         # action in the game picture
}
WEIGHTS_VERSION = 3        # bump when the defaults change in a way old saved weights should not override

SIGNAL_LABELS = {
    "laugh": "😂 He laughs",
    "scream": "😱 He screams",
    "voice": "Streamer shouting",
    "excitement": "Streamer hype",
    "cam_action": "Webcam reaction",
    "speech": "Excited words",
    "chat_rate": "Chat speed",
    "chat_users": "Chatters",
    "chat_emotion": "Chat reactions",
    "chat_paid": "Super Chats",
    "heatmap": "Most replayed",
    "comments": "Comment timestamps",
    "loudness": "Game & overall sound",
    "motion": "Game action",
}

DEFAULT_SETTINGS = {
    # AI judge — optional. Off by default: Januzz makes clips from the signals alone.
    "ai_provider": "none",                 # none | anthropic | openai_compat
    "ai_preset": "none",                   # which provider preset the Settings page shows
    "anthropic_api_key": "",
    "ai_model": "claude-opus-5-5",
    "ai_effort": "medium",                 # low | medium | high
    "openai_base_url": "",                 # Gemini / OpenAI / Ollama / OpenRouter (OpenAI-compatible)
    "openai_api_key": "",
    "openai_model": "",
    "openai_vision": True,
    "judge_count": 20,                     # how many top moments the AI looks at
    "budget_usd": 3.0,                     # max AI spend per analysis
    # Voice-over
    "tts_engine": "edge",                  # edge | elevenlabs | windows
    "tts_voice": "en-US-AndrewNeural",
    "elevenlabs_api_key": "",
    "elevenlabs_voice_id": "",
    # Captions
    "whisper_model": "small",              # tiny | base | small | medium | large-v3-turbo (analysis: listening to moments)
    "caption_model": "medium",             # the clip's own captions — medium writes Hinglish much better, same speed
    "whisper_device": "cpu",               # cpu | cuda
    "caption_language": "hinglish",        # hinglish (English letters) | english (translated) | original
    # Rendering
    "encoder": "auto",                     # auto | libx264 | h264_qsv | h264_nvenc | h264_amf
    # Downloading
    "cookies_file": "",
    "cookies_from_browser": "",            # chrome | edge | firefox (only if YouTube asks you to sign in)
    # Scoring
    "weights": copy.deepcopy(DEFAULT_WEIGHTS),
    "weights_version": WEIGHTS_VERSION,
    "scene_check": True,                   # free local model looks for romance/spicy & emotional scenes
    "game_pack": "kaustehh",
}

# Any OpenAI-compatible API works; these fill in the base URL for you in Settings.
AI_PRESETS = [
    {"id": "none", "label": "No AI — clip from signals only (default)", "provider": "none"},
    {"id": "anthropic", "label": "Claude (Anthropic)", "provider": "anthropic"},
    {"id": "openai", "label": "OpenAI (GPT)", "provider": "openai_compat", "base_url": "https://api.openai.com/v1",
     "model": "gpt-4o-mini", "vision": True},
    {"id": "gemini", "label": "Google Gemini", "provider": "openai_compat",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "model": "gemini-2.5-flash", "vision": True},
    {"id": "groq", "label": "Groq", "provider": "openai_compat", "base_url": "https://api.groq.com/openai/v1",
     "model": "llama-3.3-70b-versatile", "vision": False},
    {"id": "openrouter", "label": "OpenRouter (hundreds of models)", "provider": "openai_compat",
     "base_url": "https://openrouter.ai/api/v1", "model": "", "vision": True},
    {"id": "deepseek", "label": "DeepSeek", "provider": "openai_compat", "base_url": "https://api.deepseek.com/v1",
     "model": "deepseek-chat", "vision": False},
    {"id": "mistral", "label": "Mistral", "provider": "openai_compat", "base_url": "https://api.mistral.ai/v1",
     "model": "mistral-small-latest", "vision": False},
    {"id": "xai", "label": "xAI Grok", "provider": "openai_compat", "base_url": "https://api.x.ai/v1",
     "model": "", "vision": True},
    {"id": "ollama", "label": "Ollama — local, free (no key)", "provider": "openai_compat",
     "base_url": "http://localhost:11434/v1", "model": "qwen2.5vl", "vision": True},
    {"id": "lmstudio", "label": "LM Studio — local, free (no key)", "provider": "openai_compat",
     "base_url": "http://localhost:1234/v1", "model": "", "vision": False},
    {"id": "custom", "label": "Other OpenAI-compatible API", "provider": "openai_compat"},
]

SECRET_KEYS = ("anthropic_api_key", "openai_api_key", "elevenlabs_api_key")

# USD per 1M tokens: (input, output, cache read, cache write 5m). Used for the cost meter only.
MODEL_PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-fable-5-2": (8.00, 40.00, 0.20, 10.00),
}

CLAUDE_MODELS = [
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5 — best judgement (default)"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 — cheaper"},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5 — cheapest"},
    {"id": "claude-fable-5-2", "label": "Claude Fable 5.2 — most capable, most expensive"},
]

_lock = threading.RLock()


def ensure_dirs() -> None:
    for d in (HOME, DATA_DIR, PROJECTS_DIR, FONTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def get_settings() -> dict:
    with _lock:
        saved = {}
        if SETTINGS_FILE.exists():
            try:
                saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
        s = _merge(DEFAULT_SETTINGS, saved)
        # Environment variables win when the field is empty.
        if not s.get("anthropic_api_key") and os.environ.get("ANTHROPIC_API_KEY"):
            s["anthropic_api_key"] = os.environ["ANTHROPIC_API_KEY"]
        if not s.get("elevenlabs_api_key") and os.environ.get("ELEVENLABS_API_KEY"):
            s["elevenlabs_api_key"] = os.environ["ELEVENLABS_API_KEY"]
        if not s.get("openai_api_key") and os.environ.get("OPENAI_API_KEY"):
            s["openai_api_key"] = os.environ["OPENAI_API_KEY"]
        # Weights saved before the streamer-first scoring (v2) were tuned for game loudness: start fresh.
        if int(saved.get("weights_version") or 1) < WEIGHTS_VERSION:
            s["weights"] = copy.deepcopy(DEFAULT_WEIGHTS)
            s["weights_version"] = WEIGHTS_VERSION
        for k in DEFAULT_WEIGHTS:
            s["weights"].setdefault(k, DEFAULT_WEIGHTS[k])
        s["weights"] = {k: v for k, v in s["weights"].items() if k in DEFAULT_WEIGHTS}
        return s


def _mask(v: str) -> str:
    return ("••••" + v[-4:]) if v else ""


def public_settings() -> dict:
    s = get_settings()
    for k in SECRET_KEYS:
        s[k + "_set"] = bool(s.get(k))
        s[k] = _mask(s.get(k, ""))
    return s


def save_settings(patch: dict) -> dict:
    with _lock:
        current = {}
        if SETTINGS_FILE.exists():
            try:
                current = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = {}
        clean = {}
        for k, v in (patch or {}).items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k in SECRET_KEYS and isinstance(v, str) and v.startswith("••••"):
                continue  # masked value sent back unchanged
            clean[k] = v
        if "weights" in clean and int(current.get("weights_version") or 1) < WEIGHTS_VERSION:
            current.pop("weights", None)   # old-style weights: keep only what was just saved
        merged = _merge(current, clean)
        if "weights" in clean:
            merged["weights_version"] = WEIGHTS_VERSION
        HOME.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
    return public_settings()


def load_gamepack(name: str | None = None) -> dict:
    name = name or get_settings().get("game_pack") or "kaustehh"
    path = GAMEPACK_DIR / f"{name}.json"
    if not path.exists():
        path = GAMEPACK_DIR / "kaustehh.json"
    return json.loads(path.read_text(encoding="utf-8"))
