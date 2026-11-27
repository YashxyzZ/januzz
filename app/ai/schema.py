"""The JSON shape the AI must return for each moment, plus clean-up of whatever comes back."""
from __future__ import annotations

FIELDS = {
    "keep": "boolean",
    "category": "string",
    "virality": "integer",
    "hook_strength": "integer",
    "payoff_strength": "integer",
    "standalone_clarity": "integer",
    "spoiler": "boolean",
    "graphic_violence_in_opening": "boolean",
    "trim_start_offset": "number",
    "trim_end_offset": "number",
    "title": "string",
    "hook_text": "string",
    "description": "string",
    "hashtags": "array",
    "voiceover_line": "string",
    "summary": "string",
    "why": "string",
}


def judge_schema(category_ids: list[str]) -> dict:
    props: dict = {}
    for name, typ in FIELDS.items():
        if typ == "array":
            props[name] = {"type": "array", "items": {"type": "string"}}
        elif name == "category":
            props[name] = {"type": "string", "enum": list(category_ids)}
        else:
            props[name] = {"type": typ}
    return {"type": "object", "properties": props, "required": list(FIELDS), "additionalProperties": False}


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _bool(v, default=False) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1")
    return default


def normalize(data: dict, category_ids: list[str]) -> dict:
    d = dict(data or {})
    out = {
        "keep": _bool(d.get("keep"), True),
        "category": d.get("category") if d.get("category") in category_ids else "other",
        "virality": int(max(0, min(100, _num(d.get("virality"), 50)))),
        "hook_strength": int(max(0, min(10, _num(d.get("hook_strength"), 5)))),
        "payoff_strength": int(max(0, min(10, _num(d.get("payoff_strength"), 5)))),
        "standalone_clarity": int(max(0, min(10, _num(d.get("standalone_clarity"), 5)))),
        "spoiler": _bool(d.get("spoiler")),
        "graphic_violence_in_opening": _bool(d.get("graphic_violence_in_opening")),
        "trim_start_offset": max(-10.0, min(10.0, _num(d.get("trim_start_offset")))),
        "trim_end_offset": max(-10.0, min(10.0, _num(d.get("trim_end_offset")))),
    }
    for k in ("title", "hook_text", "description", "voiceover_line", "summary", "why"):
        out[k] = str(d.get(k) or "").strip()
    tags = d.get("hashtags") or []
    if isinstance(tags, str):
        tags = tags.replace(",", " ").split()
    clean = []
    for t in tags:
        t = str(t).strip().replace(" ", "")
        if t and not t.startswith("#"):
            t = "#" + t
        if t and t.lower() not in (x.lower() for x in clean):
            clean.append(t)
    out["hashtags"] = clean[:8]
    out["title"] = out["title"][:100]
    out["hook_text"] = out["hook_text"][:80]
    return out
