"""Background jobs (analysis, AI judging, rendering) with progress, logs and cancel."""
from __future__ import annotations

import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from . import store
from .tools import Cancelled

_analysis_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="analyze")
_render_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="render")
_active: dict[str, "Job"] = {}
_lock = threading.Lock()


class Job:
    def __init__(self, key: str, kind: str, pid: str, cid: str | None = None):
        self.key, self.kind, self.pid, self.cid = key, kind, pid, cid
        self.cancel = threading.Event()
        self._last_write = 0.0
        self._wlock = threading.Lock()

    # Writes go into project.json["job"] (analysis) or clip.json["job"] (render).
    def _apply(self, fn) -> None:
        def wrap(obj):
            fn(obj.setdefault("job", {}))
        if self.cid:
            store.update_clip(self.pid, self.cid, wrap)
        else:
            store.update_project(self.pid, wrap)

    def _write(self, fields: dict, force: bool = False) -> None:
        with self._wlock:
            now = time.time()
            if not force and now - self._last_write < 0.5:
                return
            self._last_write = now
        self._apply(lambda job: job.update(fields))

    def stage(self, name: str, message: str = "") -> None:
        self.check()
        self._write({"stage": name, "message": message, "progress": 0.0}, force=True)
        self.log(f"{name} — {message}" if message else name)

    def progress(self, frac: float, message: str | None = None) -> None:
        fields = {"progress": round(max(0.0, min(1.0, float(frac))), 4)}
        if message is not None:
            fields["message"] = message
        self._write(fields)

    def log(self, text: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {text}"

        def add(job):
            logs = job.setdefault("log", [])
            logs.append(line[:2000])
            del logs[:-300]
        self._apply(add)

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()


def submit(kind: str, pid: str, fn, cid: str | None = None) -> Job:
    key = f"{pid}:{cid}" if cid else pid
    with _lock:
        if key in _active:
            raise RuntimeError("This is already running.")
        job = Job(key, kind, pid, cid)
        _active[key] = job
    job._write({"status": "queued", "kind": kind, "stage": "queued", "progress": 0.0,
                "message": "Waiting for a free worker…", "started": time.time(),
                "finished": None, "error": None, "log": []}, force=True)
    pool = _render_pool if kind == "render" else _analysis_pool

    def runner():
        job._write({"status": "running", "message": "Starting…"}, force=True)
        try:
            fn(job)
            job._write({"status": "done", "progress": 1.0, "message": "Done", "finished": time.time()}, force=True)
        except Cancelled:
            job.log("Cancelled by user")
            job._write({"status": "cancelled", "message": "Cancelled", "finished": time.time()}, force=True)
        except Exception as e:  # report every failure to the UI
            job.log("ERROR: " + str(e))
            job.log(traceback.format_exc()[-3000:])
            job._write({"status": "error", "error": str(e)[:3000], "message": "Failed",
                        "finished": time.time()}, force=True)
        finally:
            with _lock:
                _active.pop(key, None)

    pool.submit(runner)
    return job


def cancel(key: str) -> bool:
    with _lock:
        job = _active.get(key)
    if job:
        job.cancel.set()
        return True
    return False


def is_active(key: str) -> bool:
    with _lock:
        return key in _active


def mark_interrupted() -> None:
    """After a restart the old worker threads are gone — mark their jobs so the UI doesn't spin forever."""
    def fix(obj):
        job = obj.get("job") or {}
        if job.get("status") in ("queued", "running"):
            job.update(status="error", message="Interrupted",
                       error="Interrupted because the app was restarted. Run it again.")
            obj["job"] = job
    for p in store.list_projects():
        store.update_project(p["id"], fix)
        for c in store.list_clips(p["id"]):
            store.update_clip(p["id"], c["id"], fix)
