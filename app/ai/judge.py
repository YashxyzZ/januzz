"""Runs the AI judge over the top moments: 3 at a time, within a dollar budget."""
from __future__ import annotations

import base64
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from .. import ingest, store
from ..config import load_gamepack
from ..signals import chat as chatmod
from ..signals import transcript as trmod
from ..tools import Cancelled, CommandFailed
from . import costs, prompts, schema
from .provider_anthropic import ClaudeProvider, JudgeError
from .provider_openai_compat import CompatError, OpenAICompatProvider


def make_provider(settings: dict):
    prov = settings.get("ai_provider", "anthropic")
    if prov == "anthropic":
        key = settings.get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            return None
        return ClaudeProvider(key, settings.get("ai_model") or "claude-opus-5-5", settings.get("ai_effort", "medium"))
    if prov == "openai_compat":
        if not settings.get("openai_base_url") or not settings.get("openai_model"):
            return None
        return OpenAICompatProvider(settings["openai_base_url"], settings.get("openai_api_key", ""),
                                    settings["openai_model"], bool(settings.get("openai_vision", True)))
    return None


def describe(settings: dict) -> str:
    prov = settings.get("ai_provider", "anthropic")
    if prov == "anthropic":
        return settings.get("ai_model") or "claude-opus-5-5"
    if prov == "openai_compat":
        return settings.get("openai_model") or "OpenAI-compatible"
    return "none"


def test_connection(settings: dict) -> dict:
    p = make_provider(settings)
    if p is None:
        return {"ok": False, "message": "No AI is set up yet: add your Anthropic API key (or another provider) and save."}
    try:
        text, usage = p.ping()
        return {"ok": True, "message": f"Connected to {usage.get('model')}. Reply: {text[:80]}",
                "cost": round(costs.usd(usage), 5)}
    except Exception as e:
        return {"ok": False, "message": str(e)[:600]}


def apply_judgement(m: dict, j: dict, duration: float, min_len: float, max_len: float) -> None:
    m["judge"] = j
    m.setdefault("orig_start", m["start"])
    m.setdefault("orig_end", m["end"])
    s = m["orig_start"] + j["trim_start_offset"]
    e = m["orig_end"] + j["trim_end_offset"]
    s = max(0.0, min(s, m["peak"] - 1.0))
    e = min(duration, max(e, m["peak"] + 1.0))
    if e - s > max_len:
        e = s + max_len
    if e - s < min_len:
        e = min(duration, s + min_len)
        s = max(0.0, e - min_len)
    m["start"], m["end"] = round(s, 2), round(e, 2)
    m["category"] = j["category"]


def judge_moments(project: dict, moments: list[dict], ctx: dict, settings: dict, job, count: int,
                  budget: float, on_update=None) -> dict:
    provider = make_provider(settings)
    if provider is None:
        job.log("AI judge skipped — no AI set up. Add your Anthropic API key in Settings for titles, hooks and smarter ranking.")
        return {"judged": 0, "cost": 0.0, "errors": 0, "skipped": True}
    pack = load_gamepack(settings.get("game_pack"))
    cat_ids = [c["id"] for c in pack["categories"]]
    sch = schema.judge_schema(cat_ids)
    system = prompts.system_prompt(pack)
    frames_dir = store.project_dir(project["id"]) / "frames"
    opts = project.get("options") or {}
    duration = float(project["source"]["duration"])
    lag = int(ctx.get("chat_lag") or 0)
    targets = [m for m in moments if not m.get("judge") and not m.get("judge_error")][:count]
    if not targets:
        return {"judged": 0, "cost": 0.0, "errors": 0}

    def work(m):
        job.check()
        sheet = frames_dir / f"{m['id']}.jpg"
        b64 = None
        try:
            if not sheet.exists():
                ingest.contact_sheet(project, m["start"], m["end"], sheet, settings, cancel=job.cancel, log=job.log)
            b64 = base64.standard_b64encode(sheet.read_bytes()).decode("ascii")
        except Cancelled:
            raise
        except Exception as e:
            job.log(f"{m['id']}: couldn't grab frames ({str(e)[:160]}) — judging from text only")
        job.check()
        chat_lines = []
        if ctx.get("chat"):
            chat_lines = [(t - lag, text) for t, text in
                          chatmod.sample(ctx["chat"], m["start"] + lag, m["end"] + lag, ctx["lexicon"])]
        transcript = trmod.text_between(ctx.get("transcript"), m["start"], m["end"])
        content = prompts.user_content(project, m, b64, chat_lines, transcript, lag)
        data, usage = provider.judge(system, content, sch)
        return schema.normalize(data, cat_ids), usage

    spent, judged, errors = 0.0, 0, 0
    pending = list(targets)
    total = len(targets)
    with ThreadPoolExecutor(max_workers=3) as ex:
        running: dict = {}
        while pending or running:
            while pending and len(running) < 3 and spent < budget:
                m = pending.pop(0)
                running[ex.submit(work, m)] = m
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for f in done:
                m = running.pop(f)
                try:
                    j, usage = f.result()
                    c = costs.usd(usage)
                    spent += c
                    judged += 1
                    apply_judgement(m, j, duration, float(opts.get("min_len", 15)), float(opts.get("max_len", 60)))
                    m["ai_cost"] = round(c, 5)
                    m["ai_model"] = usage.get("model")
                except Cancelled:
                    pending.clear()
                    job.cancel.set()
                    raise
                except (JudgeError, CompatError, ingest.IngestError, CommandFailed, ValueError) as e:
                    errors += 1
                    m["judge_error"] = str(e)[:300]
                    job.log(f"AI judge error on {m['id']}: {str(e)[:300]}")
                    if judged == 0 and errors >= 3:
                        job.log("Stopping the AI judge after 3 failures in a row — check Settings → Test AI connection.")
                        pending.clear()
                job.progress((judged + errors) / total, f"AI judged {judged}/{total} moments · ${spent:.3f}")
                if on_update:
                    on_update()
    if pending:
        job.log(f"AI budget of ${budget:.2f} reached — {len(pending)} moments left unjudged (raise it in Settings).")
    return {"judged": judged, "cost": round(spent, 5), "errors": errors}
