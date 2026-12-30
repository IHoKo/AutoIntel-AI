"""Start the API and the pages together, and stop them together."""

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType

import httpx

HOST = "127.0.0.1"
API_PORT = 8000
UI_PORT = 8501
# The public site sets this to 0.0.0.0. The API always stays private.
UI_HOST = os.environ.get("AUTOINTEL_UI_HOST", HOST)
_START_SECONDS = 180  # The first start may download the reranker.


class LaunchError(Exception):
    pass


def _stop(number: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def port_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def _wait_until_ready(process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + _START_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise LaunchError("The API stopped while starting. The reason is shown above.")
        try:
            if httpx.get(f"http://{HOST}:{API_PORT}/health", timeout=2).is_success:
                return
        except httpx.TransportError:
            time.sleep(0.3)
    raise LaunchError("The API took too long to start.")


def launch(say: Callable[[str], None]) -> None:
    for port in (API_PORT, UI_PORT):
        if not port_free(port):
            raise LaunchError(f"Port {port} is in use. Is the app already running?")
    processes: list[subprocess.Popen[bytes]] = []

    def start(*command: str) -> subprocess.Popen[bytes]:
        process = subprocess.Popen([sys.executable, "-m", *command])
        processes.append(process)
        return process

    # Being told to stop must also stop the two parts, as Ctrl+C does.
    signal.signal(signal.SIGTERM, _stop)
    try:
        say("Starting, this takes a few seconds...")
        api = start(
            "uvicorn", "autointel.api.app:create_app", "--factory",
            "--host", HOST, "--port", str(API_PORT), "--log-level", "warning",
        )  # fmt: skip
        _wait_until_ready(api)
        start(
            "streamlit", "run", str(Path(__file__).with_name("main.py")),
            "--server.address", UI_HOST, "--server.port", str(UI_PORT),
        )  # fmt: skip
        say(f"Open http://localhost:{UI_PORT} in your browser. Press Ctrl+C here to stop.")
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        raise LaunchError("A part of the app stopped, so the rest was stopped too.")
    except KeyboardInterrupt:
        say("Stopped.")
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
