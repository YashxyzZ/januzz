"""Getting data from YouTube / Twitch / Kick (via yt-dlp) or from a local video file.

Efficiency rule: never download the full HD stream. We only fetch
  * metadata + "Most replayed" heatmap (KBs),
  * chat replay, captions, top comments (KBs-MBs),
  * low-bitrate audio and a 144p video copy for signals,
and later grab HD video only for the exact clips you approve.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from . import tools
from .tools import Cancelled, CommandFailed

YOUTUBE_ID_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|live/|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})")


class IngestError(RuntimeError):
    pass


def youtube_id(url: str | None) -> str | None:
    m = YOUTUBE_ID_RE.search(url or "")
    return m.group(1) if m else None


_seen_lock = threading.Lock()
_seen: dict[int, set[str]] = {}  # per job-log function, shared by the parallel downloads of one analysis


class _Logger:
    """Routes yt-dlp messages into the job log instead of the console (each distinct message once per job)."""

    def __init__(self, log=None):
        self._log = log

    def _emit(self, text: str) -> None:
        if not self._log:
            return
        with _seen_lock:
            if len(_seen) > 64:
                _seen.clear()
            # job.log is a bound method (a new object on every access), so key on the job behind it
            seen = _seen.setdefault(id(getattr(self._log, "__self__", self._log)), set())
            if text in seen:
                return
            seen.add(text)
        self._log(text)

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        if "Falling back" in msg:
            return
        if "m3u8 information" in msg:
            # YouTube's backup playlist host is blocked by the antivirus on some PCs; the normal links still work.
            self._emit("Note: YouTube's backup playlist was blocked (antivirus/firewall) — using the normal links instead.")
            return
        self._emit("yt-dlp: " + re.sub(r"^\[youtube\] [\w-]+: ", "", str(msg))[:400])

    def error(self, msg):
        self._emit("yt-dlp error: " + str(msg)[:600])


def base_opts(settings: dict, log=None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": _Logger(log),
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "noplaylist": True,
        "overwrites": True,
        "color": "no_color",
    }
    dn = tools.deno()
    if dn:
        opts["js_runtimes"] = {"deno": {"path": dn}}
    ff = tools.find("ffmpeg")
    if ff:
        opts["ffmpeg_location"] = str(Path(ff).parent)
    if settings.get("cookies_file"):
        opts["cookiefile"] = settings["cookies_file"]
    elif settings.get("cookies_from_browser"):
        opts["cookiesfrombrowser"] = (settings["cookies_from_browser"],)
    return opts


def _ydl(opts: dict):
    import yt_dlp
    return yt_dlp.YoutubeDL(opts)


def _friendly(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return ("YouTube asked to confirm you're not a bot. In Settings, set 'Cookies from browser' "
                "to the browser where you're signed in to YouTube (e.g. edge or chrome), then try again.")
    if "private video" in low or "members-only" in low or "join this channel" in low:
        return "This video is private or members-only, so it can't be downloaded."
    if "wrong_version_number" in low or ("ssl" in low and "giving up" in low):
        return ("The download from YouTube kept getting cut off. On this PC that's the Seqrite antivirus "
                "web protection (or an unstable network) interrupting YouTube's video servers. Click Re-analyze to "
                "try again — it resumes where it stopped. If it keeps failing, ask IT to allow *.googlevideo.com in "
                "Seqrite, or try on another network (e.g. a phone hotspot).")
    if "javascript runtime" in low or "js runtime" in low or "jsc" in low and "deno" in low:
        return "yt-dlp needs Deno for YouTube. Run setup.ps1 (or: winget install DenoLand.Deno) and restart Januzz."
    return msg[:800]


# --------------------------------------------------------------------------- probe

def _caption_choice(info: dict) -> tuple[str, str] | None:
    """Only genuinely English captions: hand-made English subtitles, or YouTube's automatic captions
    when YouTube heard the stream as English. YouTube often mis-hears Hindi/Marathi/English mixes
    (one stream came back as Arabic), so everything else is transcribed by Whisper instead."""
    subs = {k for k in (info.get("subtitles") or {}) if k != "live_chat"}
    autos = set((info.get("automatic_captions") or {}).keys())
    for k in sorted(subs):
        if k == "en" or k.startswith("en-"):
            return ("manual", k)
    if "en-orig" in autos:
        return ("auto", "en-orig")
    return None


def probe(url: str, settings: dict, log=None) -> dict:
    # Metadata only: don't fail just because formats aren't available (e.g. live streams).
    opts = base_opts(settings, log) | {"skip_download": True, "ignore_no_formats_error": True}
    try:
        with _ydl(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise IngestError(_friendly(e)) from e
    if not info:
        raise IngestError("Could not read that link.")
    if info.get("_type") == "playlist":
        raise IngestError("That link is a playlist or channel. Paste the link of one video or stream.")
    if not info.get("formats") and info.get("live_status") not in ("is_live", "is_upcoming"):
        raise IngestError(
            "YouTube's video list couldn't be downloaded. On this PC that usually means the security software "
            "(e.g. Seqrite / a company firewall) is blocking manifest.googlevideo.com — ask IT to allow it, or "
            "try on another network. If the stream ended very recently, YouTube may also still be processing it.")
    subs = info.get("subtitles") or {}
    return {
        "kind": "url",
        "url": info.get("webpage_url") or url,
        "video_id": info.get("id"),
        "youtube_id": youtube_id(info.get("webpage_url") or url) if (info.get("extractor_key") or "").lower().startswith("youtube") else None,
        "extractor": info.get("extractor_key"),
        "title": info.get("title") or "Untitled",
        "channel": info.get("channel") or info.get("uploader") or "",
        "channel_url": info.get("channel_url") or info.get("uploader_url") or "",
        "channel_id": info.get("channel_id") or "",
        "uploader_id": info.get("uploader_id") or "",
        "uploader_url": info.get("uploader_url") or "",
        "duration": float(info.get("duration") or 0),
        "live_status": info.get("live_status"),
        "start_ts": info.get("release_timestamp") or info.get("timestamp"),
        "thumbnail": info.get("thumbnail"),
        "language": info.get("language"),
        "view_count": info.get("view_count"),
        "comment_count": info.get("comment_count"),
        "heatmap": info.get("heatmap") or [],
        "chapters": [{"start": c.get("start_time", 0), "end": c.get("end_time", 0), "title": c.get("title", "")}
                     for c in (info.get("chapters") or [])],
        "has_live_chat": "live_chat" in subs,
        "caption": _caption_choice(info),
        "width": info.get("width"),
        "height": info.get("height"),
    }


# --------------------------------------------------------------------------- downloads

def _download(url: str, extra: dict, settings: dict, log=None, cancel=None, on_frac=None) -> None:
    def hook(d):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if on_frac and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                on_frac(min(1.0, (d.get("downloaded_bytes") or 0) / total))
            elif d.get("fragment_count"):
                on_frac(min(1.0, (d.get("fragment_index") or 0) / d["fragment_count"]))

    # Antivirus web filters (Seqrite here) and flaky Wi-Fi sometimes cut a download from YouTube's video
    # servers half way ("SSL: WRONG_VERSION_NUMBER", "connection reset"). Each new attempt asks YouTube for
    # fresh links (often a different server) and resumes the partial file instead of starting over.
    attempts = 4
    for attempt in range(1, attempts + 1):
        opts = base_opts(settings, log) | {"retries": 10, "file_access_retries": 5,
                                           "retry_sleep_functions": {"http": lambda n: min(1.5 * (n + 1), 8)}} | extra
        opts["progress_hooks"] = [hook]
        if attempt > 1:
            opts["overwrites"] = False
            opts["continuedl"] = True
        try:
            with _ydl(opts) as ydl:
                # Read the format list first so links to a blocked YouTube server can be switched to a backup.
                info = ydl.extract_info(url, download=False, process=False)
                if info and info.get("_type", "video") == "video" and info.get("formats"):
                    _unblock_info(info, log)
                    ydl.process_ie_result(info, download=True)
                else:
                    ydl.download([url])
            return
        except Cancelled:
            raise
        except Exception as e:
            if cancel is not None and cancel.is_set():
                raise Cancelled() from e
            if attempt < attempts and _is_network_error(e):
                if log:
                    log(f"Download interrupted ({_short(e)}) — retrying {attempt + 1}/{attempts} and resuming…")
                for _ in range(int(2 * attempt / 0.25)):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled() from e
                    time.sleep(0.25)
                continue
            raise IngestError(_friendly(e)) from e


_NET_ERRORS = ("ssl", "wrong_version_number", "connection reset", "connection aborted", "timed out",
               "incompleteread", "giving up after", "remote end closed", "eof occurred", "10054", "10060",
               "temporarily unavailable", "http error 5", "unable to download")


def _is_network_error(e: Exception) -> bool:
    low = str(e).lower()
    return any(k in low for k in _NET_ERRORS) and "private video" not in low and "sign in" not in low


def _short(e: Exception) -> str:
    return re.sub(r"\s+", " ", str(e).replace("ERROR:", "")).strip()[:120]


def _find_output(workdir: Path, stem: str) -> Path | None:
    for p in sorted(workdir.glob(stem + ".*")):
        if p.suffix in (".part", ".ytdl", ".tmp") or p.name.endswith(".part"):
            continue
        return p
    return None


_OFFSET_RE = re.compile(rb'"videoOffsetTimeMsec"\s*:\s*"(\d+)"')


def _last_chat_offset(path: Path) -> float:
    for p in (path, path.with_name(path.name + ".part")):
        try:
            size = p.stat().st_size
            with open(p, "rb") as f:
                f.seek(max(0, size - 65536))
                tail = f.read()
            offsets = _OFFSET_RE.findall(tail)
            if offsets:
                return max(int(o) for o in offsets) / 1000.0
        except OSError:
            continue
    return 0.0


def download_chat(url: str, workdir: Path, settings: dict, duration: float, log=None, cancel=None,
                  on_frac=None) -> Path | None:
    """YouTube live chat replay → chat.live_chat.json (one JSON object per line)."""
    target = workdir / "chat.live_chat.json"
    stop = threading.Event()

    def monitor():
        while not stop.wait(2.0):
            if on_frac and duration:
                on_frac(min(0.99, _last_chat_offset(target) / duration))

    t = threading.Thread(target=monitor, daemon=True)
    t.start()
    try:
        _download(url, {"skip_download": True, "writesubtitles": True, "subtitleslangs": ["live_chat"],
                        "outtmpl": {"default": str(workdir / "chat.%(ext)s")}}, settings, log, cancel)
    finally:
        stop.set()
    return target if target.exists() and target.stat().st_size > 0 else None


def download_captions(url: str, choice: tuple[str, str], workdir: Path, settings: dict, log=None,
                      cancel=None) -> Path | None:
    kind, lang = choice
    _download(url, {"skip_download": True, "writesubtitles": kind == "manual",
                    "writeautomaticsub": kind == "auto", "subtitleslangs": [lang],
                    "subtitlesformat": "json3/vtt/best",
                    "outtmpl": {"default": str(workdir / "captions.%(ext)s")}}, settings, log, cancel)
    for ext in ("json3", "vtt", "srv3", "ttml"):
        hits = list(workdir.glob(f"captions*.{ext}"))
        if hits:
            return hits[0]
    return None


def fetch_comments(url: str, settings: dict, max_comments: int = 400, log=None) -> list[dict]:
    opts = base_opts(settings, log) | {
        "skip_download": True,
        "getcomments": True,
        "extractor_args": {"youtube": {"max_comments": [str(max_comments), str(max_comments), "0", "0"],
                                       "comment_sort": ["top"]}},
    }
    try:
        with _ydl(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise IngestError(_friendly(e)) from e
    return [{"text": c.get("text") or "", "likes": int(c.get("like_count") or 0)}
            for c in (info or {}).get("comments") or []]


def download_audio(url: str, workdir: Path, settings: dict, log=None, cancel=None, on_frac=None) -> Path:
    _download(url, {"format": "worstaudio[acodec!=none]/bestaudio/worst",
                    "outtmpl": {"default": str(workdir / "audio.%(ext)s")}}, settings, log, cancel, on_frac)
    p = _find_output(workdir, "audio")
    if not p:
        raise IngestError("Audio download finished but no file was found.")
    return p


def download_proxy(url: str, workdir: Path, settings: dict, log=None, cancel=None, on_frac=None) -> Path:
    _download(url, {"format": "worstvideo[height>=120][vcodec!=none]/worstvideo/worst",
                    "outtmpl": {"default": str(workdir / "proxy.%(ext)s")}}, settings, log, cancel, on_frac)
    p = _find_output(workdir, "proxy")
    if not p:
        raise IngestError("Low-res video download finished but no file was found.")
    return p


# --------------------------------------------------------------------------- direct stream URLs

_url_cache: dict[tuple, tuple[float, list[dict]]] = {}
_url_lock = threading.Lock()


# --------------------------------------------------------------------------- blocked YouTube servers
# On some networks one of YouTube's cache servers (e.g. rr3---sn-pouxjivoapox-cvhs.googlevideo.com) is blocked
# by the antivirus/firewall: every secure connection to it fails with "WRONG_VERSION_NUMBER" / "unexpected TLS
# packet". Each YouTube link also names backup servers in its "mn" parameter, so we test the chosen server
# and switch the link to a backup that works. Results are remembered for 15 minutes.

_host_state: dict[str, tuple[float, bool]] = {}
_host_lock = threading.Lock()


def _host_reachable(host: str) -> bool:
    import socket
    import ssl
    now = time.time()
    with _host_lock:
        hit = _host_state.get(host)
        if hit and now - hit[0] < 900:
            return hit[1]
    ok = False
    try:
        with socket.create_connection((host, 443), timeout=8) as sock:
            with ssl.create_default_context().wrap_socket(sock, server_hostname=host):
                ok = True
    except (OSError, ssl.SSLError):
        ok = False
    with _host_lock:
        _host_state[host] = (now, ok)
    return ok


def unblock_url(url: str, log=None) -> str:
    """The same media link, pointed at a YouTube server this PC can actually reach."""
    from urllib.parse import parse_qs, urlparse
    p = urlparse(url)
    host = p.hostname or ""
    if not host.endswith(".googlevideo.com") or _host_reachable(host):
        return url
    q = parse_qs(p.query)
    m = re.match(r"rr(\d+)---(sn-[a-z0-9-]+)\.googlevideo\.com$", host)
    nums = list(dict.fromkeys([m.group(1) if m else "1", *q.get("mvi", []), *q.get("fvip", []), "1", "2", "3", "4", "5"]))
    backups = [sn for sn in (q.get("mn", [""])[0]).split(",") if sn and (not m or sn != m.group(2))]
    for sn in backups:
        for n in nums:
            alt = f"rr{n}---{sn}.googlevideo.com"
            if _host_reachable(alt):
                if log:
                    _Logger(log)._emit(f"YouTube server {host.split('.')[0]} is blocked on this network — using backup {alt.split('.')[0]}.")
                return p._replace(netloc=alt).geturl()
    return url


def _unblock_info(info: dict, log=None) -> None:
    for f in (info.get("formats") or []):
        if f.get("url"):
            f["url"] = unblock_url(f["url"], log)


def resolve(url: str, settings: dict, max_height: int = 1080, video_only: bool = False, log=None,
            fresh: bool = False) -> list[dict]:
    """Ask yt-dlp for direct media URLs (cached ~1 hour; YouTube links expire after a few hours)."""
    key = (url, max_height, video_only)
    with _url_lock:
        hit = _url_cache.get(key)
        if hit and not fresh and time.time() - hit[0] < 3600:
            return hit[1]
    h = int(max_height)
    if video_only:
        fmt = f"bv*[height<={h}]/b[height<={h}]/bv*/b"
    else:
        fmt = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    # Highest resolution first, then frame rate; H.264 only breaks ties (it decodes fastest).
    opts = base_opts(settings, log) | {"skip_download": True, "format": fmt,
                                       "format_sort": [f"res:{h}", "fps", "vcodec:h264", "acodec:m4a"]}
    try:
        with _ydl(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise IngestError(_friendly(e)) from e
    fmts = info.get("requested_formats") or [info]
    streams = []
    for f in fmts:
        if not f.get("url"):
            continue
        streams.append({
            "url": unblock_url(f["url"], log),
            "headers": f.get("http_headers") or info.get("http_headers") or {},
            "protocol": f.get("protocol") or "",
            "has_video": (f.get("vcodec") or "none") != "none",
            "has_audio": (f.get("acodec") or "none") != "none",
            "height": f.get("height"),
        })
    if not streams:
        raise IngestError("yt-dlp returned no playable stream URL.")
    with _url_lock:
        _url_cache[key] = (time.time(), streams)
    return streams


def _input_args(stream: dict, start: float) -> list[str]:
    args: list[str] = []
    if stream["url"].startswith("http"):
        args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        hdrs = stream.get("headers") or {}
        ua = hdrs.get("User-Agent")
        other = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items() if k.lower() != "user-agent")
        if ua:
            args += ["-user_agent", ua]
        if other:
            args += ["-headers", other]
    args += ["-ss", f"{max(0.0, start):.3f}", "-i", stream["url"]]
    return args


def _progress_parser(duration: float, on_frac):
    def parse(line: str):
        if on_frac and duration and line.startswith("out_time_us="):
            try:
                on_frac(min(1.0, int(line.split("=", 1)[1]) / 1e6 / duration))
            except ValueError:
                pass
    return parse


def fetch_section(project: dict, start: float, end: float, out_path: Path, settings: dict, *,
                  max_height: int = 1080, cancel=None, on_frac=None, log=None) -> Path:
    """Frame-exact copy of [start, end] in HD. Kept near-lossless so the final render starts from the
    best possible picture (the facecam gets enlarged a lot, so every detail counts)."""
    src = project["source"]
    dur = max(0.5, end - start)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.stem + ".tmp.mp4")
    enc = [*tools.intermediate_args(tools.pick_encoder(settings.get("encoder", "auto"))),
           "-c:a", "aac", "-b:a", "320k", "-ar", "48000"]
    if src["kind"] == "local":
        cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", src["path"],
               "-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0?", *enc,
               "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp)]
        tools.run(cmd, cancel=cancel, on_line=_progress_parser(dur, on_frac), timeout=3600)
        tmp.replace(out_path)
        return out_path

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            streams = resolve(src["url"], settings, max_height=max_height, log=log, fresh=attempt > 0)
            cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y"]
            for s in streams:
                cmd += _input_args(s, start)
            cmd += ["-t", f"{dur:.3f}"]
            if len(streams) >= 2:
                vi = next((i for i, s in enumerate(streams) if s["has_video"]), 0)
                ai = next((i for i, s in enumerate(streams) if s["has_audio"]), 1)
                cmd += ["-map", f"{vi}:v:0", "-map", f"{ai}:a:0"]
            else:
                cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
            cmd += [*enc, "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp)]
            tools.run(cmd, cancel=cancel, on_line=_progress_parser(dur, on_frac), timeout=3600)
            tmp.replace(out_path)
            return out_path
        except Cancelled:
            raise
        except (CommandFailed, IngestError) as e:
            last_err = e
            if log:
                log(f"Direct HD fetch failed (attempt {attempt + 1}): {str(e)[:300]}")
    # Fallback: let yt-dlp cut the section itself.
    if log:
        log("Falling back to yt-dlp section download…")
    from yt_dlp.utils import download_range_func
    stem = out_path.with_name(out_path.stem + ".ydl")
    h = int(max_height)
    _download(src["url"], {
        "format": f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b",
        "download_ranges": download_range_func(None, [(start, end)]),
        "force_keyframes_at_cuts": True,
        "merge_output_format": "mp4",
        "outtmpl": {"default": str(stem) + ".%(ext)s"},
    }, settings, log, cancel, on_frac)
    got = _find_output(out_path.parent, stem.name)
    if not got:
        raise IngestError(f"Could not download the clip section. Last error: {last_err}")
    got.replace(out_path)
    return out_path


def contact_sheet(project: dict, start: float, end: float, out_path: Path, settings: dict, *,
                  cols: int = 4, rows: int = 2, tile_w: int = 384, cancel=None, log=None) -> Path:
    """One JPEG with cols×rows frames spread across [start, end] — what the AI judge looks at."""
    n = cols * rows
    dur = max(1.0, end - start)
    tile_h = int(round(tile_w * 9 / 16 / 2) * 2)
    vf = (f"fps={(n + 0.5) / dur:.5f},scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
          f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2,tile={cols}x{rows}:padding=4:color=black")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    src = project["source"]
    if src["kind"] == "local":
        inputs = ["-ss", f"{start:.3f}", "-i", src["path"]]
    else:
        streams = resolve(src["url"], settings, max_height=360, video_only=True, log=log)
        inputs = _input_args(streams[0], start)
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", *inputs, "-t", f"{dur:.3f}", "-an",
           "-vf", vf, "-frames:v", "1", "-q:v", "4", str(out_path)]
    tools.run(cmd, cancel=cancel, timeout=600)
    if not out_path.exists():
        raise IngestError("Contact sheet was not created.")
    return out_path


def grab_frame(project: dict, t: float, out_path: Path, settings: dict, max_height: int = 720,
               log=None) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    src = project["source"]
    if src["kind"] == "local":
        inputs = ["-ss", f"{t:.3f}", "-i", src["path"]]
    else:
        streams = resolve(src["url"], settings, max_height=max_height, video_only=True, log=log)
        inputs = _input_args(streams[0], t)
    cmd = [tools.ffmpeg(), "-hide_banner", "-nostdin", "-y", *inputs, "-frames:v", "1",
           "-vf", f"scale=-2:'min({max_height},ih)'", "-q:v", "3", str(out_path)]
    tools.run(cmd, timeout=180)
    return out_path


def local_source(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        raise IngestError(f"File not found: {path}")
    info = tools.media_info(p)
    if not info["has_video"]:
        raise IngestError("That file has no video stream.")
    return {
        "kind": "local", "path": str(p.resolve()), "title": p.stem, "channel": "", "channel_url": "",
        "duration": info["duration"], "live_status": None, "start_ts": p.stat().st_mtime,
        "thumbnail": None, "heatmap": [], "chapters": [], "has_live_chat": False, "caption": None,
        "width": info["width"], "height": info["height"], "youtube_id": None, "url": None,
    }
