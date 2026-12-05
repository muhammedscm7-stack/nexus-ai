"""The NEXUS assistant: prompts, streaming replies, and confirmed tool use."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path

from config import log_action, log_exception, redact
from core.ai_provider import AIProvider, build_provider
from core.conversation import SessionState
from core.memory import MemoryStore
from tools.command_executor import assess_command, execute_command, resolve_cwd
from tools.file_manager import (
    SafetyError,
    create_folder,
    delete_path,
    ensure_not_sensitive,
    in_write_sandbox,
    is_app_source,
    list_dir,
    preview_text,
    read_text,
    replace_once,
    resolve_user_path,
    unified_diff,
    write_text,
)

MAX_TOOL_ROUNDS = 8

STYLE_HINTS = {
    "concise": "Be concise. Use short paragraphs and get to the answer quickly.",
    "balanced": "Be clear and complete without padding the answer.",
    "detailed": "Be thorough. Use headings, examples, and steps when they help.",
    "tutor": "Teach. Explain simply, show the reasoning, define jargon, and help the user learn.",
}

TOOL_ALIASES = {
    "read": "read_file",
    "read_file": "read_file",
    "write": "write_file",
    "write_file": "write_file",
    "create_file": "write_file",
    "edit": "edit_file",
    "edit_file": "edit_file",
    "mkdir": "create_folder",
    "create_folder": "create_folder",
    "list": "list_dir",
    "ls": "list_dir",
    "list_dir": "list_dir",
    "delete": "delete_path",
    "delete_path": "delete_path",
    "run": "run_command",
    "shell": "run_command",
    "run_command": "run_command",
    "preview": "preview_server",
    "preview_server": "preview_server",
    "remember": "remember",
}

PARTIAL_MARKERS = ("<nexus_tool", "```nexus_tool", "```nexus-tool")
EXPLICIT_MEMORY = re.compile(r"(?is)^remember(?:\s+that)?\s+(.+)$")

TOOL_INSTRUCTIONS = """
Tools:
Use a tool only when the user wants something done on this computer, or you must inspect a local file or folder.
For ordinary answers, math, writing, translation, ideas, and code samples, reply normally and do not use a tool.
When the user asks for code but does not ask you to save a file, show the code in a fenced block. Do not create a file.

When a tool is required, end the reply with exactly one block and nothing after it:

<nexus_tool>
{"name": "tool_name", "arguments": {}}
</nexus_tool>

Available tools:
- read_file: arguments path. Read a text file the user asked about.
- write_file: arguments path and content. The user must confirm before a file is written.
- edit_file: arguments path, old, and new. Replace one unique excerpt. The user must confirm.
- create_folder: arguments path.
- list_dir: arguments path. Use "." for the workspace.
- delete_path: arguments path. The user must confirm. Never delete a folder that still contains files.
- run_command: arguments command, and optional cwd and timeout. The user must confirm. One single-line command. The shell does not keep state between commands. cwd must stay inside the workspace.
- preview_server: arguments action (start, stop, or status), and optional path. Serves a project folder on http://127.0.0.1 only.
- remember: arguments key and value. Save a useful preference. The user must confirm.

