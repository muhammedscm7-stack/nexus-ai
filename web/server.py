"""A local web page for the NEXUS assistant. It listens only on this computer."""

from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import (
    CLOUD_MODELS,
    cloud_model_name,
    database_path,
    load_settings,
    log_exception,
    made_dir,
    provider_spec,
    redact,
    save_settings,
)
from core.ai_provider import ProviderError
from core.assistant import Assistant
from core.conversation import Conversation, SessionState
from core.memory import MemoryStore
from database.database import Database
from tools.file_manager import SafetyError
from web.auth import ensure_owner, issue_token, read_token, verify_password
from web.workspace import editor_roots, list_folder, read_editor_file, save_editor_file

def _session_id(payload: dict) -> int:
    try:
        return int(payload.get("id") or 0)
    except (TypeError, ValueError):
        return 0


STATIC_DIR = Path(__file__).resolve().parent / "static"
CLIENT_DIST = Path(__file__).resolve().parents[1] / "client" / "dist"
HOST = "127.0.0.1"
DEFAULT_PORT = 4000
MAX_BODY = 800_000
_PUBLIC_API = {"/api/health", "/api/auth/login"}
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class WebTurn:
    """One chat turn, including a confirmation the page can approve."""

    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.status = "idle"
        self.reply = ""
        self.thinking = ""
        self.notices: list[dict[str, str]] = []
        self.outputs: list[dict[str, str]] = []
        self.pending: dict | None = None
        self.error = ""
        self.hint = ""
        self.steps: list[dict[str, str]] = []
        self.decision: str | None = None

    def reset(self) -> None:
        self.status = "running"
        self.reply = ""
        self.thinking = ""
        self.notices = []
        self.outputs = []
        self.steps = []
        self.pending = None
        self.error = ""
        self.hint = ""
        self.decision = None

    def snapshot(self) -> dict:
        with self.cv:
            return {
                "status": self.status,
                "reply": self.reply,
                "thinking": self.thinking,
                "notices": list(self.notices),
                "outputs": list(self.outputs),
                "steps": list(self.steps),
                "pending": dict(self.pending) if self.pending else None,
                "error": self.error,
                "hint": self.hint,
            }

    def ask(self, pending: dict) -> str:
        with self.cv:
            self.pending = pending
            self.status = "confirm"
            self.decision = None
            self.cv.notify_all()
            deadline = time.time() + 180
            while self.decision is None and time.time() < deadline:
                self.cv.wait(timeout=0.5)
            choice = self.decision or "no"
            self.pending = None
            self.decision = None
            self.status = "running"
            self.cv.notify_all()
            return choice

    def answer(self, choice: str) -> None:
        with self.cv:
            if self.status != "confirm":
                return
            self.decision = choice if choice in {"yes", "no", "all"} else "no"
            self.cv.notify_all()

    def wait_until_paused(self, timeout: float) -> dict:
        deadline = time.time() + timeout
        with self.cv:
            while self.status == "running" and time.time() < deadline:
                self.cv.wait(timeout=0.25)
            return self.snapshot()


class WebUI:
    """The assistant calls these methods instead of printing to the terminal."""

    def __init__(self, turn: WebTurn) -> None:
        self.turn = turn

    def begin_response(self) -> None:
        with self.turn.cv:
            self.turn.reply = ""
            self.turn.cv.notify_all()

    def update_response(self, text: str) -> None:
        with self.turn.cv:
            self.turn.reply = text
            self.turn.cv.notify_all()

    def set_text(self, text: str) -> None:
        with self.turn.cv:
            self.turn.reply = text
            self.turn.cv.notify_all()

    def set_thinking(self, text: str) -> None:
        with self.turn.cv:
            self.turn.thinking = text
            self.turn.cv.notify_all()

    def finish(self) -> None:
        with self.turn.cv:
            self.turn.cv.notify_all()

    def note_step(self, phase: str, text: str, status: str = "done") -> None:
        with self.turn.cv:
            self.turn.steps.append(
                {"phase": phase, "text": redact(text)[:240], "status": status if status in {"done", "failed"} else "done"}
            )
            self.turn.cv.notify_all()

    def notify(self, message: str, kind: str = "info") -> None:
        with self.turn.cv:
            self.turn.notices.append({"kind": kind, "text": redact(message)})
            self.turn.cv.notify_all()

    def show_output(self, title: str, text: str) -> None:
        with self.turn.cv:
            self.turn.outputs.append({"title": title, "text": redact(text)[:8000]})
            self.turn.cv.notify_all()

    def approve_memory(self, key: str, value: str) -> bool:
        choice = self.turn.ask(
            {
                "kind": "memory",
                "title": "Save this to memory?",
                "detail": f"{key}\n{value}",
                "allow_all": False,
            }
        )
        return choice == "yes"

    def approve_change(self, title: str, path: Path, preview: str, allow_all: bool = False) -> str:
        choice = self.turn.ask(
            {
                "kind": "change",
                "title": title,
                "detail": f"{path}\n\n{preview[:4000]}",
                "allow_all": allow_all,
            }
        )
        if choice == "all" and allow_all:
            return "all"
        return "yes" if choice == "yes" else "no"

    def approve_delete(self, path: Path) -> bool:
        choice = self.turn.ask(
            {
                "kind": "delete",
                "title": "Delete this path?",
                "detail": str(path),
                "allow_all": False,
            }
        )
        return choice == "yes"

    def approve_command(self, command: str, cwd: Path) -> bool:
        choice = self.turn.ask(
            {
                "kind": "command",
                "title": "Run this command?",
                "detail": f"{command}\n\nWorking directory: {cwd}",
                "allow_all": False,
            }
        )
        return choice == "yes"


