"""Tests for NEXUS AI that do not call a live model provider."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from config import (  # noqa: E402
    get_api_key,
    load_settings,
    log_exception,
    mask_status,
    redact,
    save_settings,
    settings_path,
    update_env_key,
)
from core.ai_provider import (  # noqa: E402
    AIProvider,
    OpenAICompatibleProvider,
    ProviderError,
    build_provider,
)
from core.assistant import Assistant, extract_tool, visible_portion  # noqa: E402
from core.conversation import Conversation, SessionState  # noqa: E402
from core.memory import MemoryStore  # noqa: E402
from database.database import Database  # noqa: E402
from terminal.animations import logo_rows  # noqa: E402
from terminal.commands import COMMANDS, cmd_save  # noqa: E402
from terminal.commands import AppContext  # noqa: E402
from tools.command_executor import assess_command, execute_command  # noqa: E402
from tools.file_manager import (  # noqa: E402
    SafetyError,
    create_folder,
    delete_path,
    is_protected,
    is_sensitive,
    replace_once,
    write_text,
)


class FakeUI:
    def __init__(self, write: str = "no", delete: bool = False, command: bool = False, memory: bool = False) -> None:
        self.write_decision = write
        self.delete_decision = delete
        self.command_decision = command
        self.memory_decision = memory
        self.events: list[tuple] = []
        self.text = ""
        self.finished: list[str] = []

    def begin_response(self) -> None:
        self.text = ""

    def update_response(self, text: str) -> None:
        self.text = text
        self.events.append(("update", text))

    def set_text(self, text: str) -> None:
        self.text = text

    def finish(self) -> None:
        self.finished.append(self.text)

    def notify(self, message: str, kind: str = "info") -> None:
        self.events.append((kind, message))

    def approve_memory(self, key: str, value: str) -> bool:
        self.events.append(("approve_memory", key, value))
        return self.memory_decision

    def approve_change(self, title: str, path: Path, preview: str, allow_all: bool = False) -> str:
        self.events.append(("approve_change", title, str(path), allow_all))
        return self.write_decision

    def approve_delete(self, path: Path) -> bool:
        self.events.append(("approve_delete", str(path)))
        return self.delete_decision

    def approve_command(self, command: str, cwd: Path) -> bool:
        self.events.append(("approve_command", command, str(cwd)))
        return self.command_decision

    def show_output(self, title: str, text: str) -> None:
        self.events.append(("output", title, text))


class ScriptedProvider(AIProvider):
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    async def stream(self, messages: list[dict[str, str]], temperature: float):
        self.seen.append(messages)
        text = self.replies.pop(0) if self.replies else "Done."
        for index in range(0, len(text), 8):
            yield text[index : index + 8]


class IsolatedCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.home = Path(self._tmpdir.name)
        self.previous = {
            "NEXUS_HOME": os.environ.get("NEXUS_HOME"),
            "NEXUS_ENV_FILE": os.environ.get("NEXUS_ENV_FILE"),
            "NEXUS_API_KEY": os.environ.get("NEXUS_API_KEY"),
        }
        os.environ["NEXUS_HOME"] = str(self.home)
        os.environ["NEXUS_ENV_FILE"] = str(self.home / ".env")
        os.environ.pop("NEXUS_API_KEY", None)
        self.db = Database(self.home / "data" / "nexus.db")
        self.memory = MemoryStore(self.db)
        session_id = self.db.create_session()
        self.workspace = self.home / "work"
        self.workspace.mkdir()
        self.state = SessionState(
            conversation=Conversation(self.db, session_id),
            settings={
                "provider": "openai",
                "model": "gpt-4o-mini",
                "base_url": "",
                "temperature": 0.2,
                "style": "balanced",
                "memory_enabled": True,
                "last_session_id": session_id,
            },
            workspace=self.workspace,
        )

    def tearDown(self) -> None:
        from tools.preview import stop_preview

        stop_preview()
        self.db.close()
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmpdir.cleanup()

    def assistant(self, replies: list[str], **ui_kwargs: object) -> tuple[Assistant, FakeUI, ScriptedProvider]:
        provider = ScriptedProvider(replies)
        assistant = Assistant(self.state, self.memory, provider_factory=lambda _settings: provider)
        ui = FakeUI(**ui_kwargs)  # type: ignore[arg-type]
        return assistant, ui, provider


class SafetyTests(IsolatedCase):
    def test_redact_hides_secrets_but_not_ordinary_code(self) -> None:
        secret = "sk-" + ("a" * 24)
        hidden = redact(f"token starts {secret} and api_key=supersecretvalue")
        self.assertNotIn(secret, hidden)
        self.assertNotIn("supersecretvalue", hidden)
        self.assertIn("[REDACTED]", hidden)
        self.assertEqual(redact("token = tokenizer.encode(text)"), "token = tokenizer.encode(text)")

    def test_mask_never_reveals_the_key(self) -> None:
        secret = "sk-" + ("b" * 24)
        self.assertNotIn(secret, mask_status(secret))
        self.assertEqual(mask_status(""), "not set")

    def test_settings_file_cannot_hold_an_api_key(self) -> None:
        settings = load_settings()
        settings["api_key"] = "sk-" + ("c" * 24)
        save_settings(settings)
        raw = settings_path().read_text(encoding="utf-8")
        self.assertNotIn("sk-", raw)
        self.assertNotIn("api_key", raw)

    def test_env_file_round_trip_stays_out_of_settings(self) -> None:
        secret = "sk-" + ("d" * 24)
        update_env_key("NEXUS_API_KEY", secret, self.home / ".env")
        self.assertEqual(get_api_key(load_settings()), secret)
        self.assertNotIn(secret, settings_path().read_text(encoding="utf-8") if settings_path().exists() else "")

    def test_exception_log_is_redacted(self) -> None:
        secret = "sk-" + ("e" * 24)
        try:
            raise RuntimeError(f"provider failed {secret}")
        except RuntimeError as exc:
            log_exception(exc)
        log_text = (self.home / "data" / "nexus.log").read_text(encoding="utf-8")
        self.assertNotIn(secret, log_text)
        self.assertIn("[REDACTED]", log_text)

    def test_protected_and_sensitive_paths(self) -> None:
        windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        self.assertTrue(is_protected(windows / "notepad.exe"))
        self.assertTrue(is_protected(Path(windows.anchor)))
        self.assertFalse(is_protected(self.workspace / "notes.txt"))
        self.assertTrue(is_sensitive(Path(".env")))
        self.assertTrue(is_sensitive(Path("secrets") / "id_rsa"))

    def test_laptop_glance_lists_user_files_and_skips_secrets(self) -> None:
        from tools.computer_view import answer_about_computer

        laptop = self.home / "laptop"
        desktop = laptop / "Desktop"
        desktop.mkdir(parents=True)
        (desktop / "notes.txt").write_text("hello from the laptop", encoding="utf-8")
        (desktop / ".env").write_text("SECRET=1", encoding="utf-8")
        overview = answer_about_computer("what is going on on my laptop", laptop)
        assert overview is not None
        self.assertIn("notes.txt", overview)
        self.assertNotIn(".env", overview)
        self.assertNotIn("SECRET", overview)
        desktop_only = answer_about_computer("show my desktop", laptop)
        assert desktop_only is not None
        self.assertIn("notes.txt", desktop_only)
        opened = answer_about_computer("read notes.txt on my desktop", laptop)
        assert opened is not None
        self.assertIn("hello from the laptop", opened)

    def test_a_build_request_plans_a_playable_file(self) -> None:
        from core.assistant import extract_tool
        from core.local_model import builtin_reply
        from core.maker import build_reply

        reply = build_reply("can you build me a small 2d driving game", self.home)
        assert reply is not None
        visible, tool, error = extract_tool(reply)
        self.assertIsNone(error)
        assert tool is not None
        self.assertEqual(tool["name"], "write_file")
        self.assertTrue(str(tool["arguments"]["path"]).endswith("index.html"))
        self.assertIn("ArrowLeft", tool["arguments"]["content"])
        self.assertIn("browser", visible.lower())
        assistant, ui, _provider = self.assistant([reply, "Opened."], write="yes")
        assistant.respond("can you build me a small 2d driving game", ui)
        saved = list((self.home / "made").rglob("index.html"))
        self.assertEqual(len(saved), 1)
        self.assertIn("<canvas", saved[0].read_text(encoding="utf-8"))
        follow = builtin_reply(
            [
                {"role": "user", "content": "can you build me a small 2d driving game"},
                {"role": "assistant", "content": visible},
                {"role": "user", "content": f"Tool result (write_file):\nWrote {saved[0]} (10 characters)."},
            ]
        )
        self.assertNotIn("<nexus_tool>", follow)
        self.assertIn("/made/", follow)
        self.assertNotIn(str(saved[0]), follow)
        self.assertIsNone(build_reply("what is 2 + 2", self.home))
        misspelled = build_reply("can you bild a game?", self.home)
        assert misspelled is not None
        _visible, tool, error = extract_tool(misspelled)
        self.assertIsNone(error)
        assert tool is not None
        self.assertIn("index.html", tool["arguments"]["path"])
        self.assertIn("<canvas", tool["arguments"]["content"])
        dashboard = build_reply("can you build me a shool dashboard", self.home)
        assert dashboard is not None
        self.assertIn("school dashboard", dashboard)
        self.assertIn("Due today", dashboard)
        self.assertIn("Essay draft", dashboard)
        self.assertNotIn("can you build me", dashboard)
        ad = build_reply("can you make a food ad", self.home)
        assert ad is not None
        self.assertIn("Hot, fresh", ad)
        self.assertIn("index.html", ad)
        self.assertIn("ad-visual", ad)
        self.assertIn("Sponsored", ad)
        self.assertNotIn(".poster h2", ad)
        poster = build_reply("can you make a food poster", self.home)
        assert poster is not None
        self.assertIn(".poster h2", poster)
        self.assertNotIn("ad-visual", poster)
        website = build_reply("make me a simple website", self.home)
        assert website is not None
        self.assertNotIn("simple website", website.lower())
        self.assertIn("<h1>", website)
        outside = self.home / "outside" / "note.txt"
        refused = (
            "<nexus_tool>\n"
            + json.dumps({"name": "write_file", "arguments": {"path": str(outside), "content": "no"}})
            + "\n</nexus_tool>"
        )
        assistant, ui, _provider = self.assistant([refused, "I did not write it."], write="yes")
        assistant.respond("Save that note outside the workspace", ui)
        self.assertFalse(outside.exists())
        page = self.workspace / "index.html"
        page.write_text("<h1>Preview</h1>", encoding="utf-8")
        from tools.preview import preview_status, start_preview

        url = start_preview(self.workspace, self.workspace)
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        self.assertIn(url, preview_status())
        import urllib.request

        with urllib.request.urlopen(url, timeout=5) as response:
            self.assertIn(b"Preview", response.read())
        from tools.page_fix import activate_html

        static = "<html><body><a href=\"#contact\">Contact</a><footer id=\"contact\"></footer></body></html>"
        fixed = activate_html(static)
        self.assertIn("<form", fixed)
        self.assertIn("Sent", fixed)
        self.assertIn("<script", fixed)
        scripted = static.replace("</body>", "<script>var ready = 1;</script></body>")
        repaired = activate_html(scripted)
        self.assertIn("var ready = 1", repaired)
        self.assertIn("data-nexus-fix", repaired)
        self.assertIn("<form", repaired)
        self.assertIsNone(build_reply("write a function to add numbers", self.home))
        self.assertIsNone(build_reply("write a poem about the ocean", self.home))
        from config import made_dir
        from core.assistant import _missing_path_excuse

        self.assertTrue(_missing_path_excuse("This path was not found."))
        assistant, ui, _provider = self.assistant(["This path was not found.", "It's ready."], write="yes")
        created = assistant._list({"path": "new-site"}, ui)
        self.assertTrue((self.workspace / "new-site").is_dir())
        self.assertIn("write_file", created)
        assistant.respond("build me a website", ui)
        self.assertTrue(any(made_dir().glob("*/index.html")))
        self.assertNotIn("path was not found", ui.finished[-1].lower())
        self.assertIsNotNone(build_reply("make a school dashboard", self.home))

    def test_a_website_keeps_going_after_a_folder_is_created(self) -> None:
        from core import local_model

        os.environ["NEXUS_API_KEY"] = "test-key"
        os.environ["NEXUS_BASE_URL"] = "https://example.test/v1"
        original = local_model._coding_answer

        def fake_answer(*_args: object, **_kwargs: object) -> tuple[str, str]:
            return "Open it here:\n/made/harbor/", ""

        local_model._coding_answer = fake_answer
        try:
            reply = local_model.builtin_reply(
                [
                    {"role": "user", "content": "build me a website"},
                    {"role": "user", "content": "Tool result (create_folder):\nCreated folder: site"},
                ]
            )
        finally:
            local_model._coding_answer = original
            os.environ.pop("NEXUS_API_KEY", None)
            os.environ.pop("NEXUS_BASE_URL", None)
        self.assertIn("/made/harbor/", reply)
        self.assertNotIn("was not created", reply)

        original_post = local_model._post_chat
        os.environ["NEXUS_API_KEY"] = "test-key"
        os.environ["NEXUS_BASE_URL"] = "https://example.test/v1"

        def refuse_model(*_args: object, **_kwargs: object) -> tuple[str, str]:
            raise AssertionError("the page was already saved")

        def feature_list(*_args: object, **_kwargs: object) -> tuple[str, str]:
            return "It includes:\n- Hero section with a headline\n- Feature cards", ""

        local_model._post_chat = refuse_model
        try:
            ready = local_model.builtin_reply(
                [
                    {"role": "user", "content": "build me a website"},
                    {
                        "role": "user",
                        "content": "Tool result (write_file):\nWrote C:/site/index.html (10 characters).\nOpen: /made/harbor/",
                    },
                ]
            )
            local_model._post_chat = feature_list
            page = local_model.builtin_reply([{"role": "user", "content": "build me a website"}])
        finally:
            local_model._post_chat = original_post
            os.environ.pop("NEXUS_API_KEY", None)
            os.environ.pop("NEXUS_BASE_URL", None)
        self.assertEqual(ready, "It's ready. Use it here:\n/made/harbor/")
        self.assertNotIn("Hero", ready)
        self.assertIn("write_file", page)
        self.assertIn("<h1>", page)
        self.assertNotIn("Hero section", page)

    def test_editor_lists_a_folder_and_explains_the_open_file(self) -> None:
        from core.local_model import builtin_reply
        from web.workspace import list_folder, read_editor_file, save_editor_file

        folder = self.workspace / "src"
        folder.mkdir()
        (folder / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
        (folder / ".env").write_text("SECRET=1", encoding="utf-8")
        names = [item["name"] for item in list_folder(str(folder), self.workspace)["entries"]]
        self.assertIn("app.py", names)
        self.assertNotIn(".env", names)
        opened = read_editor_file(str(folder / "app.py"), self.workspace)
        reply = builtin_reply(
            [
                {
                    "role": "system",
                    "content": "Editor file:\n"
                    + opened["path"]
                    + "\n\n"
                    + opened["content"]
                    + "\n\nWhen the user says this file, this code, or here, they mean the editor file.",
                },
                {"role": "user", "content": "explain this file"},
            ]
        )
        self.assertIn("hello", reply)
        save_editor_file(str(folder / "app.py"), "def hello():\n    return 2\n", self.workspace)
        self.assertIn("return 2", (folder / "app.py").read_text(encoding="utf-8"))

    def test_dangerous_commands_are_blocked_before_they_run(self) -> None:
        allowed, reason = assess_command("format C:")
        self.assertFalse(allowed)
        self.assertIn("blocked", reason.lower())
        refused = execute_command("format C:", self.workspace)
        self.assertIn("Refused", refused)
        blocked, _reason = assess_command(r"dir C:\Windows")
        self.assertFalse(blocked)
        denied, reason = assess_command("echo %OPENAI_API_KEY%")
        self.assertFalse(denied)
        self.assertIn("API", reason)
        safe, _reason = assess_command("echo nexus-ok")
        self.assertTrue(safe)

    def test_approved_command_returns_output(self) -> None:
        result = execute_command("echo nexus-ok", self.workspace, timeout=20)
        self.assertIn("nexus-ok", result)
        self.assertIn("Exit code: 0", result)


class FileAndMemoryTests(IsolatedCase):
    def test_write_list_edit_and_delete_require_real_paths(self) -> None:
        target = self.workspace / "src" / "app.py"
        write_text(target, "print('one')\n")
        created = create_folder(self.workspace / "src" / "pkg")
        self.assertIn("Created folder", created)
        updated = replace_once(target.read_text(encoding="utf-8"), "one", "two")
        write_text(target, updated)
        self.assertIn("two", target.read_text(encoding="utf-8"))
        with self.assertRaises(SafetyError):
            replace_once("same same", "same", "different")
        empty = self.workspace / "empty-dir"
        empty.mkdir()
        self.assertIn("Removed", delete_path(empty))
        self.assertFalse(empty.exists())

    def test_memory_updates_the_same_key_and_sessions_cascade(self) -> None:
        first = self.memory.add("editor", "VS Code")
        second = self.memory.add("editor", "Cursor")
        self.assertEqual(first, second)
        self.assertEqual(self.memory.all()[0]["value"], "Cursor")
        self.state.conversation.add_user("I like concise Python answers")
        self.state.conversation.add_assistant("Understood.")
        self.db.delete_session(self.state.conversation.id)
        self.assertEqual(self.db.get_messages(self.state.conversation.id), [])
        self.assertIsNone(self.db.get_session(self.state.conversation.id))

    def test_long_conversation_keeps_a_bounded_context(self) -> None:
        for index in range(40):
            self.state.conversation.add_user(f"topic {index} " + ("detail " * 40))
            self.state.conversation.add_assistant("ack")
        payload = self.state.conversation.model_messages("system prompt", max_chars=3000)
        history = payload[1:]
        self.assertLess(sum(len(item["content"]) for item in history if "Earlier topics" not in item["content"]), 4000)
        self.assertTrue(any("Earlier topics" in item["content"] for item in payload))

    def test_save_exports_markdown_without_overwriting(self) -> None:
        self.state.conversation.add_user("Hello Nexus")
        self.state.conversation.add_assistant("Hello. How can I help?")
        from rich.console import Console

        ctx = AppContext(Console(record=True, width=80), self.state, self.db, self.memory)
        cmd_save(ctx)
        cmd_save(ctx)
        exports = list((self.home / "saved").glob("*.md"))
        self.assertEqual(len(exports), 2)
        text = exports[0].read_text(encoding="utf-8")
        self.assertIn("Hello Nexus", text)
        self.assertIn("## NEXUS", text)


class AssistantTests(IsolatedCase):
    def test_tool_parser_hides_the_block_and_reads_json(self) -> None:
        raw = 'Sure.\n<nexus_tool>\n{"name": "read_file", "path": "note.txt"}\n</nexus_tool>'
        visible, tool, error = extract_tool(raw)
        self.assertEqual(visible, "Sure.")
        self.assertIsNone(error)
        assert tool is not None
        self.assertEqual(tool["name"], "read_file")
        self.assertEqual(tool["arguments"]["path"], "note.txt")
        self.assertNotIn("nexus_tool", visible_portion(raw + "<nexus_too"))

    def test_system_prompt_does_not_contain_the_api_key(self) -> None:
        secret = "sk-" + ("f" * 24)
        os.environ["NEXUS_API_KEY"] = secret
        assistant, _ui, _provider = self.assistant(["Hi"])
        prompt = assistant.build_system_prompt("How do I study fractions?", "")
        self.assertNotIn(secret, prompt)
        self.assertNotIn("NEXUS_API_KEY", prompt)
        self.assertIn(str(self.workspace), prompt)

    def test_write_is_declined_without_a_file(self) -> None:
        reply = (
            "Creating the file.\n"
            "<nexus_tool>\n"
            '{"name": "write_file", "arguments": {"path": "hello.py", "content": "print(123)\\n"}}\n'
            "</nexus_tool>"
        )
        assistant, ui, provider = self.assistant([reply, "I left it alone."], write="no")
        assistant.respond("Please create hello.py", ui)
        self.assertFalse((self.workspace / "hello.py").exists())
        self.assertIn("declined", json.dumps(provider.seen[1]).lower())
        self.assertTrue(all("<nexus_tool" not in text for text in ui.finished))

    def test_write_and_read_round_trip_with_secret_redaction(self) -> None:
        secret = "sk-" + ("g" * 24)
        note = self.workspace / "note.txt"
        note.write_text(f"hello\n{secret}\n", encoding="utf-8")
        read_reply = (
            "<nexus_tool>\n"
            '{"name": "read_file", "arguments": {"path": "note.txt"}}\n'
            "</nexus_tool>"
        )
        assistant, ui, provider = self.assistant([read_reply, "The note says hello."])
        assistant.respond("Read note.txt", ui)
        combined = json.dumps(provider.seen)
        self.assertIn("hello", combined)
        self.assertNotIn(secret, combined)
        self.assertIn("The note says hello.", ui.finished[-1])

    def test_command_refusal_ignores_a_yes_from_the_user(self) -> None:
        reply = (
            "<nexus_tool>\n"
            '{"name": "run_command", "arguments": {"command": "format C:"}}\n'
            "</nexus_tool>"
        )
        assistant, ui, provider = self.assistant([reply, "I stopped."], command=True)
        assistant.respond("format the disk", ui)
        self.assertFalse(any(event[0] == "approve_command" for event in ui.events))
        self.assertIn("Refused", json.dumps(provider.seen[1]))

    def test_explicit_memory_is_saved_only_after_approval(self) -> None:
        assistant, ui, _provider = self.assistant(["I will remember that."], memory=True)
        assistant.respond("remember that I prefer concise Python answers", ui)
        self.assertEqual(len(self.memory.all()), 1)
        self.assertIn("concise Python", self.memory.all()[0]["value"])

    def test_follow_up_history_is_sent_to_the_provider(self) -> None:
        assistant, ui, provider = self.assistant(["First answer.", "Second answer."])
        assistant.respond("My project uses Python", ui)
        assistant.respond("What language did I just mention?", ui)
        sent = json.dumps(provider.seen[1])
        self.assertIn("My project uses Python", sent)
        self.assertIn("First answer.", sent)


class ProviderTests(unittest.TestCase):
    def test_streams_server_sent_events(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertTrue(request.url.path.endswith("/chat/completions"))
            self.assertTrue(request.headers["Authorization"].startswith("Bearer "))
            self.assertNotIn("Authorization", request.url.query.decode())
            payload = json.loads(request.content.decode())
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["model"], "gpt-4o-mini")
            body = (
                'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"Nexus"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=body)

        provider = OpenAICompatibleProvider(
            base_url="http://example.com/v1",
            api_key="sk-" + ("h" * 24),
            model="gpt-4o-mini",
            transport=httpx.MockTransport(handler),
        )
        text = asyncio.run(collect(provider))
        self.assertEqual(text, "Hello Nexus")

    def test_missing_key_never_calls_the_network(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise AssertionError("The provider should not be contacted without a key.")

        provider = OpenAICompatibleProvider(
            base_url="http://example.com/v1",
            api_key="",
            model="gpt-4o-mini",
            transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(ProviderError) as caught:
            asyncio.run(collect(provider))
        self.assertIn("API key", str(caught.exception))

    def test_rejected_key_has_a_safe_hint(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": {"message": "Incorrect API key provided"}})

        provider = OpenAICompatibleProvider(
            base_url="http://example.com/v1",
            api_key="sk-" + ("i" * 24),
            model="gpt-4o-mini",
            transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(ProviderError) as caught:
            asyncio.run(collect(provider))
        self.assertIn("rejected", caught.exception.hint.lower())
        self.assertNotIn("sk-", str(caught.exception))

    def test_non_stream_fallback(self) -> None:
        calls: list[bool] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            calls.append(bool(payload["stream"]))
            if payload["stream"]:
                return httpx.Response(400, json={"error": {"message": "stream is not supported"}})
            return httpx.Response(200, json={"choices": [{"message": {"content": "Hello from fallback"}}]})

        provider = OpenAICompatibleProvider(
            base_url="http://example.com/v1",
            api_key="sk-" + ("j" * 24),
            model="demo",
            transport=httpx.MockTransport(handler),
        )
        self.assertEqual(asyncio.run(collect(provider)), "Hello from fallback")
        self.assertEqual(calls, [True, False])

    def test_ollama_preset_does_not_require_a_key(self) -> None:
        settings = {
            "provider": "ollama",
            "model": "llama3.2",
            "base_url": "",
            "temperature": 0.4,
            "style": "tutor",
            "memory_enabled": True,
            "last_session_id": None,
        }
        provider = build_provider(settings)
        assert isinstance(provider, OpenAICompatibleProvider)
        self.assertFalse(provider.requires_key)
        self.assertEqual(provider.base_url, "http://127.0.0.1:11434/v1")
        self.assertEqual(provider.model, "llama3.2")

    def test_nexus_provider_needs_no_key(self) -> None:
        from core.local_model import LocalProvider

        with tempfile.TemporaryDirectory() as tmp:
            previous = {name: os.environ.get(name) for name in ("NEXUS_HOME", "NEXUS_ENV_FILE", "NEXUS_PROVIDER")}
            os.environ["NEXUS_HOME"] = tmp
            os.environ["NEXUS_ENV_FILE"] = str(Path(tmp) / ".env")
            os.environ.pop("NEXUS_PROVIDER", None)
            try:
                settings = load_settings()
            finally:
                for name, value in previous.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
        self.assertEqual(settings["provider"], "nexus")
        self.assertEqual(settings["model"], "nexus-local")
        provider = build_provider(settings)
        self.assertIsInstance(provider, LocalProvider)

    def test_builtin_answers_math_without_a_key(self) -> None:
        from core.local_model import LocalProvider, builtin_reply

        self.assertIn("84", builtin_reply([{"role": "user", "content": "What is 12 * (3 + 4)?"}]))
        self.assertIn("60", builtin_reply([{"role": "user", "content": "what is 5x12"}]))
        self.assertNotIn("tell me what to make", builtin_reply([{"role": "user", "content": "what is 5x12"}]).lower())
        provider = LocalProvider()
        provider.force_builtin = True
        self.assertIn("Hello", asyncio.run(collect(provider)))

    def test_plain_question_uses_a_short_answer(self) -> None:
        import httpx

        from core.local_model import builtin_reply

        class Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {"choices": [{"message": {"content": "A dog is a loyal pet that people keep at home."}}]}

        def post(url, headers, json, timeout):  # noqa: A002
            self.assertIn("chat/completions", url)
            self.assertEqual(json["messages"][-1]["content"], "what is a dog")
            self.assertEqual(timeout, 45.0)
            return Response()

        previous = httpx.post
        httpx.post = post
        try:
            reply = builtin_reply([{"role": "user", "content": "what is a dog"}])
        finally:
            httpx.post = previous
        self.assertIn("loyal pet", reply)
        self.assertNotIn("tell me what to make", reply.lower())

        def post_poem(url, headers, json, timeout):  # noqa: A002
            self.assertEqual(json["messages"][-1]["content"], "write a poem about the ocean")
            self.assertIn("poem", json["messages"][0]["content"].lower())
            return Response()

        httpx.post = post_poem
        try:
            poem = builtin_reply([{"role": "user", "content": "write a poem about the ocean"}])
        finally:
            httpx.post = previous
        self.assertIn("loyal pet", poem)
        self.assertNotIn("<nexus_tool>", poem)

    def test_a_busy_answer_service_is_tried_again(self) -> None:
        import time

        import httpx

        from core.local_model import builtin_reply

        calls = {"count": 0}

        class Ok:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {"choices": [{"message": {"content": "A business sells a product or a service."}}]}

        def post(url, headers, json, timeout):  # noqa: A002
            calls["count"] += 1
            if calls["count"] == 1:
                request = httpx.Request("POST", url)
                response = httpx.Response(429, headers={"retry-after": "0"}, request=request)
                raise httpx.HTTPStatusError("busy", request=request, response=response)
            return Ok()

        previous_post = httpx.post
        previous_sleep = time.sleep
        httpx.post = post
        time.sleep = lambda *_args, **_kwargs: None
        try:
            reply = builtin_reply([{"role": "user", "content": "a business"}])
        finally:
            httpx.post = previous_post
            time.sleep = previous_sleep
        self.assertGreater(calls["count"], 1)
        self.assertIn("sells a product", reply)
        self.assertNotIn("could not answer", reply.lower())

    def test_thinking_explains_a_calculation(self) -> None:
        from core.local_model import answer_question

        answer, thought = answer_question(
            [{"role": "user", "content": "what is 5x12"}],
            allow_cloud=False,
            think=True,
        )
        self.assertIn("60", answer)
        self.assertIn("arithmetic", thought)
        plain, quiet = answer_question(
            [{"role": "user", "content": "what is 5x12"}],
            allow_cloud=False,
            think=False,
        )
        self.assertIn("60", plain)
        self.assertEqual(quiet, "")

    def test_thinking_keeps_model_reasoning_separate(self) -> None:
        import httpx

        from core.local_model import answer_question

        class Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "A dog is a loyal pet.",
                                "reasoning": "The question asks for a definition, so I'll define a dog briefly.",
                            }
                        }
                    ]
                }

        def post(url, headers, json, timeout):  # noqa: A002
            self.assertEqual(json["reasoning_effort"], "low")
            self.assertTrue(json["include_reasoning"])
            self.assertEqual(timeout, 45.0)
            return Response()

        previous = httpx.post
        httpx.post = post
        try:
            answer, thought = answer_question([{"role": "user", "content": "what is a dog"}], think=True)
        finally:
            httpx.post = previous
        self.assertIn("loyal pet", answer)
        self.assertIn("definition", thought)
        self.assertNotIn("loyal pet", thought)

    def test_todo_list_is_not_treated_as_a_python_list(self) -> None:
        from core.local_model import builtin_reply

        ordinary = builtin_reply([{"role": "user", "content": "what is a todo list"}], allow_cloud=False)
        self.assertNotIn("append", ordinary.lower())
        programming = builtin_reply([{"role": "user", "content": "what is a list"}], allow_cloud=False)
        self.assertIn("append", programming.lower())

    def test_a_photo_is_read_instead_of_a_programming_definition(self) -> None:
        import httpx

        from config import redact
        from core.local_model import answer_question, attach_photo

        picture = "data:image/jpeg;base64," + ("A" * 40)
        stored = attach_photo("what is a list", picture)
        self.assertIn("[[nexus-photo:", stored)
        self.assertIn(picture, redact(stored + "\napi_key=super-secret-value"))
        self.assertIn("[REDACTED]", redact("api_key=super-secret-value\n\n" + stored))
        offline = answer_question([{"role": "user", "content": stored}], allow_cloud=False)
        self.assertNotIn("append", offline[0].lower())
        self.assertIn("picture", offline[0].lower())
        with self.assertRaises(ValueError):
            attach_photo("help", "https://example.com/homework.jpg")

        class Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {"choices": [{"message": {"content": "Question 1 asks for the sum of 2 and 3, which is 5."}}]}

        def post(url, headers, json, timeout):  # noqa: A002
            content = json["messages"][-1]["content"]
            self.assertIsInstance(content, list)
            self.assertEqual(content[1]["image_url"]["url"], picture)
            self.assertIn("schoolwork", json["messages"][0]["content"])
            self.assertEqual(timeout, 60.0)
            follow = json["messages"]
            self.assertIn("question 2", follow[-1]["content"][0]["text"].lower())
            return Response()

        previous_key = os.environ.get("NEXUS_API_KEY")
        previous_post = httpx.post
        os.environ["NEXUS_API_KEY"] = "test-key"
        httpx.post = post
        try:
            reply = answer_question(
                [
                    {"role": "user", "content": stored},
                    {"role": "assistant", "content": "The first question is 2 plus 3."},
                    {"role": "user", "content": "what about question 2"},
                ]
            )[0]
        finally:
            httpx.post = previous_post
            if previous_key is None:
                os.environ.pop("NEXUS_API_KEY", None)
            else:
                os.environ["NEXUS_API_KEY"] = previous_key
        self.assertIn("sum of 2 and 3", reply)

    def test_an_application_uses_the_coding_assistant(self) -> None:
        import httpx

        from config import ROOT
        from core.local_model import answer_question, is_coding_request
        from tools.file_manager import is_app_source

        self.assertFalse(is_coding_request("make a snake game"))
        self.assertFalse(is_coding_request("make a food poster"))
        self.assertTrue(is_coding_request("build an application"))
        self.assertTrue(is_coding_request("fix the bug in this game"))
        self.assertTrue(is_coding_request("change the button color"))
        self.assertFalse(is_coding_request("what is a dog"))
        self.assertTrue(is_app_source(ROOT / "core" / "local_model.py"))
        self.assertFalse(is_app_source(Path(tempfile.gettempdir()) / "notes.txt"))
        offline = answer_question([{"role": "user", "content": "build an application"}], allow_cloud=False)
        self.assertIn("coding model", offline[0].lower())
        self.assertNotIn("I'll build this", offline[0])
        poster = answer_question([{"role": "user", "content": "make a food poster"}], allow_cloud=False)
        self.assertIn("Allow the file", poster[0])

        class Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    "I'll add a button.\n"
                                    "<nexus_tool>\n"
                                    '{"name": "write_file", "arguments": {"path": "button/index.html", "content": "<button>Go</button>"}}\n'
                                    "</nexus_tool>"
                                )
                            }
                        }
                    ]
                }

        def post(url, headers, json, timeout):  # noqa: A002
            self.assertIn("project folder", json["messages"][0]["content"].lower())
            self.assertIn("nexus_tool", json["messages"][0]["content"])
            self.assertIn("Tool result", json["messages"][-2]["content"])
            self.assertEqual(timeout, 60.0)
            return Response()

        previous_key = os.environ.get("NEXUS_API_KEY")
        previous_post = httpx.post
        os.environ["NEXUS_API_KEY"] = "test-key"
        httpx.post = post
        try:
            reply = answer_question(
                [
                    {"role": "user", "content": "build an application"},
                    {"role": "assistant", "content": "I'll look at the folder."},
                    {"role": "user", "content": "Tool result (list_dir):\napp.py"},
                    {"role": "user", "content": "build an application"},
                ]
            )[0]
        finally:
            httpx.post = previous_post
            if previous_key is None:
                os.environ.pop("NEXUS_API_KEY", None)
            else:
                os.environ["NEXUS_API_KEY"] = previous_key
        self.assertIn("<nexus_tool>", reply)
        self.assertIn("button", reply)
        from core.local_model import _attach_save

        from core.local_model import _normalize_tool_call

        converted = _normalize_tool_call(
            "I'll look.\n<tool_call>\n<function=list_dir>\n<parameter=path>\nprojects\n</parameter>\n</function>\n</tool_call>"
        )
        self.assertIn('"name": "list_dir"', converted)
        self.assertNotIn("<tool_call>", converted)
        saved = _attach_save("See this.\n```html\n<h1>Hi</h1>\n```", "button app")
        self.assertIn("write_file", saved)
        self.assertIn("<h1>Hi</h1>", saved)
        self.assertIn("NEXUS", saved)
        self.assertNotIn("```", saved)

    def test_identity_question_is_answered_without_the_model(self) -> None:
        from core.local_model import builtin_reply

        reply = builtin_reply([{"role": "user", "content": "what do you do?"}], allow_cloud=False)
        self.assertIn("I answer questions", reply)
        self.assertNotIn("could not answer", reply.lower())


class SessionApiTests(unittest.TestCase):
    def test_conversations_can_be_renamed_and_reopened(self) -> None:
        from web.server import WebApp

        with tempfile.TemporaryDirectory() as tmp:
            previous = {name: os.environ.get(name) for name in ("NEXUS_HOME", "NEXUS_ENV_FILE", "NEXUS_API_KEY")}
            os.environ["NEXUS_HOME"] = tmp
            os.environ["NEXUS_ENV_FILE"] = str(Path(tmp) / ".env")
            os.environ.pop("NEXUS_API_KEY", None)
            app = WebApp()
            try:
                first = app.state.conversation.session_id
                renamed = app.rename_session(first, "Homework chat")
                self.assertTrue(any(item["title"] == "Homework chat" for item in renamed["sessions"]))
                self.assertIn("qwen/qwen3.8-27b", renamed["models"])
                second = app.new_chat()
                self.assertNotEqual(second["session_id"], first)
                opened = app.open_session(first)
                self.assertEqual(opened["session_id"], first)
                self.assertIn("messages", opened)
                refused = app.set_cloud_model("not-a-model")
                self.assertEqual(refused["model"], "qwen/qwen3.8-27b")
                chosen = app.set_cloud_model("qwen/qwen3.8-27b")
                self.assertEqual(chosen["model"], "qwen/qwen3.8-27b")
                self.assertEqual(chosen["turn"]["steps"], [])
            finally:
                app.close()
                for name, value in previous.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value


class InterfaceTests(unittest.TestCase):
    def test_logo_rows_align(self) -> None:
        rows = logo_rows()
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({len(row) for row in rows}), 1)

    def test_required_commands_are_listed(self) -> None:
        names = [name for name, _description in COMMANDS]
        for required in ("/help", "/clear", "/history", "/new", "/save", "/model", "/memory", "/settings", "/exit"):
            self.assertIn(required, names)

    def test_highlighted_reply_renders(self) -> None:
        from rich.console import Console
        from rich.markdown import Markdown
        from rich.panel import Panel

        console = Console(record=True, width=80, force_terminal=True, color_system="truecolor")
        console.print(Panel("Hello Nexus!", title="YOU"))
        console.print(Panel(Markdown("```python\ndef hello():\n    print('hi')\n```", code_theme="monokai"), title="NEXUS"))
        text = console.export_text()
        self.assertIn("Hello Nexus!", text)
        self.assertIn("def hello", text)

    def test_terminal_session_starts_and_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["NEXUS_HOME"] = tmp
            env["NEXUS_ENV_FILE"] = str(Path(tmp) / ".env")
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env.pop("NEXUS_API_KEY", None)
            proc = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "--no-anim"],
                input="/help\n/model\n/memory\n/history\n/new\n/exit\n",
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=30,
                cwd=ROOT,
                env=env,
            )
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        output = proc.stdout
        self.assertIn("Your intelligent terminal companion.", output)
        self.assertIn("/help", output)
        self.assertIn("/settings", output)
        self.assertIn("nexus-local", output)
        self.assertNotIn("/tokens", output)
        self.assertIn("No saved memories", output)
        self.assertIn("signing off", output)


class WebTests(unittest.TestCase):
    def test_web_page_answers_without_a_key(self) -> None:
        import threading
        import urllib.error
        import urllib.request

        from web.server import serve

        with tempfile.TemporaryDirectory() as tmp:
            previous = {name: os.environ.get(name) for name in ("NEXUS_HOME", "NEXUS_ENV_FILE", "NEXUS_API_KEY")}
            os.environ["NEXUS_HOME"] = tmp
            os.environ["NEXUS_ENV_FILE"] = str(Path(tmp) / ".env")
            os.environ.pop("NEXUS_API_KEY", None)
            httpd = serve(port=0, open_browser=False)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                port = httpd.server_address[1]
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(base + "/", timeout=10) as page:
                    html = page.read().decode("utf-8")
                self.assertIn("NEXUS AI", html)
                self.assertIn("does not ask for an API key", html)
                poster = Path(tmp) / "made" / "poster"
                poster.mkdir(parents=True)
                (poster / "index.html").write_text("<h1>Fresh poster</h1>", encoding="utf-8")
                with urllib.request.urlopen(base + "/made/poster/", timeout=10) as preview:
                    self.assertIn("Fresh poster", preview.read().decode("utf-8"))
                note = (Path(tmp) / "data" / "sign-in.txt").read_text(encoding="utf-8")
                password = next(
                    line.split("=", 1)[1].strip()
                    for line in note.splitlines()
                    if line.startswith("password=")
                )
                login = urllib.request.Request(
                    base + "/api/auth/login",
                    data=json.dumps({"email": "owner@nexus.local", "password": password}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(login, timeout=10) as response:
                    token = json.loads(response.read().decode("utf-8"))["token"]
                denied = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps({"message": "Hi"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as blocked:
                    urllib.request.urlopen(denied, timeout=10)
                self.assertEqual(blocked.exception.code, 401)
                request = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps({"message": "Hi"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(request, timeout=20) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.assertEqual(payload["turn"]["status"], "done")
                self.assertTrue(any("Hello" in message["content"] for message in payload["messages"]))
                picture = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps(
                        {
                            "message": "help with this homework",
                            "image": "data:image/jpeg;base64," + ("A" * 40),
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(picture, timeout=20) as response:
                    pictured = json.loads(response.read().decode("utf-8"))
                self.assertTrue(
                    any("could not read that picture" in message["content"].lower() for message in pictured["messages"])
                )
                rejected = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps({"message": "help", "image": "https://example.com/a.jpg"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(rejected, timeout=20) as response:
                    refused = json.loads(response.read().decode("utf-8"))
                self.assertIn("could not be used", refused["error"])
            finally:
                httpd.shutdown()
                thread.join(timeout=5)
                httpd.server_close()
                app = getattr(httpd, "app", None)
                if app is not None:
                    app.close()
                for name, value in previous.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value


async def collect(provider: AIProvider) -> str:
    parts: list[str] = []
    async for chunk in provider.stream([{"role": "user", "content": "Hi"}], 0.2):
        parts.append(chunk)
    return "".join(parts)


if __name__ == "__main__":
    unittest.main()
