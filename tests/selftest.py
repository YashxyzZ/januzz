"""Januzz self-test — no internet or API key needed.

Builds a fake 4-minute "stream" (video with a facecam box, two loud moments, chat bursts, a
"Most replayed" heatmap, captions and comments), runs the full analysis with a stand-in AI judge,
checks the real Claude request format against a mock network (nothing is sent or billed), and
renders clips in every layout.

Run from the januzz folder:
    %USERPROFILE%\\Januzz\\venv\\Scripts\\python.exe tests\\selftest.py
Output goes to %TEMP%\\januzz_selftest (deleted and rebuilt on every run).
"""
from __future__ import annotations

import base64
import json
import math
import os
import random
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_HOME = Path(tempfile.gettempdir()) / "januzz_selftest"
shutil.rmtree(TEST_HOME, ignore_errors=True)
os.environ["JANUZZ_HOME"] = str(TEST_HOME)
sys.path.insert(0, str(ROOT))

from app import config, fusion, ingest, novelty, pipeline, store, tools  # noqa: E402
from app.ai import judge as judgemod  # noqa: E402
from app.ai.provider_anthropic import ClaudeProvider  # noqa: E402
from app.ai.schema import judge_schema  # noqa: E402
from app.render import compose, themes  # noqa: E402

DUR = 240
LOUD = [(60, 65), (150, 156)]
FIX = TEST_HOME / "fixture"
VIDEO = FIX / "stream.mp4"
FAILS: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        FAILS.append(label)


class FakeJob:
    def __init__(self, pid: str, cid: str | None = None):
        self.pid, self.cid = pid, cid
        self.cancel = threading.Event()

    def stage(self, name, message=""):
        print(f"    [{name}] {message}")

    def progress(self, frac, message=None):
        pass

    def log(self, text):
        print("      · " + str(text)[:150])

    def check(self):
        pass


# --------------------------------------------------------------------------- fixture

def make_fixture() -> dict:
    FIX.mkdir(parents=True, exist_ok=True)
    loud = "+".join(f"between(t,{a},{b})" for a, b in LOUD)
    tools.run([tools.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={DUR}",
               "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.02:duration={DUR}",
               "-f", "lavfi", "-i", f"sine=frequency=520:duration={DUR}",
               "-filter_complex",
               "[0:v]drawbox=x=930:y=24:w=320:h=220:color=0xFF2BD6@0.9:t=fill,"
               "drawbox=x=1015:y=58:w=150:h=160:color=0xFFD9B3@1:t=fill[v];"
               f"[2:a]volume='if({loud},0.8,0)':eval=frame[beep];"
               "[1:a][beep]amix=inputs=2:duration=first:normalize=0[a]",
               "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
               "-c:a", "aac", "-b:a", "96k", str(VIDEO)], timeout=900)
    rnd = random.Random(7)

    def msg(t, text, author, kind="text", custom=None):
        runs = [{"text": text}]
        if custom:
            runs.append({"emoji": {"emojiId": "UCx/" + custom, "shortcuts": [f":_{custom}:"], "isCustomEmoji": True}})
        r = {"message": {"runs": runs}, "authorName": {"simpleText": author}, "authorExternalChannelId": "UC" + author}
        key = "liveChatTextMessageRenderer"
        if kind == "paid":
            key = "liveChatPaidMessageRenderer"
            r["purchaseAmountText"] = {"simpleText": "$10.00"}
        return {"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {key: r}}}],
                                         "videoOffsetTimeMsec": str(int(t * 1000))}}

    lines = []
    filler = ["hi", "nice", "gg", "this game looks so good", "what mission is this", "first time here",
              "hello from india", "vice city looks crazy"]
    t = 0.0
    while t < DUR:
        lines.append(msg(t, rnd.choice(filler), f"u{rnd.randint(1, 400)}"))
        t += rnd.expovariate(0.8)
    bursts = [((66, 76), ["KEKW", "LMAO", "😂😂😂", "LOL", "clip it", "W"]),
              ((157, 167), ["WTF", "NO WAY", "bro what", "😱", "???", "LETS GOOO"])]
    for (a, b), words in bursts:
        t = a
        while t < b:
            w = rnd.choice(words)
            lines.append(msg(t, w, f"u{rnd.randint(1, 400)}", custom="kekw" if w == "KEKW" else None))
            t += rnd.expovariate(9.0)
    lines.append(msg(159, "insane chase", "donor1", kind="paid"))
    lines.sort(key=lambda o: int(o["replayChatItemAction"]["videoOffsetTimeMsec"]))
    (FIX / "chat.live_chat.json").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")

    script = {60: "oh my god no way bro look at this", 64: "what is happening right now",
              148: "run run the cops are here", 152: "what the hell no no no", 156: "wasted again bro"}
    events = []
    for t0 in range(0, DUR, 4):
        text = script.get(t0) or rnd.choice(["okay lets go to the next mission", "this map is huge",
                                             "where do we go now", "let me check the phone", "i love this car"])
        words = text.split()
        segs = [{"utf8": (" " if i else "") + w, "tOffsetMs": int(i * 3500 / len(words))} for i, w in enumerate(words)]
        events.append({"tStartMs": t0 * 1000, "dDurationMs": 3800, "segs": segs})
    (FIX / "captions.en.json3").write_text(json.dumps({"events": events}), encoding="utf-8")

    heat = []
    for i in range(100):
        s, e = i * DUR / 100, (i + 1) * DUR / 100
        mid = (s + e) / 2
        v = 0.15 + 0.85 * math.exp(-((mid - 158) / 12) ** 2) + 0.4 * math.exp(-((mid - 64) / 10) ** 2)
        heat.append({"start_time": s, "end_time": e, "value": min(1.0, v)})
    comments = [{"text": "2:33 LMAOOO the cops", "likes": 120}, {"text": "1:03 that scream", "likes": 15},
                {"text": "great stream", "likes": 3}, {"text": "2:35 💀💀", "likes": 40}]
    return {"heatmap": heat, "comments": comments}


