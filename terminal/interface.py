"""The NEXUS chat loop, panels, and confirmation prompts."""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

from config import APP_NAME, VERSION, database_path, get_api_key, load_settings, log_exception, provider_spec, redact, save_settings
from core.ai_provider import ProviderError
from core.assistant import Assistant
from core.conversation import Conversation, SessionState
from core.memory import MemoryStore
from database.database import Database
from terminal.animations import play
from terminal.commands import AppContext, ask, handle, status_text

LEXERS = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
    ".html": "html",
    ".css": "css",
    ".json": "json",
    ".md": "markdown",
    ".xml": "xml",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".sql": "sql",
    ".sh": "bash",
    ".ps1": "powershell",
    ".bat": "batch",
    ".toml": "toml",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".c": "c",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
}


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass


class ResponseView:
    """Streams a reply into a panel, then leaves the finished answer on screen."""

    def __init__(self, console: Console) -> None:
        self.console = console
        self.live = None
        self.status = None
        self.text = ""
        self.last_draw = 0.0
        self.active = False

    def start(self) -> None:
        self.close()
        self.text = ""
        self.active = True
        self.status = self.console.status(
            "[bold #7FDBFF]NEXUS[/] [dim]is thinking…[/]",
            spinner="dots",
            spinner_style="cyan",
        )
        self.status.start()

    def update(self, text: str) -> None:
        self.text = text
        if not self.active:
            return
        now = time.perf_counter()
        if self.live is None:
            if not text.strip():
                return
            self._stop_status()
            self.live = self._start_live(text)
            self.last_draw = now
            return
        if now - self.last_draw >= 0.07:
            self.live.update(self._panel(text))
            self.last_draw = now

    def set_text(self, text: str) -> None:
        self.text = text

    def finish(self) -> None:
        if not self.active:
            return
        self._stop_status()
        if self.text.strip():
            panel = self._panel(self.text)
            if self.live is None:
                self.console.print(panel)
            else:
                self.live.update(panel)
                self.live.stop()
                self.live = None
            self.console.print()
        elif self.live is not None:
            self.live.stop()
            self.live = None
        self.active = False

    def close(self) -> None:
        self._stop_status()
        if self.live is not None:
            self.live.stop()
            self.live = None
        self.active = False

    def _start_live(self, text: str):
        from rich.live import Live

        live = Live(self._panel(text), console=self.console, refresh_per_second=12, transient=False)
        live.start()
        return live

    def _stop_status(self) -> None:
        if self.status is not None:
            self.status.stop()
            self.status = None

    def _panel(self, text: str) -> Panel:
        try:
            body = Markdown(text, code_theme="monokai")
        except Exception:
            body = Text(text)
        return Panel(
            body,
            title="[bold #7FDBFF]NEXUS[/]",
            border_style="#00B4D8",
            padding=(1, 2),
        )


