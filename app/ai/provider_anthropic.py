"""Claude, via the official Anthropic Python SDK.

- Structured outputs (output_config.format) so every reply is valid JSON in our schema.
- The system prompt is marked cacheable, so repeated calls in one analysis reuse it cheaply.
- Effort (low / medium / high) is set per call; thinking is adaptive.
- Opus/Sonnet/Fable use server-side refusal fallbacks; a refusal is reported, not crashed on.
"""
from __future__ import annotations

import json

import anthropic

FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5"}
EFFORTS = {"low", "medium", "high", "xhigh", "max"}


class JudgeError(RuntimeError):
    pass


class ClaudeProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, effort: str = "medium"):
        self.client = anthropic.Anthropic(api_key=api_key or None, max_retries=3, timeout=600.0)
        self.model = model or "claude-opus-5-5"
        self.effort = effort if effort in EFFORTS else "medium"

    def _create(self, **params):
        if self.model in FALLBACK_MODELS:
            return self.client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
        return self.client.messages.create(**params)

    @staticmethod
    def _usage(resp, model: str) -> dict:
        u = resp.usage
        return {
            "model": getattr(resp, "model", None) or model,
            "input": int(getattr(u, "input_tokens", 0) or 0),
            "output": int(getattr(u, "output_tokens", 0) or 0),
            "cache_read": int(getattr(u, "cache_read_input_tokens", 0) or 0),
            "cache_write": int(getattr(u, "cache_creation_input_tokens", 0) or 0),
        }

    def judge(self, system: str, content: list[dict], schema: dict, effort: str | None = None) -> tuple[dict, dict]:
        try:
            resp = self._create(
                model=self.model,
                max_tokens=16000,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_config={"effort": effort if effort in EFFORTS else self.effort,
                               "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.AuthenticationError as e:
            raise JudgeError("Claude rejected the API key. Check it in Settings.") from e
        except anthropic.PermissionDeniedError as e:
            raise JudgeError(f"This API key can't use {self.model}.") from e
        except anthropic.NotFoundError as e:
            raise JudgeError(f"Model not found: {self.model}") from e
        except anthropic.RateLimitError as e:
            raise JudgeError("Claude rate limit reached — try again in a minute, or judge fewer moments.") from e
        except anthropic.APIStatusError as e:
            raise JudgeError(f"Claude API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise JudgeError("Couldn't reach the Claude API — check your internet connection.") from e
        usage = self._usage(resp, self.model)
        if resp.stop_reason == "refusal":
            raise JudgeError("Claude declined to judge this moment (safety filter).")
        if resp.stop_reason == "max_tokens":
            raise JudgeError("Claude ran out of output space for this moment.")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            return json.loads(text), usage
        except ValueError as e:
            raise JudgeError("Claude returned something that isn't valid JSON.") from e

    def ping(self) -> tuple[str, dict]:
        resp = self._create(
            model=self.model,
            max_tokens=2000,
            messages=[{"role": "user", "content": "Reply with exactly: Januzz connected"}],
            output_config={"effort": "low"},
        )
        text = next((b.text for b in resp.content if b.type == "text"), "").strip()
        return text, self._usage(resp, self.model)
