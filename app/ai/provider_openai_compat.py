"""Any OpenAI-compatible chat API: Google Gemini, OpenAI, OpenRouter, Groq, or a local Ollama / LM Studio.

Examples of base URLs:
  Gemini      https://generativelanguage.googleapis.com/v1beta/openai/
  OpenAI      https://api.openai.com/v1
  OpenRouter  https://openrouter.ai/api/v1
  Ollama      http://localhost:11434/v1      (no key needed)
"""
from __future__ import annotations

import json
import re

import requests


class CompatError(RuntimeError):
    pass


def _loose_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


class OpenAICompatProvider:
    name = "openai_compat"

    def __init__(self, base_url: str, api_key: str, model: str, vision: bool = True):
        if not base_url or not model:
            raise CompatError("Set the base URL and model name for the OpenAI-compatible provider in Settings.")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.key = api_key
        self.model = model
        self.vision = vision

    def _post(self, body: dict) -> requests.Response:
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            return requests.post(self.url, json=body, headers=headers, timeout=600)
        except requests.RequestException as e:
            raise CompatError(f"Couldn't reach {self.url}: {e}") from e

    def judge(self, system: str, content: list[dict], schema: dict, effort: str | None = None) -> tuple[dict, dict]:
        def parts(with_images: bool):
            out = []
            for b in content:
                if b["type"] == "image" and with_images:
                    src = b["source"]
                    out.append({"type": "image_url",
                                "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
                elif b["type"] == "text":
                    out.append({"type": "text", "text": b["text"]})
            return out

        keys = ", ".join(schema["properties"])
        sys_text = (system + "\n\nReply with ONLY a JSON object (no markdown) with exactly these keys: " + keys
                    + ". category must be one of: " + ", ".join(schema["properties"]["category"]["enum"]) + ".")
        with_images = self.vision
        use_format = True
        for _ in range(3):
            body = {"model": self.model,
                    "messages": [{"role": "system", "content": sys_text},
                                 {"role": "user", "content": parts(with_images)}]}
            if use_format:
                body["response_format"] = {"type": "json_object"}
            r = self._post(body)
            if r.status_code == 400 and use_format and "response_format" in r.text:
                use_format = False
                continue
            if r.status_code == 400 and with_images and ("image" in r.text.lower() or "vision" in r.text.lower()):
                with_images = False
                continue
            break
        if r.status_code >= 400:
            raise CompatError(f"{self.model} API error {r.status_code}: {r.text[:400]}")
        data = r.json()
        try:
            text = data["choices"][0]["message"]["content"]
            result = _loose_json(text if isinstance(text, str) else json.dumps(text))
        except (KeyError, IndexError, ValueError) as e:
            raise CompatError(f"{self.model} returned an unexpected reply.") from e
        u = data.get("usage") or {}
        return result, {"model": self.model, "input": int(u.get("prompt_tokens") or 0),
                        "output": int(u.get("completion_tokens") or 0), "cache_read": 0, "cache_write": 0}

    def ping(self) -> tuple[str, dict]:
        r = self._post({"model": self.model, "messages": [
            {"role": "user", "content": "Reply with exactly: Januzz connected"}]})
        if r.status_code >= 400:
            raise CompatError(f"API error {r.status_code}: {r.text[:300]}")
        data = r.json()
        u = data.get("usage") or {}
        return (data["choices"][0]["message"]["content"] or "").strip(), {
            "model": self.model, "input": int(u.get("prompt_tokens") or 0),
            "output": int(u.get("completion_tokens") or 0), "cache_read": 0, "cache_write": 0}
