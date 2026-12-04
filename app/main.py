"""Januzz web server: REST API + the web UI + rendered media."""
from __future__ import annotations

import json
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, channel, config, ingest, jobs, pipeline, store, tools
from .ai import judge as judgemod
from .render import beds, compose, facecam, library, sfx, themes, tts

config.ensure_dirs()
tools.ensure_path()


@asynccontextmanager
async def lifespan(_app):
    config.ensure_dirs()
    tools.ensure_path()
    themes.install_fonts()
    jobs.mark_interrupted()
    yield


app = FastAPI(title="Januzz", version=__version__, lifespan=lifespan)
_status_cache: dict = {"t": 0.0, "data": None}


def _project(pid: str) -> dict:
    try:
        p = store.load_project(pid)
    except ValueError:
        raise HTTPException(400, "Invalid project id")
    if not p:
        raise HTTPException(404, "Project not found")
    return p


def _summary(p: dict) -> dict:
    src = p.get("source") or {}
    job = p.get("job") or {}
    return {
        "id": p["id"], "title": p.get("title"), "created": p.get("created"),
        "source": {k: src.get(k) for k in ("kind", "title", "channel", "duration", "thumbnail", "youtube_id", "url")},
        "job": {k: job.get(k) for k in ("status", "stage", "progress", "message", "error")},
        "counts": p.get("counts") or {}, "ai_cost": p.get("ai_cost") or 0.0,
        "clip_count": len(store.list_clips(p["id"])),
    }


# --------------------------------------------------------------------------- status, options, settings

@app.get("/api/ping")
def ping():
    """Instant 'is this Januzz?' check used by start.bat (no tool probing)."""
    return {"app": "januzz", "version": __version__}


@app.get("/api/status")
def status(refresh: bool = False):
    s = config.get_settings()
    if refresh or not _status_cache["data"] or time.time() - _status_cache["t"] > 60:
        _status_cache["data"] = tools.status(s.get("encoder", "auto"))
        _status_cache["t"] = time.time()
    st = dict(_status_cache["data"])
    st.update(version=__version__, data_dir=str(config.DATA_DIR), ai_ready=judgemod.make_provider(s) is not None,
              ai_model=judgemod.describe(s))
    return st


@app.get("/api/options")
def options():
    pack = config.load_gamepack()
    return {
        "game": pack["game"], "categories": pack["categories"],
        "themes": themes.THEMES, "layouts": themes.LAYOUTS, "caption_styles": themes.CAPTION_STYLES,
        "formats": list(themes.FORMATS), "fonts": themes.available_fonts(), "edge_voices": tts.EDGE_VOICES,
        "claude_models": config.CLAUDE_MODELS, "default_edit": compose.DEFAULT_EDIT,
        "ai_presets": config.AI_PRESETS, "channel": config.CHANNEL,
        "default_options": pipeline.DEFAULT_OPTIONS, "signal_labels": config.SIGNAL_LABELS,
        "default_weights": config.DEFAULT_WEIGHTS,
    }


@app.get("/api/settings")
def get_settings():
    return config.public_settings()


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    out = config.save_settings(body)
    _status_cache["data"] = None
    return out


@app.post("/api/admin/shutdown")
def shutdown(request: Request):
    """Used by start.bat to replace an older running Januzz. Only accepted from this PC."""
    if not request.client or request.client.host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "Not allowed")
    import os
    threading.Timer(0.4, lambda: os._exit(0)).start()
    return {"ok": True}


@app.post("/api/settings/test-ai")
def test_ai():
    return judgemod.test_connection(config.get_settings())


@app.get("/api/voices/windows")
def windows_voices():
    return {"voices": tts.windows_voices()}


# --------------------------------------------------------------------------- sound effects

@app.get("/api/sfx")
def sfx_catalog():
    """The sound kinds, how many of your own files each has, and where your sound folder is."""
    return sfx.catalog()


@app.get("/api/sfx/{kind}")
def sfx_preview(kind: str, seed: str = ""):
    """Play a sound in the editor (your own file for that kind if you added one, else the built-in)."""
    if kind not in sfx.KINDS:
        raise HTTPException(404, "Unknown sound")
    p = sfx.path(kind, seed)
    media = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac",
             ".flac": "audio/flac", ".opus": "audio/ogg"}.get(p.suffix.lower(), "application/octet-stream")
    return FileResponse(p, media_type=media, headers={"Cache-Control": "no-cache"})


