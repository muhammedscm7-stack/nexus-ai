"""Serve one project folder on localhost so a built site can be opened."""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools.file_manager import in_write_sandbox

_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_root: Path | None = None
_logs: list[str] = []


class _Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        _remember(f"{self.address_string()} {fmt % args}")


def _remember(line: str) -> None:
    _logs.append(line[:240])
    del _logs[:-80]


def _stop_locked() -> None:
    global _server, _thread, _root
    server = _server
    _server = None
    _root = None
    if server is not None:
        server.shutdown()
        server.server_close()
    _thread = None


def stop_preview() -> str:
    with _lock:
        running = _server is not None
        _stop_locked()
    if not running:
        return "No preview server is running."
    _remember("stopped")
    return "Preview server stopped."


def preview_status() -> str:
    with _lock:
        if _server is None or _root is None:
            return "No preview server is running."
        host, port = _server.server_address[:2]
        url = f"http://{host}:{port}/"
        recent = "\n".join(_logs[-8:])
    lines = [f"Preview: {url}", f"Folder: {_root}"]
    if recent:
        lines.append(recent)
    return "\n".join(lines)


def start_preview(directory: Path, workspace: Path, port: int = 0) -> str:
    """Bind 127.0.0.1 and serve one sandboxed folder. Replaces any previous preview."""
    if not directory.exists() or not directory.is_dir():
        return "The preview folder does not exist."
    if not in_write_sandbox(directory, workspace):
        return "Refused. The preview folder is outside the NEXUS workspace."
    global _server, _thread, _root
    with _lock:
        _stop_locked()
        handler = partial(_Handler, directory=str(directory))
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as exc:
            return f"The preview server could not start: {exc}"
        worker = threading.Thread(target=server.serve_forever, name="nexus-preview", daemon=True)
        worker.start()
        _server = server
        _thread = worker
        _root = directory.resolve()
        host, chosen = server.server_address[:2]
        url = f"http://{host}:{chosen}/"
        _remember(f"started {url}")
    return url