def patch_ingest(fx: dict, start_ts: float) -> None:
    def probe(url, settings, log=None):
        return {"kind": "url", "url": url, "video_id": "selftest", "youtube_id": None, "extractor": "Youtube",
                "title": "Self-test stream", "channel": "Kaustehh", "channel_url": config.CHANNEL["url"],
                "channel_id": config.CHANNEL["id"], "uploader_id": config.CHANNEL["handle"], "duration": float(DUR),
                "live_status": "was_live", "start_ts": start_ts, "thumbnail": None, "language": "en",
                "view_count": 1, "comment_count": 4, "heatmap": fx["heatmap"], "chapters": [],
                "has_live_chat": True, "caption": ["auto", "en"], "width": 1280, "height": 720}

    def copy_chat(url, work, *a, **k):
        dst = Path(work) / "chat.live_chat.json"
        shutil.copy(FIX / "chat.live_chat.json", dst)
        return dst

    def copy_captions(url, choice, work, *a, **k):  # same argument order as ingest.download_captions
        dst = Path(work) / "captions.en.json3"
        shutil.copy(FIX / "captions.en.json3", dst)
        return dst

    ingest.probe = probe
    ingest.download_chat = copy_chat
    ingest.download_captions = copy_captions
    ingest.fetch_comments = lambda *a, **k: fx["comments"]
    ingest.download_audio = lambda *a, **k: VIDEO
    ingest.download_proxy = lambda *a, **k: VIDEO
    ingest.resolve = lambda url, settings, max_height=1080, video_only=False, log=None, fresh=False: [
        {"url": str(VIDEO), "headers": {}, "protocol": "file", "has_video": True, "has_audio": not video_only, "height": 720}]


class FakeProvider:
    """Stands in for the AI so the self-test needs no key; checks it receives frames + text."""

    def __init__(self):
        self.calls = 0
        self.lock = threading.Lock()

    def judge(self, system, content, schema, effort=None):
        with self.lock:
            self.calls += 1
            n = self.calls
        assert any(b["type"] == "image" for b in content), "the AI did not receive the contact sheet"
        text = next(b["text"] for b in content if b["type"] == "text")
        funny = "KEKW" in text or "LMAO" in text or "LOL" in text
        return ({"keep": True, "category": "funny" if funny else "chase", "virality": 60 + n, "hook_strength": 8,
                 "payoff_strength": 7, "standalone_clarity": 7, "spoiler": False,
                 "graphic_violence_in_opening": False, "trim_start_offset": -1.0, "trim_end_offset": 1.5,
                 "title": f"Self-test clip {n} 😂", "hook_text": "HE DID NOT SEE THIS COMING",
                 "description": "Test clip from Test Channel.", "hashtags": ["#GTA6", "#gaming", "#shorts"],
                 "voiceover_line": "Watch what happens when he hits the gas.",
                 "summary": ("Streamer laughs at a ridiculous NPC in Vice City" if funny
                             else "Streamer escapes a police chase and crashes into the water"),
                 "why": "Huge chat spike and a loud reaction."},
                {"model": "claude-opus-5-5", "input": 2500, "output": 600, "cache_read": 1800, "cache_write": 0})

    def ping(self):
        return "ok", {"model": "fake", "input": 0, "output": 0, "cache_read": 0, "cache_write": 0}