@app.get("/api/library")
def library_status():
    """The Sounds page: trending meme sounds + tracks (catalog), which ones you've added, your own extras,
    and the built-in sounds / music beds."""
    out = library.status()
    out["builtin"] = [{"id": k, "label": v} for k, v in sfx.KINDS.items()]
    out["beds"] = [{"id": k, "name": beds.NAMES[k], "moods": [m for m, b in beds.MOOD_BED.items() if b == k]}
                   for k in beds.BEDS]
    return out


@app.post("/api/library/upload")
async def library_upload(files: list[UploadFile] = File(...), eid: str = Form(""), kind: str = Form("")):
    """Add sound files. Each one is matched to a trending sound / track by its name (or goes into the slot `eid`);
    anything else becomes a custom sound you can tag."""
    import tempfile
    results = []
    for f in files[:60]:
        name = Path(f.filename or "sound.mp3").name
        suffix = Path(name).suffix.lower()
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix or ".mp3") as tmp:
            while chunk := await f.read(1 << 20):
                tmp.write(chunk)
            tmp_path = Path(tmp.name)
        try:
            results.append({"file": name, **library.add_file(tmp_path, name, eid or None, kind or None)})
        except ValueError as e:
            results.append({"file": name, "error": str(e)})
        except Exception as e:
            results.append({"file": name, "error": f"Couldn't add it: {str(e)[:200]}"})
        finally:
            tmp_path.unlink(missing_ok=True)
    return {"results": results}


@app.post("/api/library/{eid}/tags")
def library_tags(eid: str, body: dict = Body(...)):
    try:
        return library.set_tags(eid, body.get("events"), body.get("moods"), body.get("kind"))
    except KeyError:
        raise HTTPException(404, "Not one of your custom sounds")


@app.delete("/api/library/{eid}")
def library_remove(eid: str):
    library.remove(eid)
    return {"ok": True}


@app.get("/api/library/{eid}/play")
def library_play(eid: str):
    """Your file for that sound, or the built-in stand-in it falls back to."""
    p = library.file_for(eid)
    if p is None:
        e = library.entry(eid)
        if not e:
            raise HTTPException(404, "Unknown sound")
        if e.get("kind") == "music":
            mood = (e.get("moods") or ["chill"])[0]
            p, _ = beds.path(beds.MOOD_BED.get(mood, "chill"))
        else:
            p = sfx.path(e.get("fallback") or "pop")
    media = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac",
             ".flac": "audio/flac", ".opus": "audio/ogg", ".webm": "audio/webm", ".png": "image/png", ".jpg": "image/jpeg",
             ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(p.suffix.lower(), "application/octet-stream")
    return FileResponse(p, media_type=media, headers={"Cache-Control": "no-cache"})


@app.get("/api/beds/{name}")
def bed_play(name: str):
    if name not in beds.BEDS:
        raise HTTPException(404, "Unknown music bed")
    p, _ = beds.path(name)
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-cache"})


@app.post("/api/sfx/open")
def sfx_open(request: Request):
    """Open your sound library folder in Explorer."""
    if not request.client or request.client.host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "Not allowed")
    folder = library.LIB_DIR
    folder.mkdir(parents=True, exist_ok=True)
    import os
    try:
        os.startfile(str(folder))       # type: ignore[attr-defined]  (Windows)
    except Exception:
        pass
    return {"folder": str(folder)}


# --------------------------------------------------------------------------- projects

@app.get("/api/projects")
def list_projects():
    return [_summary(p) for p in store.list_projects()]


def _project_for_video(vid: str) -> dict | None:
    for p in store.list_projects():
        src = p.get("source") or {}
        if vid in (src.get("video_id"), src.get("youtube_id")):
            return p
    return None


