"""Open Personal Agent（Open-Pagent）Windows 便携版启动器：启动本机服务并打开 Edge/Chrome 应用窗口。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def choose_port() -> int:
    for port in range(8000, 8031):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 8000


def find_browser_app() -> str | None:
    if sys.platform != "win32":
        return None
    roots = [
        os.getenv("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.getenv("PROGRAMFILES", r"C:\Program Files"),
        os.getenv("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")),
    ]
    candidates = [
        ("Microsoft", "Edge", "Application", "msedge.exe"),
        ("Google", "Chrome", "Application", "chrome.exe"),
        ("Chromium", "Application", "chrome.exe"),
    ]
    for root in roots:
        for parts in candidates:
            path = Path(root).joinpath(*parts)
            if path.is_file():
                return str(path)
    return None


def open_app_window(url: str) -> None:
    browser = find_browser_app()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}"], close_fds=True)
            return
        except OSError:
            pass
    webbrowser.open(url)


def wait_and_open(port: int) -> None:
    health = f"http://127.0.0.1:{port}/health"
    for _ in range(180):
        try:
            with urllib.request.urlopen(health, timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(0.25)
    open_app_window(f"http://127.0.0.1:{port}/?ui=opa-2027.01.01-g")


def main() -> None:
    if sys.platform == "win32":
        data_root = Path(os.getenv("APPDATA", str(Path.home()))) / "OPAA"
    else:
        data_root = Path.home() / "OPAA"
    data_root.mkdir(parents=True, exist_ok=True)
    port = int(os.getenv("OPAA_PORT") or choose_port())
    os.environ["OPAA_DATA_DIR"] = str(data_root)
    os.environ["OPAA_HOST"] = "127.0.0.1"
    os.environ["OPAA_PORT"] = str(port)
    os.environ.setdefault("OPAA_LOG_LEVEL", "warning")

    import uvicorn
    from apps.server.opaa.main import app

    threading.Thread(target=wait_and_open, args=(port,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level=os.getenv("OPAA_LOG_LEVEL", "warning"), timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
