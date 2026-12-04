"""The one channel Januzz works for: list its streams and check that a video belongs to it."""
from __future__ import annotations

import threading
import time

from . import ingest, store
from .config import CHANNEL, DATA_DIR

CACHE = DATA_DIR / "channel.json"
CACHE_SECONDS = 20 * 60
_lock = threading.Lock()


class NotOurChannel(ingest.IngestError):
    pass


def owns(info: dict) -> bool:
    """True if the probed video was uploaded by the channel."""
    cid = (info.get("channel_id") or "").strip()
    if cid and cid == CHANNEL["id"]:
        return True
    handle = CHANNEL["handle"].lower()
    for key in ("uploader_id", "channel_url", "uploader_url"):
        v = (info.get(key) or "").lower()
        if v and (v == handle or v.rstrip("/").endswith("/" + handle)):
            return True
    return False


def require(info: dict) -> None:
    """Kept for callers that still want the old one-channel rule (Januzz itself no longer uses it)."""
    if not owns(info):
        who = info.get("channel") or "another channel"
        raise NotOurChannel(f"Januzz only makes clips from {CHANNEL['name']}'s streams — this video is from {who}.")


def creator(src: dict | None) -> dict:
    """Name, @handle and channel link for whoever made this stream. Januzz's home channel by default;
    any other YouTube channel when the link is from somewhere else (credits, end card, post text)."""
    src = src or {}
    if not src.get("channel") or owns(src):
        return {"name": CHANNEL["name"], "handle": CHANNEL["handle"], "url": CHANNEL["url"], "own": True}
    name = src.get("channel") or "the streamer"
    handle = (src.get("uploader_id") or "").strip()
    if not handle.startswith("@"):
        url = src.get("uploader_url") or src.get("channel_url") or ""
        tail = url.rstrip("/").rsplit("/", 1)[-1] if url else ""
        handle = tail if tail.startswith("@") else "@" + "".join(ch for ch in name if ch.isalnum())
    url = src.get("uploader_url") or src.get("channel_url") or f"https://www.youtube.com/{handle}"
    return {"name": name, "handle": handle, "url": url, "own": False}


def _thumb(entry: dict) -> str:
    vid = entry.get("id")
    return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""


def _fetch(settings: dict) -> dict:
    import yt_dlp
    out = {"channel": dict(CHANNEL), "streams": [], "fetched": time.time()}
    seen = set()
    for tab, kind in (("streams", "stream"), ("videos", "video")):
        opts = ingest.base_opts(settings) | {"extract_flat": "in_playlist", "playlistend": 60, "skip_download": True}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"{CHANNEL['url']}/{tab}", download=False) or {}
        except Exception as e:
            if tab == "streams":
                raise ingest.IngestError(ingest._friendly(e)) from e
            continue
        if tab == "streams":
            thumbs = info.get("thumbnails") or []
            avatar = next((t.get("url") for t in thumbs if "avatar" in str(t.get("id", ""))), None)
            banner = max((t for t in thumbs if str(t.get("id", "")).isdigit()), key=lambda t: t.get("width") or 0,
                         default={}).get("url")
            out["channel"].update(followers=info.get("channel_follower_count"), avatar=avatar, banner=banner,
                                  description=(info.get("description") or "")[:300])
        for e in info.get("entries") or []:
            if not e or not e.get("id") or e["id"] in seen:
                continue
            seen.add(e["id"])
            out["streams"].append({
                "id": e["id"], "kind": kind, "title": e.get("title") or "",
                "url": f"https://www.youtube.com/watch?v={e['id']}",
                "duration": e.get("duration"), "views": e.get("view_count"),
                "live_status": e.get("live_status"), "timestamp": e.get("timestamp"), "thumbnail": _thumb(e),
            })
    return out


def streams(settings: dict, refresh: bool = False) -> dict:
    with _lock:
        cached = store.read_json(CACHE)
        if cached and not refresh and time.time() - cached.get("fetched", 0) < CACHE_SECONDS:
            return cached
        try:
            data = _fetch(settings)
        except ingest.IngestError:
            if cached:  # offline or blocked: show the last list we had
                cached["stale"] = True
                return cached
            raise
        store.write_json(CACHE, data)
        return data