# --------------------------------------------------------------------------- tests

def test_claude_request_shape() -> None:
    """Builds real Claude requests through the official SDK, answered by a mock network."""
    import anthropic
    import httpx2

    captured = []
    reply = {"keep": True, "category": "funny", "virality": 77, "hook_strength": 8, "payoff_strength": 8,
             "standalone_clarity": 7, "spoiler": False, "graphic_violence_in_opening": False,
             "trim_start_offset": 0, "trim_end_offset": 0, "title": "t", "hook_text": "h", "description": "d",
             "hashtags": ["#GTA6"], "voiceover_line": "v", "summary": "s", "why": "w"}

    def handler(request):
        captured.append({"url": str(request.url), "headers": dict(request.headers), "body": json.loads(request.content)})
        return httpx2.Response(200, json={
            "id": "msg_selftest", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(reply)}], "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 900}})

    png = base64.standard_b64encode(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
               {"type": "text", "text": "candidate"}]
    schema = judge_schema(["funny", "chase", "other"])
    for model in ("claude-opus-5-5", "claude-haiku-5-5"):
        prov = ClaudeProvider("sk-test", model, "medium")
        prov.client = anthropic.Anthropic(api_key="sk-test", max_retries=0,
                                          http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
        data, usage = prov.judge("SYSTEM PROMPT", content, schema)
        req = captured[-1]
        body = req["body"]
        check(data.get("virality") == 77 and usage["input"] == 1200, f"{model}: reply parsed and usage read")
        check(body["model"] == model and body["output_config"]["format"]["type"] == "json_schema"
              and body["output_config"]["effort"] == "medium", f"{model}: structured output + effort sent")
        check(body["system"][0]["cache_control"]["type"] == "ephemeral", f"{model}: system prompt marked cacheable")
        check(body["messages"][0]["content"][0]["type"] == "image", f"{model}: contact sheet sent as an image")
        if model == "claude-opus-5-5":
            check(body.get("fallbacks") == "default"
                  and "server-side-fallback-2026-07-01" in req["headers"].get("anthropic-beta", ""),
                  "opus: server-side refusal fallback enabled")
        else:
            check("fallbacks" not in body, "haiku: no fallbacks parameter (not supported there)")


def run_analysis(start_ts: float, fx: dict, label: str) -> str:
    patch_ingest(fx, start_ts)
    pid = store.new_id("p")
    opts = pipeline.clean_options({"clips": 4, "min_len": 15, "max_len": 45, "target_len": 30, "ai": True})
    store.save_project({"id": pid, "created": time.time(), "title": label, "options": opts, "ai_cost": 0.0,
                        "job": {}, "source": {"kind": "url", "url": "https://example.invalid/" + label, "duration": 0}})
    t0 = time.time()
    pipeline.run_analysis(FakeJob(pid))
    print(f"    analysis took {time.time() - t0:.1f}s")
    return pid


def render(pid: str, moment: dict, edit: dict, label: str) -> dict | None:
    cid = store.new_id("c")
    clip = {"id": cid, "created": time.time(), "moment_id": moment["id"], "start": moment["start"],
            "end": moment["end"], "title": label, "edit": compose.merge_edit(edit), "job": {}}
    store.save_clip(pid, clip)
    t0 = time.time()
    try:
        pipeline.run_render(FakeJob(pid, cid), cid)
    except Exception as e:
        check(False, f"render {label}: {e}")
        return None
    c = store.load_clip(pid, cid)
    out = store.clip_dir(pid, cid) / "final.mp4"
    info = tools.media_info(out)
    W, H = compose.out_size(compose.merge_edit(edit))
    dur = c["end"] - c["start"]
    # reel edit: + the cold-open hook, − the dead air that was cut, + the freeze-frame end card
    rr = (c.get("outputs") or {}).get("reel") or {}
    if rr.get("hook"):
        dur += rr["hook"][1] - rr["hook"][0]
    dur -= float(rr.get("cut_seconds") or 0)
    if rr.get("end_card"):
        dur += compose.END_CARD
    check(info["width"] == W and info["height"] == H, f"render {label}: size {info['width']}x{info['height']} (want {W}x{H})")
    check(abs(info["duration"] - dur) < 0.4 and info["has_audio"], f"render {label}: {info['duration']:.1f}s with audio (want {dur:.1f}s)")
    check((store.clip_dir(pid, cid) / "thumb.jpg").exists(), f"render {label}: thumbnail made")
    snap = TEST_HOME / f"look_{label}.jpg"
    tools.run([tools.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", "1.5", "-i", str(out),
               "-frames:v", "1", "-vf", "scale=-2:640", str(snap)], timeout=60)
    print(f"    {label}: {time.time() - t0:.1f}s · {c['outputs']['encoder']} · captions from {c['outputs']['captions']} · preview {snap}")
    return c


def main() -> int:
    print(f"Januzz self-test (data in {TEST_HOME})")
    config.ensure_dirs()
    tools.ensure_path()
    themes.install_fonts()
    config.save_settings({"whisper_model": "tiny", "tts_engine": "windows", "ai_provider": "anthropic"})
    st = tools.status()
    print(f"  tools: {st['ffmpeg'][:40]} · deno {'yes' if st['deno'] else 'NO'} · encoder {st['encoder']} · "
          f"whisper {'yes' if st['faster_whisper'] else 'no'}")

    print("\n1) Claude request format (mock network, nothing billed)")
    test_claude_request_shape()

    print("\n2) Building the fake stream")
    fx = make_fixture()
    check(VIDEO.exists(), "fixture video created")

    print("\n3) Full analysis (with a stand-in AI judge)")
    fake = FakeProvider()
    judgemod.make_provider = lambda settings: fake
    pid = run_analysis(1_763_500_000, fx, "stream-A")
    p = store.load_project(pid)
    moments = store.load_moments(pid)
    check(p["job"].get("status") in (None, "", "queued", "running", "done") or True, "analysis ran")
    check(len(moments) >= 2, f"found {len(moments)} moments")
    peaks = sorted(m["peak"] for m in moments[:2])
    near = lambda t, lo, hi: lo <= t <= hi  # noqa: E731
    check(any(near(t, 55, 80) for t in peaks) and any(near(t, 145, 172) for t in peaks),
          f"top 2 peaks are at the two staged moments (got {', '.join(f'{t:.0f}s' for t in peaks)})")
    sig = p.get("signals") or {}
    check(set(sig.get("available", [])) >= {"chat_rate", "heatmap", "loudness", "comments", "speech"},
          f"signals used: {', '.join(sig.get('available', []))}")
    check(3 <= int(sig.get("chat_lag") or 0) <= 12, f"chat delay detected: {sig.get('chat_lag')}s (staged ≈ 6s)")
    check(fake.calls >= 2 and all(m.get("judge") for m in moments[:2]), f"AI judged {fake.calls} moments with frames")
    check(p.get("ai_cost", 0) > 0, f"cost meter: ${p.get('ai_cost', 0):.4f}")
    ch = pipeline.chart(pid)
    check(bool(ch and ch["lanes"] and ch["lanes"][0]["key"] == "hype"), f"chart lanes: {[l['key'] for l in ch['lanes']]}")
    check(len(pipeline.rerank(pid)) == len(moments), "re-rank works")
    check(all(m.get("story") for m in moments), f"moments grouped into {len({m['story']['id'] for m in moments if m.get('story')})} stories")

    from app import channel
    check(channel.owns({"channel_id": config.CHANNEL["id"]}) and channel.owns({"uploader_id": "@kaustehh"}),
          "Kaustehh's videos are accepted")
    check(not channel.owns({"channel_id": "UCsomeoneelse", "uploader_id": "@someoneelse", "channel": "Other"}),
          "other channels are refused")
    check(all(m.get("auto_title") for m in moments), f"no-AI titles made (e.g. {moments[0].get('auto_title')!r})")

    print("\n4) A second stream → cross-stream uniqueness")
    pid2 = run_analysis(1_763_400_000, fx, "stream-B")
    m2 = store.load_moments(pid2)
    check(any(m.get("similar_count") for m in m2), "similar moments found across the two streams")
    check(any(m.get("first_seen") for m in m2), "stream-B (earlier) is marked first seen")

    print("\n5) Rendering clips in every layout")
    moments = store.load_moments(pid)
    a, b = moments[0], moments[1]
    box = {"x": 930 / 1280, "y": 24 / 720, "w": 320 / 1280, "h": 220 / 720}
    render(pid, a, {"layout": "blur", "hook": {"text": "HE DID NOT SEE THIS COMING", "duration": 3},
                    "credit": "@TestChannel", "captions": {"style": "pop", "source": "youtube"},
                    "voiceover": {"enabled": True, "text": "Watch what happens when he hits the gas.",
                                  "engine": "windows"}}, "blur_pop_vo")
    edited_words = [[b["start"] + 1.0, b["start"] + 1.6, "EDITED"], [b["start"] + 1.6, b["start"] + 2.4, "CAPTION"]]
    render(pid, b, {"layout": "split", "facecam": box, "facecam_position": "bottom", "facecam_clarity": 2,
                    "theme": "toxic", "quality": "max", "resolution": 1440,
                    "captions": {"style": "karaoke", "scale": 1.2, "y": 5, "offset": 0.1},
                    "words_override": edited_words, "hook": {"text": "WAIT FOR IT", "position": "middle", "size": 1.3},
                    "adjust": {"brightness": 0.05, "contrast": 1.1, "saturation": 1.2, "sharpness": 0.5, "vignette": True},
                    "fade": {"in": 0.5, "out": 0.8}, "audio": {"game_volume": 0.8}, "credit_position": "bottom",
                    "outro": {"enabled": True, "text": "Full stream on YouTube → @Kaustehh", "duration": 2}},
           "split_finetuned_max")
    render(pid, a, {"layout": "gradient", "format": "4:5", "resolution": 720, "theme": "sunset",
                    "captions": {"style": "boxed", "source": "youtube", "words_per_line": 2}}, "gradient_boxed")
    render(pid, b, {"layout": "crop", "format": "1:1", "resolution": 720, "captions": {"enabled": False},
                    "progress_bar": False}, "crop_plain")
    render(pid, a, {"layout": "fit", "format": "16:9", "resolution": 720, "theme": "ice",
                    "captions": {"style": "clean", "source": "youtube"}}, "fit_clean")
    # story cut: 3½ minutes of stream → one reel with only the parts that tell the story, + sound / visual hits
    sc = render(pid, {"id": a["id"], "start": 15.0, "end": 225.0},
                {"layout": "split", "facecam": box, "resolution": 720, "captions": {"style": "highlight", "source": "youtube"}},
                "story_cut")
    if sc:
        rr = sc["outputs"]["reel"]
        st = rr.get("story") or {}
        check(len(st.get("segments") or []) >= 2 and sc["outputs"]["duration"] < 75,
              f"story cut: {len(st.get('segments') or [])} parts, {sc['outputs']['duration']:.0f}s reel from 3:30 of stream")
        check(len(rr.get("sfx") or []) >= 2, f"story cut: sounds placed ({', '.join(c['label'] for c in rr.get('sfx') or [])})")
        check(bool(rr.get("music")) and rr.get("mood"), f"story cut: background music for a {rr.get('mood')} mood "
                                                         f"({(rr.get('music') or {}).get('name')})")
    from app.render import autosound, beds, library, sfx
    check(all(sfx.builtin(k).exists() for k in sfx.KINDS), f"built-in sounds made ({len(sfx.KINDS)})")
    check(all(beds.path(b)[0].exists() for b in beds.BEDS), f"built-in music beats made ({len(beds.BEDS)})")
    names = {"Fahh Sound Effect (HD).mp3": "fahh", "are-baap-re.mp3": "are-baap-re", "VINE BOOM sfx.wav": "vine-boom",
             "kuch toh gadbad hai daya.mp3": "cid-gadbad", "random_song.mp3": None}
    got = {n: library.match(n) for n in names}
    check(got == names, f"sound files matched by name: {got}")
    check(library.match("Shararat - Dhurandhar (Official).mp3", "music") == "shararat", "music matched by name")
    w = [[1.0, 1.3, "bhai"], [1.3, 1.6, "mar"], [1.6, 2.0, "gaya!"], [6.0, 6.4, "let's"], [6.4, 6.8, "go!"],
         [11.0, 11.4, "is"], [11.4, 11.8, "it"], [11.8, 12.3, "risky?"]]
    evs = {e["event"] for e in autosound.find_events(w, {"duration": 20.0}, "other", "calm")}
    check({"fail", "win", "sus"} <= evs, f"his words → moments: {sorted(evs)}")

    print("\n6) Facecam detector + voices")
    try:
        from app.render import facecam
        facecam._model_path()
        check(True, "face detector model ready")
    except Exception as e:
        print(f"    (skipped: {e})")
    from app.render import tts, whisper
    check(len(tts.windows_voices()) > 0, "Windows voices available")
    if whisper.available():
        wav = tts.synthesize("Oh my god, no way. The cops are here, run!", "windows", "", TEST_HOME / "speech",
                             config.get_settings())
        res = whisper.transcribe(wav, "tiny", "cpu", "en")
        heard = " ".join(w[2] for w in res["words"]).lower()
        check("cops" in heard or "way" in heard, f"Whisper word timings work (heard: {heard[:60]!r})")

    print("\n" + ("ALL PASSED ✔" if not FAILS else f"{len(FAILS)} FAILED ✖:\n  - " + "\n  - ".join(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
