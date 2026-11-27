"""Localhost launcher for the ScriptsMCP Windows desktop app (pywebview + uvicorn)."""

from __future__ import annotations

import secrets
import socket
import threading
import time
import webbrowser

import uvicorn

from app.backend import create_app
from scripts_mcp.config import Config


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def launch_ui(*, browser: bool = False, no_open: bool = False, port: int = 0) -> None:
    """Start FastAPI on 127.0.0.1:<port> and open pywebview or browser."""
    cfg = Config()
    token = secrets.token_urlsafe(32)
    chosen_port = port or _free_port()
    url = f"http://127.0.0.1:{chosen_port}/"
    # Token travels in the URL fragment: browsers never send it to the server.
    launch_url = f"{url}#token={token}"
    fastapi_app = create_app(cfg, token=token)

    server = uvicorn.Server(
        uvicorn.Config(fastapi_app, host="127.0.0.1", port=chosen_port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.4)
    print(f"ScriptsMCP UI running at {url}", flush=True)
    if no_open:
        print(f"Open this URL to sign in (keep it private): {launch_url}", flush=True)

    if no_open:
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    if browser:
        webbrowser.open(launch_url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    import webview

    webview.create_window("ScriptsMCP Library", launch_url, width=1280, height=820)
    webview.start()
    server.should_exit = True