class WebApp:
    def __init__(self) -> None:
        self.settings = load_settings()
        self.db = Database(database_path())
        self.memory = MemoryStore(self.db)
        self.state = SessionState(
            conversation=self._open_conversation(),
            settings=self.settings,
            workspace=Path.cwd(),
        )
        self.assistant = Assistant(self.state, self.memory)
        self.turn = WebTurn()
        self.ui = WebUI(self.turn)
        self._worker: threading.Thread | None = None
        ensure_owner(self.db)

    def _open_conversation(self) -> Conversation:
        last = self.settings.get("last_session_id")
        if isinstance(last, int) and self.db.get_session(last) is not None:
            return Conversation(self.db, last)
        session_id = self.db.create_session()
        self.settings["last_session_id"] = session_id
        save_settings(self.settings)
        return Conversation(self.db, session_id)

    def public_messages(self) -> list[dict[str, str]]:
        rows = []
        for row in self.state.conversation.messages():
            if row["role"] not in {"user", "assistant"}:
                continue
            rows.append({"role": row["role"], "content": row["content"]})
        return rows

    def state_payload(self) -> dict:
        spec = provider_spec(self.settings)
        return {
            "model": cloud_model_name(self.settings),
            "models": list(CLOUD_MODELS),
            "provider": spec.label,
            "session_id": self.state.conversation.session_id,
            "sessions": [
                {"id": row["id"], "title": row["title"], "messages": row["message_count"]}
                for row in self.db.list_sessions()[:30]
            ],
            "messages": self.public_messages(),
            "turn": self.turn.snapshot(),
        }

    def start_chat(self, message: str, context: str = "", think: bool = False, image: str = "", agent: bool = False) -> dict:
        from core.local_model import attach_photo

        text = message.strip()
        if image.strip():
            try:
                text = attach_photo(text, image)
            except ValueError:
                return {"error": "That picture could not be used. Try a smaller photo."}
        elif not text:
            return {"error": "Type a message first."}
        elif len(text) > 20_000:
            return {"error": "That message is too long."}
        with self.turn.cv:
            if self.turn.status in {"running", "confirm"}:
                return self.state_payload() | {"error": "NEXUS is still answering."}
            self.turn.reset()
            self._worker = threading.Thread(target=self._run_chat, args=(text, context, think, agent), daemon=True)
            self._worker.start()
        self.turn.wait_until_paused(45)
        return self.state_payload()

    def _run_chat(self, text: str, context: str = "", think: bool = False, agent: bool = False) -> None:
        try:
            self.assistant.respond(text, self.ui, context, think, agent)
        except ProviderError as exc:
            self._fail(str(exc), exc.hint)
            return
        except Exception as exc:
            log_exception(exc)
            self._fail("Something unexpected went wrong. Details are in data/nexus.log.", "")
            return
        with self.turn.cv:
            self.turn.status = "done"
            self.turn.cv.notify_all()

    def _fail(self, message: str, hint: str) -> None:
        with self.turn.cv:
            self.turn.status = "error"
            self.turn.error = redact(message)
            self.turn.hint = redact(hint)
            self.turn.cv.notify_all()

    def confirm(self, choice: str) -> dict:
        self.turn.answer(choice)
        self.turn.wait_until_paused(45)
        return self.state_payload()

    def new_chat(self) -> dict:
        with self.turn.cv:
            if self.turn.status in {"running", "confirm"}:
                return {"error": "Wait for the current reply to finish."}
            session_id = self.db.create_session()
            self.settings["last_session_id"] = session_id
            save_settings(self.settings)
            self.state.conversation = Conversation(self.db, session_id)
            self.turn.status = "idle"
            self.turn.reply = ""
            self.turn.thinking = ""
            self.turn.notices = []
            self.turn.outputs = []
            self.turn.pending = None
            self.turn.error = ""
            self.turn.hint = ""
            self.turn.steps = []
        return self.state_payload()

    def open_session(self, session_id: int) -> dict:
        with self.turn.cv:
            if self.turn.status in {"running", "confirm"}:
                return {"error": "Wait for the current reply to finish."}
            if self.db.get_session(session_id) is None:
                return {"error": "That conversation was not found."}
            self.settings["last_session_id"] = session_id
            save_settings(self.settings)
            self.state.conversation = Conversation(self.db, session_id)
            self.turn.status = "idle"
            self.turn.reply = ""
            self.turn.thinking = ""
            self.turn.notices = []
            self.turn.outputs = []
            self.turn.steps = []
            self.turn.pending = None
            self.turn.error = ""
            self.turn.hint = ""
        return self.state_payload()

    def rename_session(self, session_id: int, title: str) -> dict:
        if self.db.get_session(session_id) is None:
            return {"error": "That conversation was not found."}
        self.db.rename_session(session_id, title)
        return self.state_payload()

    def set_cloud_model(self, model: str) -> dict:
        chosen = model.strip()
        if chosen not in CLOUD_MODELS:
            return self.state_payload() | {"error": "That model is not available."}
        self.settings["cloud_model"] = chosen
        save_settings(self.settings)
        return self.state_payload()

    def close(self) -> None:
        try:
            self.db.close()
        except Exception:
            pass