@app.get("/api/channel")
def channel_streams(refresh: bool = False):
    """The channel's past streams and videos, each marked with its Januzz project if it has one."""
    try:
        data = channel.streams(config.get_settings(), refresh=refresh)
    except ingest.IngestError as e:
        raise HTTPException(502, str(e))
    by_vid = {}
    for p in store.list_projects():
        src = p.get("source") or {}
        vid = src.get("video_id") or src.get("youtube_id")
        if vid:
            by_vid[vid] = p
    out = dict(data)
    out["streams"] = []
    listed = set()
    for s in data.get("streams", []):
        p = by_vid.get(s["id"])
        listed.add(s["id"])
        out["streams"].append({**s, "project": _summary(p) if p else None})
    # streams you analyzed from other channels (or files on this PC) get a card too
    for p in sorted(store.list_projects(), key=lambda x: -(x.get("created") or 0)):
        src = p.get("source") or {}
        vid = src.get("video_id") or src.get("youtube_id")
        if vid in listed:
            continue
        who = channel.creator(src) if src.get("kind") == "url" else {"name": "File on this PC", "handle": ""}
        out["streams"].append({
            "id": vid or p["id"], "title": p.get("title") or src.get("title") or "Stream",
            "thumbnail": src.get("thumbnail") or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""),
            "duration": src.get("duration"), "kind": "other", "channel_name": who["name"],
            "live_status": src.get("live_status"), "project": _summary(p)})
    return out


def _start_project(source: dict, opts: dict, title: str) -> dict:
    pid = store.new_id("p")
    p = {"id": pid, "created": time.time(), "title": title, "source": source, "options": opts, "ai_cost": 0.0,
         "job": {}}
    store.save_project(p)
    jobs.submit("analyze", pid, pipeline.run_analysis)
    return _summary(store.load_project(pid))


