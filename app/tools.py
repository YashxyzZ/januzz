"""External tools: find ffmpeg / ffprobe / deno, run them safely, pick the fastest video encoder."""
from __future__ import annotations

import collections
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW: no console pop-ups


class ToolMissing(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


class CommandFailed(RuntimeError):
    def __init__(self, cmd: list[str], code: int, tail: str):
        self.code = code
        self.tail = tail
        name = Path(cmd[0]).stem if cmd else "command"
        super().__init__(f"{name} failed (exit {code}): {tail[-1500:]}")


# --------------------------------------------------------------------------- discovery

def _registry_path_dirs() -> list[str]:
    """PATH folders from the registry. winget adds tools there, but programs that were
    already running (like VS Code) don't see the change until restarted."""
    dirs: list[str] = []
    if not IS_WIN:
        return dirs
    try:
        import winreg
    except ImportError:
        return dirs
    keys = [
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root, sub in keys:
        try:
            with winreg.OpenKey(root, sub) as k:
                val, _ = winreg.QueryValueEx(k, "Path")
                dirs += [os.path.expandvars(p) for p in str(val).split(";") if p.strip()]
        except OSError:
            pass
    return dirs


def _search(tool: str) -> str | None:
    name = tool + (".exe" if IS_WIN else "")
    found = shutil.which(tool)
    if found:
        return found
    for d in _registry_path_dirs():
        c = Path(d) / name
        if c.is_file():
            return str(c)
    la = os.environ.get("LOCALAPPDATA")
    if la:
        links = Path(la) / "Microsoft" / "WinGet" / "Links" / name
        if links.is_file():
            return str(links)
        pkgs = Path(la) / "Microsoft" / "WinGet" / "Packages"
        if pkgs.is_dir():
            for pkg in pkgs.iterdir():
                if not pkg.is_dir():
                    continue
                for c in (pkg / name, *pkg.glob(f"*/{name}"), *pkg.glob(f"*/bin/{name}")):
                    if c.is_file():
                        return str(c)
    for c in (Path.home() / ".deno" / "bin" / name, Path("C:/ffmpeg/bin") / name):
        if c.is_file():
            return str(c)
    return None


_found: dict[str, str | None] = {}
_found_lock = threading.Lock()


def find(tool: str) -> str | None:
    with _found_lock:
        if tool not in _found or _found[tool] is None:
            _found[tool] = _search(tool)
        return _found[tool]


def ffmpeg() -> str:
    p = find("ffmpeg")
    if not p:
        raise ToolMissing("FFmpeg is not installed. Run setup.ps1, or: winget install Gyan.FFmpeg")
    return p


def ffprobe() -> str:
    p = find("ffprobe")
    if not p:
        raise ToolMissing("ffprobe is not installed (it comes with FFmpeg). Run setup.ps1.")
    return p


def deno() -> str | None:
    return find("deno")


def ensure_path() -> None:
    """Put the ffmpeg and deno folders on this process's PATH so yt-dlp and child processes find them."""
    current = os.environ.get("PATH", "")
    for tool in ("ffmpeg", "deno"):
        p = find(tool)
        if p:
            d = str(Path(p).parent)
            if d.lower() not in current.lower():
                current = d + os.pathsep + current
    os.environ["PATH"] = current


def has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# --------------------------------------------------------------------------- running

def _killer(proc: subprocess.Popen, cancel: threading.Event | None, timeout: float | None, flag: dict) -> None:
    start = time.time()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            flag["cancelled"] = True
            proc.kill()
            return
        if timeout and time.time() - start > timeout:
            flag["timeout"] = True
            proc.kill()
            return
        time.sleep(0.3)


def run(cmd: list[str], *, cwd: str | Path | None = None, cancel: threading.Event | None = None,
        timeout: float | None = None, on_line=None, check: bool = True) -> tuple[int, str, str]:
    """Run a command. Streams stdout lines to `on_line` (if given), kills it on cancel/timeout.
    Returns (exit code, stdout text, last lines of stderr)."""
    proc = subprocess.Popen(
        [str(c) for c in cmd], cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
    )
    err_tail: collections.deque[str] = collections.deque(maxlen=80)

    def read_err():
        for raw in iter(proc.stderr.readline, b""):
            err_tail.append(raw.decode("utf-8", "replace").rstrip())

    flag: dict = {}
    t_err = threading.Thread(target=read_err, daemon=True)
    t_kill = threading.Thread(target=_killer, args=(proc, cancel, timeout, flag), daemon=True)
    t_err.start()
    t_kill.start()
    out: list[str] = []
    for raw in iter(proc.stdout.readline, b""):
        line = raw.decode("utf-8", "replace")
        if on_line:
            try:
                on_line(line.rstrip("\r\n"))
            except Exception:  # never let a progress callback kill the job
                pass
        else:
            out.append(line)
    code = proc.wait()
    t_err.join(timeout=5)
    if flag.get("cancelled"):
        raise Cancelled()
    tail = "\n".join(err_tail)
    if flag.get("timeout"):
        raise CommandFailed(cmd, -1, "timed out. " + tail)
    if check and code != 0:
        raise CommandFailed(cmd, code, tail)
    return code, "".join(out), tail


@contextmanager
def stream_stdout(cmd: list[str], cancel: threading.Event | None = None):
    """Start a command and yield its process so the caller can read binary stdout in chunks."""
    proc = subprocess.Popen(
        [str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, bufsize=1024 * 1024,
    )
    flag: dict = {}
    t_kill = threading.Thread(target=_killer, args=(proc, cancel, None, flag), daemon=True)
    t_kill.start()
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if flag.get("cancelled"):
            raise Cancelled()


def media_info(path: str | Path) -> dict:
    code, out, _ = run([ffprobe(), "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", str(path)], timeout=120)
    data = json.loads(out or "{}")
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 30.0, "has_audio": False, "has_video": False}
    try:
        info["duration"] = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        pass
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not info["has_video"]:
            if (s.get("disposition") or {}).get("attached_pic"):
                continue
            info["has_video"] = True
            info["width"] = int(s.get("width") or 0)
            info["height"] = int(s.get("height") or 0)
            fr = s.get("avg_frame_rate") or s.get("r_frame_rate") or "30/1"
            try:
                num, den = fr.split("/")
                fps = float(num) / float(den) if float(den) else 30.0
                info["fps"] = fps if 1 < fps < 241 else 30.0
            except (ValueError, ZeroDivisionError):
                pass
            if not info["duration"] and s.get("duration"):
                info["duration"] = float(s["duration"])
        elif s.get("codec_type") == "audio":
            info["has_audio"] = True
    return info


# --------------------------------------------------------------------------- encoders

_encoder_cache: dict[str, bool] = {}


def _encoder_works(enc: str) -> bool:
    if enc in _encoder_cache:
        return _encoder_cache[enc]
    pix = "nv12" if enc == "h264_qsv" else "yuv420p"
    try:
        code, _, _ = run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                          "color=c=black:s=320x240:d=0.3", "-vf", f"format={pix}", "-c:v", enc,
                          "-f", "null", "-"], timeout=30, check=False)
        ok = code == 0
    except Exception:
        ok = False
    _encoder_cache[enc] = ok
    return ok


