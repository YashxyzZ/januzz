"""Voice-over (text to speech).

edge        free Microsoft Edge online voices (needs internet; unofficial service — fine for personal use)
elevenlabs  best quality, paid (needs an ElevenLabs API key + voice id)
windows     built-in Windows voices, offline (robotic but always available)
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import requests

from .. import tools

EDGE_VOICES = [
    ("en-US-AndrewNeural", "English (US) — Andrew, warm male"),
    ("en-US-GuyNeural", "English (US) — Guy, energetic male"),
    ("en-US-ChristopherNeural", "English (US) — Christopher, deep male"),
    ("en-US-BrianNeural", "English (US) — Brian, casual male"),
    ("en-US-AriaNeural", "English (US) — Aria, female"),
    ("en-US-JennyNeural", "English (US) — Jenny, female"),
    ("en-US-AvaNeural", "English (US) — Ava, female"),
    ("en-GB-RyanNeural", "English (UK) — Ryan, male"),
    ("en-GB-SoniaNeural", "English (UK) — Sonia, female"),
    ("en-IN-PrabhatNeural", "English (India) — Prabhat, male"),
    ("en-IN-NeerjaNeural", "English (India) — Neerja, female"),
    ("hi-IN-MadhurNeural", "Hindi — Madhur, male"),
    ("hi-IN-SwaraNeural", "Hindi — Swara, female"),
    ("es-MX-JorgeNeural", "Spanish (Mexico) — Jorge, male"),
    ("pt-BR-AntonioNeural", "Portuguese (Brazil) — Antonio, male"),
]


class TTSError(RuntimeError):
    pass


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def windows_voices() -> list[str]:
    if not tools.IS_WIN:
        return []
    script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=30, creationflags=tools.NO_WINDOW)
        return [v.strip() for v in out.stdout.splitlines() if v.strip()]
    except (OSError, subprocess.TimeoutExpired):
        return []


def synthesize(text: str, engine: str, voice: str, out_dir: Path, settings: dict) -> Path:
    text = " ".join((text or "").split())
    if not text:
        raise TTSError("Voice-over text is empty.")
    out_dir.mkdir(parents=True, exist_ok=True)
    if engine == "edge":
        try:
            import edge_tts
        except ImportError as e:
            raise TTSError("edge-tts is not installed (pip install edge-tts).") from e
        out = out_dir / "voiceover.mp3"

        async def go():
            await edge_tts.Communicate(text, voice or "en-US-AndrewNeural", rate="+6%").save(str(out))
        try:
            asyncio.run(go())
        except Exception as e:
            raise TTSError(f"Edge voice failed (needs internet): {e}") from e
        return out
    if engine == "elevenlabs":
        key = settings.get("elevenlabs_api_key")
        vid = voice or settings.get("elevenlabs_voice_id")
        if not key or not vid:
            raise TTSError("Add your ElevenLabs API key and voice ID in Settings.")
        r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                          params={"output_format": "mp3_44100_128"},
                          headers={"xi-api-key": key, "Content-Type": "application/json"},
                          data=json.dumps({"text": text, "model_id": "eleven_multilingual_v2"}), timeout=120)
        if r.status_code >= 400:
            raise TTSError(f"ElevenLabs error {r.status_code}: {r.text[:300]}")
        out = out_dir / "voiceover.mp3"
        out.write_bytes(r.content)
        return out
    if engine == "windows":
        out = out_dir / "voiceover.wav"
        txt = out_dir / "voiceover.txt"
        txt.write_text(text, encoding="utf-8")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            + (f"try {{ $s.SelectVoice({_ps_quote(voice)}) }} catch {{}}; " if voice else "")
            + "$s.Rate = 1; "
            f"$s.SetOutputToWaveFile({_ps_quote(str(out))}); "
            f"$s.Speak([IO.File]::ReadAllText({_ps_quote(str(txt))})); $s.Dispose()"
        )
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=120, creationflags=tools.NO_WINDOW)
        if r.returncode != 0 or not out.exists():
            raise TTSError("Windows voice failed: " + (r.stderr or r.stdout)[-300:])
        return out
    raise TTSError(f"Unknown voice engine: {engine}")