class NexusApp:
    def __init__(self, animate: bool = True) -> None:
        configure_stdio()
        self.console = Console(highlight=False)
        self.animate = animate
        self.settings = load_settings()
        self.db = Database(database_path())
        self.memory = MemoryStore(self.db)
        conversation, resumed = self._restore_conversation()
        self.state = SessionState(
            conversation=conversation,
            settings=self.settings,
            workspace=Path.cwd(),
        )
        self.assistant = Assistant(self.state, self.memory)
        self.response = ResponseView(self.console)
        self.resumed = resumed

    def _restore_conversation(self) -> tuple[Conversation, bool]:
        last = self.settings.get("last_session_id")
        if isinstance(last, int):
            session = self.db.get_session(last)
            if session is not None:
                messages = self.db.get_messages(last)
                resumed = any(message["role"] == "user" for message in messages)
                return Conversation(self.db, last), resumed
        session_id = self.db.create_session()
        self.settings["last_session_id"] = session_id
        save_settings(self.settings)
        return Conversation(self.db, session_id), False

    def run(self) -> None:
        try:
            self._loop()
        finally:
            self.response.close()
            try:
                self.db.close()
            except Exception:
                pass

    def _loop(self) -> None:
        try:
            play(self.console, animate=self.animate and self.console.is_terminal)
        except KeyboardInterrupt:
            self.console.print("\n[dim]Skipped the intro.[/]\n")
        self.show_welcome()
        while True:
            try:
                text = self.read_input()
            except (EOFError, KeyboardInterrupt):
                self._goodbye()
                break
            if not text.strip():
                continue
            if text.startswith("/"):
                try:
                    if handle(self.context(), text):
                        self._goodbye()
                        break
                except (EOFError, KeyboardInterrupt):
                    self.console.print()
                except Exception as exc:
                    log_exception(exc)
                    self.show_error("That command ran into a problem. Details are in data/nexus.log.")
                continue
            self.show_user(text)
            try:
                self.assistant.respond(text, self)
            except ProviderError as exc:
                self.response.finish()
                self.show_error(str(exc), exc.hint)
            except KeyboardInterrupt:
                self.response.finish()
                self.console.print("[yellow]Stopped.[/]\n")
            except Exception as exc:
                self.response.finish()
                log_exception(exc)
                self.show_error("Something unexpected went wrong. Details are in data/nexus.log.")

    def show_welcome(self) -> None:
        now = datetime.now().strftime("%A, %d %B %Y  ·  %H:%M")
        session_note = "Resumed your last conversation." if self.resumed else "A new conversation is ready."
        blocks: list[object] = [
            Text(now, style="bold white"),
            Text(""),
            Text(session_note),
            Text(status_text(self.state), style="dim"),
            Text(""),
            Text.from_markup("Ask a question, paste code, or type [cyan]/help[/] to see every command."),
            Text("End a line with \\ to continue. Ctrl+C stops a reply.", style="dim"),
        ]
        spec = provider_spec(self.settings)
        if spec.id == "nexus":
            blocks.append(Text(""))
            blocks.append(Text("No API key is used.", style="dim"))
        elif spec.requires_key and not get_api_key(self.settings):
            blocks.append(Text(""))
            blocks.append(
                Text("Add an API key with /settings, or switch the provider to Nexus.", style="yellow")
            )
        self.console.print(
            Panel(
                Group(*blocks),
                title=f"[bold #7FDBFF]{APP_NAME}[/] [dim]{VERSION}[/]",
                border_style="#00B4D8",
                padding=(1, 2),
            )
        )
        self.console.print()

    def show_user(self, text: str) -> None:
        self.console.print(
            Panel(
                Text(text),
                title="[bold #FFD166]YOU[/]",
                border_style="#FFD166",
                padding=(1, 2),
            )
        )
        self.console.print()

    def read_input(self) -> str:
        lines: list[str] = []
        prompt = self._prompt()
        while True:
            line = self.console.input(prompt)
            if line.endswith("\\") and not line.endswith("\\\\"):
                lines.append(line[:-1])
                prompt = "[dim]… [/]"
                continue
            lines.append(line)
            break
        return "\n".join(lines).strip()

    def _prompt(self) -> str:
        model = str(self.state.settings.get("model") or "model")
        if len(model) > 28:
            model = model[:26] + "…"
        safe_model = model.replace("[", "\\[")
        return f"[bold #7FDBFF]nexus[/] [dim]{safe_model}[/] [bold #7FDBFF]❯[/] "

    def _goodbye(self) -> None:
        self.console.print("\n[cyan]NEXUS signing off. Your conversations stay on this machine.[/]\n")

    def context(self) -> AppContext:
        return AppContext(console=self.console, state=self.state, db=self.db, memory=self.memory)

    def begin_response(self) -> None:
        self.response.start()

    def update_response(self, text: str) -> None:
        self.response.update(text)

    def set_text(self, text: str) -> None:
        self.response.set_text(text)

    def finish(self) -> None:
        self.response.finish()

    def notify(self, message: str, kind: str = "info") -> None:
        styles = {
            "info": "cyan",
            "success": "green",
            "warning": "yellow",
            "tool": "magenta",
            "error": "red",
        }
        style = styles.get(kind, "cyan")
        self.console.print(f"[{style}]●[/] {redact(message)}")

    def show_error(self, message: str, hint: str = "") -> None:
        body = Text()
        body.append(redact(message))
        if hint:
            body.append("\n\n")
            body.append(redact(hint), style="dim")
        self.console.print(
            Panel(body, title="[bold red]Needs attention[/]", border_style="red", padding=(1, 2))
        )
        self.console.print()

    def show_output(self, title: str, text: str) -> None:
        self.console.print(
            Panel(
                Text(redact(text)[:8000]),
                title=f"[bold magenta]{title}[/]",
                border_style="magenta",
                padding=(1, 2),
            )
        )
        self.console.print()

    def approve_memory(self, key: str, value: str) -> bool:
        self.console.print(
            Panel(
                Text(f"{key}\n{value}"),
                title="[bold #7FDBFF]Save this to memory?[/]",
                border_style="#00B4D8",
                padding=(1, 2),
            )
        )
        answer = ask(self.console, "[cyan]Save[/] [dim](y/N)[/] ").lower()
        return answer in {"y", "yes"}

    def approve_change(self, title: str, path: Path, preview: str, allow_all: bool = False) -> str:
        self.console.print(
            Panel(
                Group(Text(str(path), style="bold"), Text(""), _preview(path, preview)),
                title=f"[bold yellow]{title}[/]",
                border_style="yellow",
                padding=(1, 2),
            )
        )
        if allow_all:
            answer = ask(
                self.console,
                "[yellow]Approve[/] [dim](y/N, a = approve new files for this reply)[/] ",
            ).lower()
            if answer in {"a", "all"}:
                return "all"
        else:
            answer = ask(self.console, "[yellow]Approve[/] [dim](y/N)[/] ").lower()
        return "yes" if answer in {"y", "yes"} else "no"

    def approve_delete(self, path: Path) -> bool:
        self.console.print(
            Panel(
                Text(str(path)),
                title="[bold red]Delete this path?[/]",
                border_style="red",
                padding=(1, 2),
            )
        )
        answer = ask(self.console, "[red]Delete[/] [dim](y/N)[/] ").lower()
        return answer in {"y", "yes"}

    def approve_command(self, command: str, cwd: Path) -> bool:
        body = Text()
        body.append(command, style="bold")
        body.append(f"\n\nWorking directory: {cwd}", style="dim")
        self.console.print(
            Panel(body, title="[bold yellow]Run this command?[/]", border_style="yellow", padding=(1, 2))
        )
        answer = ask(self.console, "[yellow]Run[/] [dim](y/N)[/] ").lower()
        return answer in {"y", "yes"}


def _preview(path: Path, preview: str):
    if preview.startswith("---") or preview.startswith("+++") or "\n@@" in preview[:300]:
        return Text(preview)
    lexer = LEXERS.get(path.suffix.lower(), "")
    if not lexer:
        return Text(preview)
    try:
        return Syntax(preview, lexer, theme="monokai", word_wrap=True)
    except Exception:
        return Text(preview)
