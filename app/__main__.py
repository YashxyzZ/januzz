"""Start Januzz:  python -m app   (add --no-browser to skip opening the browser).

If a Januzz is already running (for example an older version left open in another window), it is
stopped and replaced, so double-clicking start.bat always gives you the newest code."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from .config import HOST, PORT


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((host, port)) != 0


def _is_januzz(url: str) -> bool:
    # /api/ping answers instantly; older builds only have /api/status, whose first call probes
    # ffmpeg/yt-dlp and can take several seconds, so it gets a long timeout.
    for path, timeout in (("api/ping", 5), ("api/status", 30)):
        try:
            with urllib.request.urlopen(url + path, timeout=timeout) as r:
                if "version" in json.loads(r.read().decode("utf-8")):
                    return True
        except Exception:
            continue
    return False


def _stop_old(url: str) -> bool:
    """Ask the running Januzz to quit; if it is too old to understand that, end its process."""
    try:
        req = urllib.request.Request(url + "api/admin/shutdown", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        if sys.platform == "win32":
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[1].endswith(f":{PORT}") and parts[3] == "LISTENING":
                    subprocess.run(["taskkill", "/PID", parts[4], "/F"], capture_output=True)
    for _ in range(40):
        if _port_free(HOST, PORT):
            return True
        time.sleep(0.25)
    return False


def main() -> None:
    url = f"http://{HOST}:{PORT}/"
    if not _port_free(HOST, PORT):
        if _is_januzz(url):
            print("  An older Januzz is still running — replacing it with this version…", flush=True)
            if not _stop_old(url):
                print(f"  Couldn't stop it. Close the other Januzz window and run start.bat again.", flush=True)
                return
        else:
            print(f"  Port {PORT} is used by another program. Set JANUZZ_PORT to a free port.", flush=True)
            return
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"\n  Januzz is running at {url}\n  Keep this window open. Press Ctrl+C to stop.\n", flush=True)
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