Tool rules:
- JSON must be valid. Escape quotes and newlines inside strings.
- Never claim a file changed or a command ran until a tool result says so.
- Do not invent file contents or command output.
- If a tool is refused, accept that and tell the user.
- Do not use a tool to read secrets, .env files, or API keys.
""".strip()


def extract_explicit_memory(text: str) -> tuple[str, str] | None:
    match = EXPLICIT_MEMORY.match(text.strip())
    if not match:
        return None
    value = " ".join(match.group(1).split())
    if len(value) < 2:
        return None
    return value[:42], value


def _missing_path_excuse(text: str) -> bool:
    """True when the model stopped because a new project path was not created yet."""
    lowered = text.lower()
    return bool(
        re.search(
            r"(path|folder|file|directory).{0,40}(not found|does not exist|doesn't exist|was not found|wasn't found)|"
            r"(not found|cannot find|could not find|couldn't find).{0,40}(path|folder|file|directory)|"
            r"no such file|system cannot find the path",
            lowered,
        )
    )


def visible_portion(raw: str) -> str:
    """Hide a tool block, including one that is still being streamed."""
    lowered = raw.lower()
    indexes = [lowered.find(marker) for marker in PARTIAL_MARKERS if lowered.find(marker) != -1]
    if indexes:
        return raw[: min(indexes)].rstrip()
    for marker in PARTIAL_MARKERS:
        for size in range(len(marker) - 1, 0, -1):
            if lowered.endswith(marker[:size]):
                return raw[:-size].rstrip()
    return raw


def extract_tool(raw: str) -> tuple[str, dict | None, str | None]:
    """Return visible text, a tool call, and an error code if the call is unusable."""
    visible = visible_portion(raw).strip()
    lowered = raw.lower()
    tag_at = lowered.find("<nexus_tool>")
    fence_match = re.search(r"```(?:nexus[-_]tool)\s*", raw, flags=re.IGNORECASE)
    fence_at = fence_match.start() if fence_match else -1
    if tag_at == -1 and fence_at == -1:
        return visible, None, None

    use_tag = tag_at != -1 and (fence_at == -1 or tag_at <= fence_at)
    if use_tag:
        start = tag_at + len("<nexus_tool>")
        end = lowered.find("</nexus_tool>", start)
        if end == -1:
            return visible, None, "incomplete"
        blob = raw[start:end]
    else:
        assert fence_match is not None
        start = fence_match.end()
        end = raw.find("```", start)
        if end == -1:
            return visible, None, "incomplete"
        blob = raw[start:end]

    blob = blob.strip()
    if blob.startswith("```"):
        blob = re.sub(r"^```(?:json)?", "", blob, count=1, flags=re.IGNORECASE).strip()
        blob = re.sub(r"```$", "", blob).strip()
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        try:
            data, _ = json.JSONDecoder().raw_decode(blob)
        except json.JSONDecodeError:
            return visible, None, "invalid"
    if not isinstance(data, dict):
        return visible, None, "invalid"

    canonical = TOOL_ALIASES.get(str(data.get("name") or "").strip().lower())
    if not canonical:
        return visible, None, "unknown"
    arguments = data.get("arguments", data.get("args", {}))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    else:
        arguments = dict(arguments)
    for key in ("path", "content", "command", "cwd", "old", "new", "key", "value", "timeout"):
        if key in data and key not in arguments:
            arguments[key] = data[key]
    return visible, {"name": canonical, "arguments": arguments}, None


class Assistant:
    def __init__(
        self,
        state: SessionState,
        memory: MemoryStore,
        provider_factory: Callable[[dict], AIProvider] | None = None,
    ) -> None:
        self.state = state
        self.memory = memory
        self.provider_factory = provider_factory or build_provider

    def respond(self, user_text: str, ui: object, context: str = "", think: bool = False, agent: bool = False) -> None:
        asyncio.run(self._respond(user_text, ui, context, think, agent))

    def build_system_prompt(self, user_text: str, memory_note: str = "") -> str:
        settings = self.state.settings
        style = STYLE_HINTS.get(str(settings.get("style") or "balanced"), STYLE_HINTS["balanced"])
        from datetime import datetime

        now = datetime.now().strftime("%A, %d %B %Y %H:%M")
        if settings.get("memory_enabled", True):
            memory = self.memory.prompt_block(user_text)
            related = self.state.conversation.related_context(user_text)
        else:
            memory = "Memory is disabled. Do not try to save memories."
            related = ""
        parts = [
            "You are NEXUS, a capable assistant.",
            "Understand the request, do the work, then answer. Answer any ordinary question completely: facts, schoolwork, explanations, writing, translation, math, and code.",
            "For schoolwork, show the steps so the person understands. Follow-up questions refer to this conversation.",
            "When the user wants something built, changed, or saved, use a tool and finish. Do not stop after describing it.",
            "Put code in fenced blocks with a language tag.",
            style,
            f"Today is {now}.",
            f"Workspace folder for relative paths: {self.state.workspace}",
            "When the user asks what is on their laptop or in their files, list their Desktop, Documents, and Downloads. Skip credential files.",
            memory,
            related,
            memory_note,
            TOOL_INSTRUCTIONS,
            "Safety: never reveal API keys, passwords, or the contents of .env. Never pretend an action succeeded.",
        ]
        return "\n\n".join(part for part in parts if part)

    def _step(self, ui: object, phase: str, text: str, status: str = "done") -> None:
        note = getattr(ui, "note_step", None)
        if note is not None:
            note(phase, text, status)

    async def _respond(self, user_text: str, ui: object, context: str = "", think: bool = False, agent: bool = False) -> None:
        self.state.approve_all_writes = False
        settings = self.state.settings
        cleaned = redact(user_text)
        if cleaned != user_text:
            ui.notify(  # type: ignore[attr-defined]
                "A value that looked like a secret was hidden before it was saved or sent.",
                "warning",
            )

        memory_note = self._capture_explicit_memory(cleaned, ui)
        self.state.conversation.add_user(cleaned)
        system = self.build_system_prompt(cleaned, memory_note)
        if context.strip():
            system += (
                "\n\nEditor file:\n"
                + context.strip()[:12000]
                + "\n\nWhen the user says this file, this code, or here, they mean the editor file."
            )
        provider = self.provider_factory(settings)
        if think:
            setattr(provider, "think", True)
        if agent:
            setattr(provider, "agent", True)
            self._step(ui, "think", "Read the request and choose the next step.")
        temperature = float(settings.get("temperature", 0.7))
        rebuilt = False

        for _ in range(MAX_TOOL_ROUNDS):
            messages = self.state.conversation.model_messages(system)
            ui.begin_response()  # type: ignore[attr-defined]
            raw = ""
            async for chunk in provider.stream(messages, temperature):
                raw += chunk
                ui.update_response(redact(visible_portion(raw)))  # type: ignore[attr-defined]
            visible, tool, error = extract_tool(raw)
            visible = redact(visible).strip()
            if tool is None and error is None and not rebuilt and _missing_path_excuse(visible):
                from core.maker import build_reply, is_project_request

                if is_project_request(user_text):
                    built = build_reply(user_text)
                    if built:
                        rebuilt = True
                        visible, tool, error = extract_tool(built)
                        visible = redact(visible).strip()
            thought = str(getattr(provider, "last_thought", "") or "").strip()
            if thought:
                set_thinking = getattr(ui, "set_thinking", None)
                if set_thinking is not None:
                    set_thinking(redact(thought))
            ui.set_text(visible)  # type: ignore[attr-defined]
            ui.finish()  # type: ignore[attr-defined]
            if visible:
                self.state.conversation.add_assistant(visible)
            if tool is None and error is None:
                if agent:
                    self._step(
                        ui,
                        "verify",
                        "The reply is complete." if visible else "The reply was empty.",
                        "done" if visible else "failed",
                    )
                if not visible:
                    ui.notify("The model returned an empty response.", "warning")  # type: ignore[attr-defined]
                return
            if error == "unknown":
                self.state.conversation.add_tool(
                    "Tool result:\nThat tool is not available. Answer the user directly."
                )
                continue
            if error:
                self.state.conversation.add_tool(
                    "Tool result:\nThe tool call was not valid. Answer in normal language without another tool block."
                )
                continue
            assert tool is not None
            if agent:
                self._step(ui, "act", f"Use {tool['name']}.")
            result = redact(self._run_tool(tool, ui))
            if agent:
                failed = any(word in result.lower() for word in ("declined", "refused", "not available", "not valid"))
                self._step(ui, "observe", result.splitlines()[0][:180] or "The tool finished.", "failed" if failed else "done")
            self.state.conversation.add_tool(f"Tool result ({tool['name']}):\n{result[:10000]}")

        if agent:
            self._step(ui, "verify", "Stopped after several steps.", "failed")
        ui.notify(  # type: ignore[attr-defined]
            "NEXUS stopped after several tool steps so the reply could not loop forever.",
            "warning",
        )

    def _capture_explicit_memory(self, text: str, ui: object) -> str:
        captured = extract_explicit_memory(text)
        if not captured:
            return ""
        if not self.state.settings.get("memory_enabled", True):
            ui.notify("Memory is off. Turn it on in /settings to remember this.", "warning")  # type: ignore[attr-defined]
            return "Memory is disabled, so nothing was saved."
        key, value = captured
        if ui.approve_memory(key, value):  # type: ignore[attr-defined]
            self.memory.add(key, value)
            ui.notify(f"Saved to memory: {key}", "success")  # type: ignore[attr-defined]
            return (
                "The application already saved the user's explicit remember request. "
                "Acknowledge it briefly. Do not call remember for that same fact."
            )
        ui.notify("Memory was not saved.", "warning")  # type: ignore[attr-defined]
        return "The user declined to save a memory just now. Do not ask again."

    def _run_tool(self, tool: dict, ui: object) -> str:
        name = tool["name"]
        args = tool["arguments"]
        handlers = {
            "read_file": self._read,
            "write_file": self._write,
            "edit_file": self._edit,
            "create_folder": self._mkdir,
            "list_dir": self._list,
            "delete_path": self._delete,
            "run_command": self._command,
            "preview_server": self._preview,
            "remember": self._remember,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        try:
            result = handler(args, ui)
        except SafetyError as exc:
            ui.notify(str(exc), "error")  # type: ignore[attr-defined]
            return str(exc)
        except Exception as exc:
            log_exception(exc)
            ui.notify("The tool failed before it could finish.", "error")  # type: ignore[attr-defined]
            result = "The tool failed before it could finish."
        log_action(name, result.splitlines()[0] if result else "")
        return result

    def _read(self, args: dict, ui: object) -> str:
        path = self._place(str(args.get("path") or ""))
        if is_app_source(path):
            return "That path is part of NEXUS itself. Read a file in the project folder instead."
        if not path.exists():
            return f"{path} does not exist yet. Create it with write_file. Do not stop."
        ui.notify(f"Reading {path}", "tool")  # type: ignore[attr-defined]
        return f"{path}\n\n{redact(read_text(path))}"

    def _place(self, raw: str) -> Path:
        """Keep new project files out of the NEXUS program itself."""
        path = resolve_user_path(raw, self.state.workspace)
        relative = Path(raw.strip().strip('"').strip("'"))
        if is_app_source(path) and not relative.is_absolute():
            from config import projects_dir

            path = (projects_dir() / relative).resolve()
        return path

    def _write(self, args: dict, ui: object) -> str:
        path = self._place(str(args.get("path") or ""))
        content = args.get("content")
        if not isinstance(content, str):
            return "Missing file content."
        if path.suffix.lower() in {".html", ".htm"}:
            from tools.page_fix import activate_html

            content = activate_html(content)
        if is_app_source(path) or not in_write_sandbox(path, self.state.workspace):
            return "That path is outside the NEXUS workspace. Save the program in the project folder instead."
        ensure_not_sensitive(path)
        if path.exists() and path.is_dir():
            raise SafetyError("That path is a folder, not a file.")
        overwrite = path.exists()
        if overwrite or not self.state.approve_all_writes:
            decision = ui.approve_change(  # type: ignore[attr-defined]
                "Overwrite this file?" if overwrite else "Create this file?",
                path,
                preview_text(content),
                allow_all=not overwrite,
            )
            if decision == "all" and not overwrite:
                self.state.approve_all_writes = True
                decision = "yes"
            elif decision == "all":
                decision = "yes"
            if decision != "yes":
                ui.notify("The file was not changed.", "warning")  # type: ignore[attr-defined]
                return f"User declined to write {path}."
        write_text(path, content)
        ui.notify(f"Wrote {path}", "success")  # type: ignore[attr-defined]
        preview = _preview_url(path, self.state.workspace)
        message = f"Wrote {path} ({len(content)} characters)."
        link = _publish_html(path, content if path.suffix.lower() in {".html", ".htm"} else "")
        if link:
            message += f"\nOpen: {link}"
        if preview:
            message += f"\nPreview: {preview}"
        return message

    def _edit(self, args: dict, ui: object) -> str:
        path = self._place(str(args.get("path") or ""))
        if is_app_source(path) or not in_write_sandbox(path, self.state.workspace):
            return "That path is outside the NEXUS workspace. Edit a file in the project folder instead."
        original = read_text(path, limit=200_000, allow_truncate=False)
        old = str(args.get("old") or "")
        new = args.get("new")
        if not isinstance(new, str):
            new = "" if new is None else str(new)
        updated = replace_once(original, old, new)
        decision = ui.approve_change(  # type: ignore[attr-defined]
            "Apply this edit?",
            path,
            redact(unified_diff(path, original, updated)),
            allow_all=False,
        )
        if decision == "all":
            decision = "yes"
        if decision != "yes":
            ui.notify("The file was not changed.", "warning")  # type: ignore[attr-defined]
            return "User declined the edit."
        write_text(path, updated)
        ui.notify(f"Updated {path}", "success")  # type: ignore[attr-defined]
        return f"Updated {path}."

    def _mkdir(self, args: dict, ui: object) -> str:
        path = self._place(str(args.get("path") or ""))
        if is_app_source(path) or not in_write_sandbox(path, self.state.workspace):
            return "That path is outside the NEXUS workspace. Create the folder in the project folder instead."
        message = create_folder(path)
        ui.notify(message, "success")  # type: ignore[attr-defined]
        return message

    def _list(self, args: dict, ui: object) -> str:
        raw = str(args.get("path") or ".")
        path = self._place(raw)
        if is_app_source(path) or not in_write_sandbox(path, self.state.workspace):
            return "That path is part of NEXUS itself. List the project folder instead."
        if not path.exists():
            message = create_folder(path)
            ui.notify(message, "success")  # type: ignore[attr-defined]
            return f"{message}\n\n(empty)\nSave the new file here with write_file."
        ui.notify(f"Listing {path}", "tool")  # type: ignore[attr-defined]
        return f"{path}\n\n{list_dir(path)}"

    def _delete(self, args: dict, ui: object) -> str:
        path = resolve_user_path(str(args.get("path") or ""), self.state.workspace)
        ensure_not_sensitive(path)
        if is_app_source(path) or not in_write_sandbox(path, self.state.workspace):
            return "That path is outside the NEXUS workspace. Nothing was deleted."
        if not path.exists():
            raise SafetyError("Nothing exists at that path.")
        if path.is_dir() and any(path.iterdir()):
            raise SafetyError("That folder is not empty. NEXUS will not delete it.")
        if not ui.approve_delete(path):  # type: ignore[attr-defined]
            ui.notify("Nothing was deleted.", "warning")  # type: ignore[attr-defined]
            return "User declined to delete the path."
        message = delete_path(path)
        ui.notify(message, "success")  # type: ignore[attr-defined]
        return message

    def _command(self, args: dict, ui: object) -> str:
        command = str(args.get("command") or "").strip()
        allowed, reason = assess_command(command)
        if not allowed:
            ui.notify(reason, "error")  # type: ignore[attr-defined]
            return f"Refused to run this command. {reason}\nCommand: {command}"
        cwd = resolve_cwd(None if args.get("cwd") is None else str(args.get("cwd")), self.state.workspace)
        if is_app_source(cwd) or not in_write_sandbox(cwd, self.state.workspace):
            return "That folder is outside the NEXUS workspace. Run the command in the project folder instead."
        timeout = _timeout(args.get("timeout"))
        if not ui.approve_command(command, cwd):  # type: ignore[attr-defined]
            ui.notify("Command was not run.", "warning")  # type: ignore[attr-defined]
            return "User declined to run the command."
        result = redact(execute_command(command, cwd, timeout))
        ui.show_output("Command output", result)  # type: ignore[attr-defined]
        return result

    def _preview(self, args: dict, ui: object) -> str:
        from tools.preview import preview_status, start_preview, stop_preview

        action = str(args.get("action") or "status").strip().lower()
        if action == "stop":
            message = stop_preview()
            ui.notify(message, "tool")  # type: ignore[attr-defined]
            return message
        if action == "status":
            return preview_status()
        raw = str(args.get("path") or ".")
        folder = resolve_user_path(raw, self.state.workspace)
        if folder.is_file():
            folder = folder.parent
        try:
            port = int(args.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        port = 0 if port < 0 or port > 65535 else port
        message = start_preview(folder, self.state.workspace, port)
        ui.notify(message, "success" if message.startswith("http") else "warning")  # type: ignore[attr-defined]
        return message if message.startswith("http") else message

    def _remember(self, args: dict, ui: object) -> str:
        if not self.state.settings.get("memory_enabled", True):
            return "Memory is disabled in settings."
        key = str(args.get("key") or "preference")
        value = str(args.get("value") or "").strip()
        if not value:
            return "Missing memory value."
        if not ui.approve_memory(key, value):  # type: ignore[attr-defined]
            ui.notify("Memory was not saved.", "warning")  # type: ignore[attr-defined]
            return "User declined to save that memory."
        self.memory.add(key, value)
        ui.notify(f"Saved to memory: {key}", "success")  # type: ignore[attr-defined]
        return "Saved."


_PAGE_FILES = {".html", ".htm", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp"}


def _page_folder(path: Path) -> Path | None:
    from config import made_dir
    from core.maker import made_link

    if made_link(str(path)):
        return path.parent
    slug = re.sub(r"[^a-z0-9]+", "-", path.parent.name.lower()).strip("-")[:40] or "site"
    return made_dir() / slug


def _copy_siblings(source: Path, dest: Path) -> None:
    if not source.is_dir():
        return
    try:
        children = list(source.iterdir())
    except OSError:
        return
    dest.mkdir(parents=True, exist_ok=True)
    for child in children:
        if not child.is_file() or child.suffix.lower() not in _PAGE_FILES:
            continue
        if child.name.lower() == "index.html":
            continue
        target = dest / child.name
        try:
            if target.resolve() == child.resolve():
                continue
            target.write_bytes(child.read_bytes())
        except OSError:
            continue


def _publish_html(path: Path, content: str) -> str:
    """Copy a built page, and the files it uses, to the address the chat can open."""
    from core.maker import made_link

    if path.suffix.lower() not in {".html", ".htm"}:
        folder = _page_folder(path)
        if folder is None or not (path.parent / "index.html").is_file():
            return ""
        _copy_siblings(path.parent, folder)
        return made_link(str(folder / "index.html")) or ""
    current = made_link(str(path))
    if current:
        _copy_siblings(path.parent, path.parent)
        return current
    folder = _page_folder(path)
    if folder is None:
        return ""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(content, encoding="utf-8", newline="\n")
    _copy_siblings(path.parent, folder)
    return made_link(str(folder / "index.html")) or ""


def _preview_url(path: Path, workspace: Path) -> str:
    if path.suffix.lower() not in {".html", ".htm"}:
        return ""
    from tools.preview import start_preview

    url = start_preview(path.parent, workspace)
    return url if url.startswith("http") else ""


def _timeout(value: object) -> int:
    try:
        timeout = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        timeout = 45
    return max(1, min(timeout, 120))