@app.post("/api/projects")
def create_project(body: dict = Body(...)):
    url = (body.get("url") or "").strip()
    path = (body.get("path") or "").strip().strip('"')
    try:
        opts = pipeline.clean_options(body.get("options"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if url:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        vid = ingest.youtube_id(url)
        if not vid:
            raise HTTPException(400, "Paste a YouTube video or stream link "
                                     "(youtube.com/watch?v=…, youtube.com/live/…, or youtu.be/…).")
        existing = _project_for_video(vid)
        if existing:  # one project per stream — open the one that's already there
            return {**_summary(existing), "existing": True}
        title = (body.get("title") or "").strip() or url
        return _start_project({"kind": "url", "url": f"https://www.youtube.com/watch?v={vid}", "title": title,
                               "duration": 0, "video_id": vid, "youtube_id": vid}, opts, title)
    if path:
        try:
            src = ingest.local_source(path)
        except (ingest.IngestError, tools.ToolMissing) as e:
            raise HTTPException(400, str(e))
        return _start_project(src, opts, src["title"])
    raise HTTPException(400, "Paste a stream link or a video file path.")


@app.post("/api/projects/upload")
async def upload_project(file: UploadFile = File(...), options: str = Form("{}")):
    try:
        opts = pipeline.clean_options(json.loads(options or "{}"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, f"Bad options: {e}")
    pid = store.new_id("p")
    dest_dir = store.project_dir(pid) / "source"
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "video.mp4").suffix.lower() or ".mp4"
    dest = dest_dir / f"upload{suffix}"
    with open(dest, "wb") as f:
        while chunk := await file.read(1 << 20):
            f.write(chunk)
    try:
        src = ingest.local_source(str(dest))
    except (ingest.IngestError, tools.ToolMissing) as e:
        store.delete_project(pid)
        raise HTTPException(400, str(e))
    src["title"] = Path(file.filename or "Upload").stem
    p = {"id": pid, "created": time.time(), "title": src["title"], "source": src, "options": opts,
         "ai_cost": 0.0, "job": {}}
    store.save_project(p)
    jobs.submit("analyze", pid, pipeline.run_analysis)
    return _summary(p)


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    p = _project(pid)
    running = jobs.is_active(pid)
    if not running and (p.get("job") or {}).get("status") == "done":
        p["needs_reanalyze"] = pipeline.repair_foreign_text(p)
        pipeline.ensure_stories(p)                      # older analyses: group moments into stories
    p["creator"] = channel.creator(p.get("source"))   # whose stream it is (credit / end card handle)
    return {"project": p, "moments": store.load_moments(pid), "clips": store.list_clips(pid),
            "running": running}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    _project(pid)
    jobs.cancel(pid)
    for c in store.list_clips(pid):
        jobs.cancel(f"{pid}:{c['id']}")
    time.sleep(0.5)
    store.delete_project(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/cancel")
def cancel_project(pid: str):
    _project(pid)
    return {"ok": jobs.cancel(pid)}


@app.post("/api/projects/{pid}/reanalyze")
def reanalyze(pid: str, body: dict = Body(default={})):
    p = _project(pid)
    if jobs.is_active(pid):
        raise HTTPException(409, "Something is already running for this stream.")
    if body.get("options"):
        try:
            opts = pipeline.clean_options({**p.get("options", {}), **body["options"]})
        except ValueError as e:
            raise HTTPException(400, str(e))
        store.update_project(pid, lambda o: o.update(options=opts))
    jobs.submit("analyze", pid, pipeline.run_analysis)
    return {"ok": True}


@app.post("/api/projects/{pid}/judge")
def judge_more(pid: str, body: dict = Body(default={})):
    _project(pid)
    if jobs.is_active(pid):
        raise HTTPException(409, "Something is already running for this stream.")
    count = int(min(60, max(1, int(body.get("count") or 10))))
    jobs.submit("judge", pid, lambda job: pipeline.run_judge_more(job, count))
    return {"ok": True}


@app.post("/api/projects/{pid}/rerank")
def rerank(pid: str):
    _project(pid)
    return {"moments": pipeline.rerank(pid)}


@app.get("/api/projects/{pid}/chart")
def chart(pid: str):
    _project(pid)
    return pipeline.chart(pid) or {}


@app.post("/api/projects/{pid}/moments/{mid}/feedback")
def feedback(pid: str, mid: str, body: dict = Body(...)):
    _project(pid)
    vote = body.get("vote")
    if vote not in ("up", "down", None):
        raise HTTPException(400, "vote must be up, down or null")

    def apply(ms):
        for m in ms:
            if m.get("id") == mid:
                m["feedback"] = vote
    store.update_moments(pid, apply)
    return {"moments": pipeline.rerank(pid)}


@app.get("/api/projects/{pid}/frame")
def frame(pid: str, t: float = 0.0):
    p = _project(pid)
    t = max(0.0, min(float(t), max(0.0, float(p["source"].get("duration") or 0) - 0.5)))
    out = store.project_dir(pid) / "frames" / f"frame_{int(t * 10)}.jpg"
    if not out.exists():
        try:
            ingest.grab_frame(p, t, out, config.get_settings(), max_height=720)
        except Exception as e:
            raise HTTPException(502, f"Couldn't grab a frame: {str(e)[:300]}")
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@app.post("/api/projects/{pid}/facecam")
def detect_facecam(pid: str):
    _project(pid)
    try:
        box = pipeline.detect_facecam(pid)
    except (facecam.FacecamError, ingest.IngestError) as e:
        raise HTTPException(400, str(e))
    return {"box": box}


@app.put("/api/projects/{pid}/facecam")
def set_facecam(pid: str, body: dict = Body(...)):
    _project(pid)
    box = body.get("box")
    store.update_project(pid, lambda o: o.update(facecam=box))
    return {"box": box}


@app.get("/api/projects/{pid}/source")
def source_video(pid: str):
    p = _project(pid)
    src = p.get("source") or {}
    if src.get("kind") != "local" or not Path(src.get("path", "")).is_file():
        raise HTTPException(404, "No local video for this project")
    return FileResponse(src["path"])


# --------------------------------------------------------------------------- clips

def _validate_range(p: dict, start: float, end: float) -> tuple[float, float]:
    dur = float(p["source"].get("duration") or 0)
    start, end = max(0.0, float(start)), min(dur, float(end)) if dur else float(end)
    if end - start < 1:
        raise HTTPException(400, "The clip must be at least 1 second long.")
    if end - start > 600:
        raise HTTPException(400, "Clips can be at most 10 minutes long.")
    return round(start, 2), round(end, 2)


@app.post("/api/projects/{pid}/clips")
def create_clip(pid: str, body: dict = Body(...)):
    p = _project(pid)
    moments = store.load_moments(pid)
    m = next((x for x in moments if x.get("id") == body.get("moment_id")), None)
    start = body.get("start", m["start"] if m else None)
    end = body.get("end", m["end"] if m else None)
    if start is None or end is None:
        raise HTTPException(400, "Choose a moment or give start and end times.")
    start, end = _validate_range(p, start, end)
    edit = compose.merge_edit(body.get("edit"))
    cid = store.new_id("c")
    clip = {"id": cid, "created": time.time(), "moment_id": m["id"] if m else None, "start": start, "end": end,
            "title": body.get("title") or ((m or {}).get("judge") or {}).get("title") or "", "edit": edit, "job": {}}
    store.save_clip(pid, clip)
    if edit.get("facecam"):
        store.update_project(pid, lambda o: o.update(facecam=edit["facecam"]))
    jobs.submit("render", pid, lambda job: pipeline.run_render(job, cid), cid=cid)
    return store.load_clip(pid, cid)


@app.post("/api/projects/{pid}/clips/{cid}/render")
def rerender_clip(pid: str, cid: str, body: dict = Body(default={})):
    p = _project(pid)
    c = store.load_clip(pid, cid)
    if not c:
        raise HTTPException(404, "Clip not found")
    if jobs.is_active(f"{pid}:{cid}"):
        raise HTTPException(409, "This clip is already rendering.")
    start, end = _validate_range(p, body.get("start", c["start"]), body.get("end", c["end"]))

    def apply(o):
        o.update(start=start, end=end)
        if body.get("edit") is not None:
            o["edit"] = compose.merge_edit(body["edit"])
        if body.get("title") is not None:
            o["title"] = body["title"]
    c = store.update_clip(pid, cid, apply)
    if c["edit"].get("facecam"):
        store.update_project(pid, lambda o: o.update(facecam=c["edit"]["facecam"]))
    jobs.submit("render", pid, lambda job: pipeline.run_render(job, cid), cid=cid)
    return store.load_clip(pid, cid)


@app.post("/api/projects/{pid}/story")
def story_plan(pid: str, body: dict = Body(...)):
    """The story cut of a range — which parts the reel keeps — for the editor's story timeline.
    body: {start, end, target: "auto"|30|45|60|90, keep: [[a, b]], drop: [[a, b]], hook: bool, hook_len}"""
    p = _project(pid)
    start, end = _validate_range(p, body.get("start"), body.get("end"))

    def ranges(v):
        out = []
        for r in v or []:
            try:
                a, b = float(r[0]), float(r[1])
            except (TypeError, ValueError, IndexError):
                continue
            if b > a:
                out.append([a, b])
        return out or None
    try:
        plan = pipeline.story_plan(p, start, end, target=body.get("target") or "auto", keep=ranges(body.get("keep")),
                                   drop=ranges(body.get("drop")), hook=bool(body.get("hook", True)),
                                   hook_len=float(body.get("hook_len") or 2.0))
    except Exception as e:
        raise HTTPException(500, f"Couldn't plan the story: {str(e)[:300]}")
    plan["story_mode"] = compose.story_mode({"story": "auto", "story_len": body.get("target") or "auto"}, start, end)
    return plan


@app.get("/api/projects/{pid}/words")
def range_words(pid: str, start: float, end: float):
    """Caption words (stream time) for a range — used by the caption text editor before the first render."""
    _project(pid)
    from .signals import transcript as trmod
    tr = trmod.english_only(store.read_json(store.project_dir(pid) / "transcript.json"))
    source = "none" if not tr else (f"whisper · {tr['mode']}" if tr.get("mode") else "youtube")
    return {"words": [[round(s + start, 3), round(e + start, 3), w] for s, e, w in trmod.words_between(tr, start, end)],
            "source": source}


@app.get("/api/projects/{pid}/clips/{cid}/words")
def clip_words(pid: str, cid: str):
    p = _project(pid)
    c = store.load_clip(pid, cid)
    if not c:
        raise HTTPException(404, "Clip not found")
    words, source = compose.clip_words_absolute(p, c)
    return {"words": words, "source": source}


@app.get("/api/projects/{pid}/clips/{cid}")
def get_clip(pid: str, cid: str):
    _project(pid)
    c = store.load_clip(pid, cid)
    if not c:
        raise HTTPException(404, "Clip not found")
    return c


@app.post("/api/projects/{pid}/clips/{cid}/cancel")
def cancel_clip(pid: str, cid: str):
    _project(pid)
    return {"ok": jobs.cancel(f"{pid}:{cid}")}


@app.delete("/api/projects/{pid}/clips/{cid}")
def delete_clip(pid: str, cid: str):
    _project(pid)
    jobs.cancel(f"{pid}:{cid}")
    time.sleep(0.3)
    store.delete_clip(pid, cid)
    return {"ok": True}


# --------------------------------------------------------------------------- files

app.mount("/media", StaticFiles(directory=str(config.DATA_DIR)), name="media")
app.mount("/", StaticFiles(directory=str(config.WEB_DIR), html=True), name="web")