def pick_encoder(preference: str = "auto") -> str:
    if preference and preference != "auto":
        return preference if (preference == "libx264" or _encoder_works(preference)) else "libx264"
    for enc in ("h264_nvenc", "h264_qsv", "h264_amf"):
        if _encoder_works(enc):
            return enc
    return "libx264"


# Export quality → (hardware quality value, x264 CRF, x264 preset). Lower number = better picture, bigger file.
QUALITY = {
    "standard": (21, 20, "fast"),
    "high": (17, 17, "medium"),
    "max": (13, 14, "slow"),
}


def encoder_args(enc: str, quality: str = "high") -> list[str]:
    q_hw, crf, preset = QUALITY.get(quality, QUALITY["high"])
    if enc == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "slower" if quality == "max" else "medium",
                "-global_quality", str(q_hw), "-profile:v", "high", "-pix_fmt", "nv12"]
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p7" if quality == "max" else "p5", "-rc", "vbr",
                "-cq", str(q_hw), "-b:v", "0", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if enc == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", str(q_hw - 1),
                "-qp_p", str(q_hw + 1), "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high", "-pix_fmt", "yuv420p"]


def intermediate_args(enc: str) -> list[str]:
    """Near-lossless, fast settings for the downloaded HD section (it is edited again later)."""
    if enc == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "fast", "-global_quality", "10", "-pix_fmt", "nv12"]
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p3", "-rc", "vbr", "-cq", "10", "-b:v", "0", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "superfast", "-crf", "10", "-pix_fmt", "yuv420p"]


# --------------------------------------------------------------------------- status

def _first_line(cmd: list[str]) -> str:
    try:
        _, out, err = run(cmd, timeout=20, check=False)
        text = (out or err).strip().splitlines()
        return text[0] if text else ""
    except Exception:
        return ""


def status(encoder_pref: str = "auto") -> dict:
    ff = find("ffmpeg")
    dn = deno()
    try:
        import yt_dlp.version
        ytv = yt_dlp.version.__version__
    except Exception:
        ytv = ""
    st = {
        "python": sys.version.split()[0],
        # If the version check is slow (antivirus scanning ffmpeg.exe, or a busy PC) it still counts as found.
        "ffmpeg": (_first_line([ff, "-hide_banner", "-version"]) or f"ffmpeg ({Path(ff).name})") if ff else "",
        "ffmpeg_path": ff or "",
        "deno": _first_line([dn, "--version"]) if dn else "",
        "yt_dlp": ytv,
        "faster_whisper": has_module("faster_whisper"),
        "opencv": has_module("cv2"),
        "edge_tts": has_module("edge_tts"),
        "anthropic": has_module("anthropic"),
    }
    st["encoder"] = pick_encoder(encoder_pref) if ff else ""
    return st