def make_handler(app: WebApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/health":
                self._send_json({"ok": True, "name": "NEXUS AI"})
                return
            if path == "/api/auth/me":
                account = self._account()
                if account is None:
                    return
                self._send_json({"email": account["email"], "name": account["name"]})
                return
            if path in {"/api/state", "/api/turn"}:
                if self._account() is None:
                    return
                self._send_json(app.state_payload())
                return
            if path in {"/api/files", "/api/file"}:
                if self._account() is None:
                    return
                self._files(path)
                return
            if path.startswith("/api/"):
                self._send_json({"error": "That resource was not found."}, status=404)
                return
            if path == "/made" or path.startswith("/made/"):
                self._send_made(path)
                return
            self._send_site(path)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            payload = self._read_json()
            if payload is None:
                return
            if path == "/api/auth/login":
                self._login(payload)
                return
            if self._account() is None:
                return
            if path == "/api/chat":
                file_info = payload.get("file") if isinstance(payload.get("file"), dict) else {}
                context = ""
                if file_info:
                    context = str(file_info.get("path") or "") + "\n\n" + str(file_info.get("content") or "")
                self._send_json(
                    app.start_chat(
                        str(payload.get("message") or ""),
                        context,
                        bool(payload.get("think")),
                        str(payload.get("image") or ""),
                        bool(payload.get("agent")),
                    )
                )
                return
            if path == "/api/file":
                self._save_file(payload)
                return
            if path == "/api/confirm":
                self._send_json(app.confirm(str(payload.get("choice") or "no")))
                return
            if path == "/api/new":
                self._send_json(app.new_chat())
                return
            if path == "/api/session/open":
                self._send_json(app.open_session(_session_id(payload)))
                return
            if path == "/api/session":
                self._send_json(app.rename_session(_session_id(payload), str(payload.get("title") or "")))
                return
            if path == "/api/model":
                self._send_json(app.set_cloud_model(str(payload.get("model") or "")))
                return
            self._send_json({"error": "That resource was not found."}, status=404)

        def _files(self, path: str) -> None:
            query = parse_qs(urlparse(self.path).query)
            target = (query.get("path") or [""])[0]
            try:
                if path == "/api/files" and not target:
                    self._send_json({"roots": editor_roots()})
                    return
                if path == "/api/files":
                    self._send_json(list_folder(target, Path.cwd()))
                    return
                self._send_json(read_editor_file(target, Path.cwd()))
            except (SafetyError, OSError) as exc:
                self._send_json({"error": str(exc)}, status=400)

        def _save_file(self, payload: dict) -> None:
            try:
                saved = save_editor_file(
                    str(payload.get("path") or ""),
                    str(payload.get("content") if payload.get("content") is not None else ""),
                    Path.cwd(),
                )
            except (SafetyError, OSError) as exc:
                self._send_json({"error": str(exc)}, status=400)
                return
            self._send_json(saved)

        def _account(self) -> dict | None:
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                self._send_json({"error": "Please sign in to continue."}, status=401)
                return None
            account_id = read_token(header[7:].strip())
            account = app.db.find_account(account_id) if account_id is not None else None
            if account is None:
                self._send_json({"error": "Please sign in to continue."}, status=401)
                return None
            return account

        def _login(self, payload: dict) -> None:
            email = str(payload.get("email") or "")
            password = str(payload.get("password") or "")
            record = app.db.find_account_by_email(email)
            if record is None or not verify_password(password, str(record["password_hash"])):
                self._send_json({"error": "That email or password is wrong."}, status=401)
                return
            self._send_json(
                {
                    "token": issue_token(int(record["id"])),
                    "email": record["email"],
                    "name": record["name"],
                }
            )

        def _send_made(self, path: str) -> None:
            root = made_dir().resolve()
            relative = path[len("/made") :].lstrip("/")
            if not relative or relative.endswith("/"):
                relative = f"{relative.rstrip('/')}/index.html" if relative else "index.html"
            target = (root / relative).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                self.send_error(404)
                return
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file() or target.suffix.lower() not in {".html", ".css", ".js", ".svg", ".png"}:
                self.send_error(404)
                return
            content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
            self._send_file(target, content_type)

        def _send_site(self, path: str) -> None:
            root = CLIENT_DIST if (CLIENT_DIST / "index.html").is_file() else STATIC_DIR
            relative = "index.html" if path in {"", "/"} else path.lstrip("/")
            target = (root / relative).resolve()
            try:
                target.relative_to(root.resolve())
            except ValueError:
                self.send_error(404)
                return
            if not target.is_file():
                fallback = root / "index.html"
                if fallback.is_file() and "." not in Path(relative).name:
                    target = fallback
                else:
                    self.send_error(404)
                    return
            content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
            self._send_file(target, content_type)

        def _read_json(self) -> dict | None:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > MAX_BODY:
                self._send_json({"error": "That request is too large."}, status=400)
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json({"error": "The request was not valid."}, status=400)
                return None
            if not isinstance(data, dict):
                self._send_json({"error": "The request was not valid."}, status=400)
                return None
            return data

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path, content_type: str) -> None:
            if not path.is_file():
                self.send_error(404)
                return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(host: str | None = None, port: int | None = None, open_browser: bool = False) -> ThreadingHTTPServer:
    chosen_host = host or os.environ.get("NEXUS_HOST", HOST).strip() or HOST
    env_port = ""
    if port is None:
        env_port = os.environ.get("NEXUS_PORT", "").strip() or os.environ.get("PORT", "").strip()
        chosen_port = int(env_port) if env_port.isdigit() else DEFAULT_PORT
    else:
        chosen_port = port
    exact_port = port is not None or env_port.isdigit()
    app = WebApp()
    handler = make_handler(app)
    last_error: OSError | None = None
    httpd: ThreadingHTTPServer | None = None
    bound = chosen_port
    candidates = [chosen_port] if exact_port else range(chosen_port, chosen_port + 10)
    for candidate in candidates:
        try:
            httpd = ThreadingHTTPServer((chosen_host, candidate), handler)
            bound = httpd.server_address[1]
            break
        except OSError as exc:
            last_error = exc
    if httpd is None:
        raise SystemExit(f"NEXUS could not open a local page ({last_error}).")
    httpd.daemon_threads = True
    httpd.app = app  # type: ignore[attr-defined]
    shown_host = "127.0.0.1" if chosen_host in {"0.0.0.0", "::"} else chosen_host
    print(f"NEXUS AI is open at http://{shown_host}:{bound}", flush=True)
    print("Sign in with the owner account. The password is in data/sign-in.txt", flush=True)
    print("Close this window to stop the server.", flush=True)
    if open_browser and os.environ.get("NEXUS_NO_BROWSER") != "1":
        webbrowser.open(f"http://{shown_host}:{bound}")
    return httpd


def main() -> int:
    httpd = serve(open_browser=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nNEXUS signing off.")
    finally:
        app = getattr(httpd, "app", None)
        httpd.server_close()
        if app is not None:
            app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
