"""Slash commands for the NEXUS terminal."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from getpass import getpass
from pathlib import Path

from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from config import (
    APP_NAME,
    PROVIDERS,
    STYLES,
    get_api_key,
    mask_status,
    provider_spec,
    redact,
    resolved_base_url,
    save_settings,
    saved_dir,
    update_env_key,
)
from core.conversation import Conversation, SessionState
from core.memory import MemoryStore
from database.database import Database

COMMANDS = [
    ("/help", "Show all available commands."),
    ("/clear", "Clear the terminal."),
    ("/history", "Show saved conversations. /history open <id> resumes one. /history delete <id> removes it."),
    ("/new", "Start a new conversation."),
    ("/save", "Export the current conversation to a Markdown file."),
    ("/model", "Show or change the AI model. Example: /model gpt-4o-mini"),
    ("/memory", "View memory. /memory forget <id> deletes one. /memory add key | value saves one."),
    ("/settings", "Change the provider, model, style, temperature, and memory."),
    ("/exit", "Exit NEXUS AI. /quit does the same."),
]


@dataclass
class AppContext:
    console: Console
    state: SessionState
    db: Database
    memory: MemoryStore


def status_text(state: SessionState) -> str:
    settings = state.settings
    spec = provider_spec(settings)
    memory = "memory on" if settings.get("memory_enabled", True) else "memory off"
    if spec.id == "nexus":
        auth = "built-in"
    elif spec.requires_key:
        auth = "key ready" if get_api_key(settings) else "key missing"
    elif settings.get("provider") == "ollama":
        auth = "local model"
    else:
        auth = "key optional"
    model = settings.get("model") or spec.default_model
    return f"{spec.label}  ·  {model}  ·  {memory}  ·  {auth}  ·  session {state.conversation.id}"


def handle(ctx: AppContext, line: str) -> bool:
    """Run a slash command. Return True when the app should exit."""
    parts = line.strip().split(maxsplit=1)
    name = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""
    routes = {
        "/help": lambda: cmd_help(ctx),
        "/?": lambda: cmd_help(ctx),
        "/clear": lambda: cmd_clear(ctx),
        "/history": lambda: cmd_history(ctx, arg),
        "/new": lambda: cmd_new(ctx),
        "/save": lambda: cmd_save(ctx),
        "/model": lambda: cmd_model(ctx, arg),
        "/memory": lambda: cmd_memory(ctx, arg),
        "/settings": lambda: cmd_settings(ctx),
        "/exit": lambda: True,
        "/quit": lambda: True,
    }
    action = routes.get(name)
    if action is None:
        ctx.console.print("[yellow]Unknown command.[/] Type [cyan]/help[/] to see the list.\n")
        return False
    result = action()
    return bool(result)


def ask(console: Console, prompt: str) -> str:
    try:
        return console.input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return ""


def cmd_help(ctx: AppContext) -> None:
    table = Table(
        title="NEXUS AI commands",
        border_style="#00B4D8",
        header_style="bold #7FDBFF",
        show_lines=False,
        pad_edge=False,
    )
    table.add_column("Command", style="bold cyan", no_wrap=True)
    table.add_column("What it does")
    for command, description in COMMANDS:
        table.add_row(command, description)
    ctx.console.print()
    ctx.console.print(table)
    ctx.console.print(
        "[dim]End a line with \\ to keep typing. Relative files are saved in the folder where you launched NEXUS.[/]\n"
    )


def cmd_clear(ctx: AppContext) -> None:
    ctx.console.clear()
    ctx.console.print(Align.center(Text("NEXUS AI", style="bold #7FDBFF")))
    ctx.console.print(Align.center(Text("Your intelligent terminal companion.", style="italic #90E0EF")))
    ctx.console.print(Align.center(Text(status_text(ctx.state), style="dim")))
    ctx.console.print()


def cmd_history(ctx: AppContext, arg: str) -> None:
    if not arg:
        _show_history(ctx)
        return
    parts = arg.split(maxsplit=1)
    action = parts[0].lower()
    target = parts[1].strip() if len(parts) > 1 else ""
    if action in {"open", "resume"} and target.isdigit():
        _open_history(ctx, int(target))
        return
    if action == "delete" and target.isdigit():
        _delete_history(ctx, int(target))
        return
    ctx.console.print("[yellow]Use /history, /history open <id>, or /history delete <id>.[/]\n")


def _show_history(ctx: AppContext) -> None:
    sessions = ctx.db.list_sessions()
    if not sessions:
        ctx.console.print("[dim]No conversations yet.[/]\n")
        return
    table = Table(title="Conversations", border_style="#00B4D8", header_style="bold #7FDBFF")
    table.add_column("ID", justify="right", style="cyan")
    table.add_column("Title", overflow="fold")
    table.add_column("Messages", justify="right")
    table.add_column("Updated")
    table.add_column("Export")
    for session in sessions:
        updated = str(session["updated_at"]).replace("T", " ")[:16]
        table.add_row(
            str(session["id"]),
            session["title"],
            str(session["message_count"]),
            updated,
            "yes" if session["saved"] else "",
        )
    ctx.console.print()
    ctx.console.print(table)
    ctx.console.print("[dim]Resume with /history open <id>. Delete with /history delete <id>.[/]\n")


def _open_history(ctx: AppContext, session_id: int) -> None:
    session = ctx.db.get_session(session_id)
    if session is None:
        ctx.console.print(f"[yellow]No conversation with id {session_id}.[/]\n")
        return
    ctx.state.conversation = Conversation(ctx.db, session_id)
    ctx.state.settings["last_session_id"] = session_id
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Resumed[/] {session['title']} [dim](session {session_id})[/]\n")


def _delete_history(ctx: AppContext, session_id: int) -> None:
    session = ctx.db.get_session(session_id)
    if session is None:
        ctx.console.print(f"[yellow]No conversation with id {session_id}.[/]\n")
        return
    exports = _exports_for(session_id)
    extra = ""
    if exports:
        extra = "\nThis also deletes the exported Markdown file." if len(exports) == 1 else f"\nThis also deletes {len(exports)} exported Markdown files."
    ctx.console.print(
        Panel(
            Text(f"{session['title']}\nSession {session_id}{extra}"),
            title="[bold red]Delete this conversation?[/]",
            border_style="red",
            padding=(1, 2),
        )
    )
    answer = ask(ctx.console, "[red]Delete[/] [dim](y/N)[/] ").lower()
    if answer not in {"y", "yes"}:
        ctx.console.print("[dim]Kept.[/]\n")
        return
    ctx.db.delete_session(session_id)
    for path in exports:
        try:
            path.unlink()
        except OSError:
            ctx.console.print(f"[yellow]Could not remove {path.name}.[/]")
    if ctx.state.conversation.id == session_id:
        new_id = ctx.db.create_session()
        ctx.state.conversation = Conversation(ctx.db, new_id)
        ctx.state.settings["last_session_id"] = new_id
        save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Deleted session {session_id}.[/]\n")


def _exports_for(session_id: int) -> list[Path]:
    folder = saved_dir()
    if not folder.exists():
        return []
    return sorted(path for path in folder.glob(f"session-{session_id}-*.md") if path.is_file())


def cmd_new(ctx: AppContext) -> None:
    messages = ctx.state.conversation.messages()
    has_user = any(message["role"] == "user" for message in messages)
    if not has_user:
        ctx.console.print("[dim]This is already a fresh conversation.[/]\n")
        return
    session_id = ctx.db.create_session()
    ctx.state.conversation = Conversation(ctx.db, session_id)
    ctx.state.settings["last_session_id"] = session_id
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]New conversation[/] [dim](session {session_id})[/]\n")


def cmd_save(ctx: AppContext) -> None:
    messages = [message for message in ctx.state.conversation.messages() if message["role"] in {"user", "assistant"}]
    if not messages:
        ctx.console.print("[yellow]There is nothing to save yet.[/]\n")
        return
    session = ctx.db.get_session(ctx.state.conversation.id)
    title = session["title"] if session else "conversation"
    folder = saved_dir()
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "conversation"
    path = folder / f"session-{ctx.state.conversation.id}-{slug}.md"
    if path.exists():
        stamp = datetime.now().strftime("%H%M%S")
        path = folder / f"session-{ctx.state.conversation.id}-{slug}-{stamp}.md"
    lines = [f"# {APP_NAME} — {title}", "", f"Session {ctx.state.conversation.id}", ""]
    for message in messages:
        heading = "You" if message["role"] == "user" else "NEXUS"
        lines.extend([f"## {heading}", "", redact(message["content"]), ""])
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    ctx.db.mark_saved(ctx.state.conversation.id)
    ctx.console.print(f"[green]Saved[/] {path}\n")


def cmd_model(ctx: AppContext, arg: str) -> None:
    if not arg.strip():
        spec = provider_spec(ctx.state.settings)
        body = Text()
        body.append(f"Provider  {spec.label}\n")
        body.append(f"Model     {ctx.state.settings['model']}\n\n")
        body.append("Change it with ")
        body.append("/model model-name", style="cyan")
        ctx.console.print(Panel(body, title="[bold #7FDBFF]Model[/]", border_style="#00B4D8", padding=(1, 2)))
        ctx.console.print()
        return
    model = " ".join(arg.split())[:120]
    ctx.state.settings["model"] = model
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Model set to[/] {model}\n")


def cmd_memory(ctx: AppContext, arg: str) -> None:
    if not arg.strip():
        _show_memory(ctx)
        return
    parts = arg.split(maxsplit=1)
    action = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""
    if action == "forget" and rest.strip().isdigit():
        if ctx.memory.delete(int(rest.strip())):
            ctx.console.print("[green]Memory removed.[/]\n")
        else:
            ctx.console.print("[yellow]No memory with that id.[/]\n")
        return
    if action == "add" and "|" in rest:
        key, value = rest.split("|", 1)
        try:
            ctx.memory.add(key, value)
        except ValueError:
            ctx.console.print("[yellow]Add a value after the | character.[/]\n")
            return
        ctx.console.print("[green]Memory saved.[/]\n")
        return
    ctx.console.print("[yellow]Use /memory, /memory forget <id>, or /memory add key | value.[/]\n")


def _show_memory(ctx: AppContext) -> None:
    rows = ctx.memory.all()
    if not rows:
        ctx.console.print("[dim]No saved memories yet. Say “remember that …” or use /memory add key | value.[/]\n")
        return
    table = Table(title="Memory", border_style="#00B4D8", header_style="bold #7FDBFF")
    table.add_column("ID", justify="right", style="cyan")
    table.add_column("Key", overflow="fold")
    table.add_column("Value", overflow="fold")
    for row in rows:
        value = " ".join(str(row["value"]).split())
        if len(value) > 80:
            value = value[:79] + "…"
        table.add_row(str(row["id"]), str(row["key"]), value)
    ctx.console.print()
    ctx.console.print(table)
    ctx.console.print("[dim]Remove one with /memory forget <id>.[/]\n")


def cmd_settings(ctx: AppContext) -> None:
    while True:
        _print_settings(ctx)
        ctx.console.print(
            "[cyan]1[/] Provider    [cyan]2[/] API key (cloud only)    [cyan]3[/] Model    [cyan]4[/] Style\n"
            "[cyan]5[/] Temperature [cyan]6[/] Memory     [cyan]7[/] Base URL\n"
        )
        choice = ask(ctx.console, "[cyan]Setting[/] [dim](1-7, Enter to close)[/] ").lower()
        if choice in {"", "0", "b", "back", "q"}:
            ctx.console.print()
            return
        actions = {
            "1": _set_provider,
            "2": _set_key,
            "3": _set_model,
            "4": _set_style,
            "5": _set_temperature,
            "6": _set_memory,
            "7": _set_base_url,
        }
        action = actions.get(choice)
        if action is None:
            ctx.console.print("[yellow]Choose a number from 1 to 7.[/]")
            continue
        action(ctx)


def _print_settings(ctx: AppContext) -> None:
    settings = ctx.state.settings
    spec = provider_spec(settings)
    access = "not used" if spec.id == "nexus" else mask_status(get_api_key(settings))
    lines = "\n".join(
        [
            f"Provider      {spec.label}",
            f"Model         {settings['model']}",
            f"Base URL      {resolved_base_url(settings) or '(not set)'}",
            f"API key       {access}",
            f"Style         {settings['style']}",
            f"Temperature   {settings['temperature']}",
            f"Memory        {'on' if settings['memory_enabled'] else 'off'}",
        ]
    )
    ctx.console.print(Panel(Text(lines), title="[bold #7FDBFF]Settings[/]", border_style="#00B4D8", padding=(1, 2)))


def _set_provider(ctx: AppContext) -> None:
    ids = list(PROVIDERS)
    for index, provider_id in enumerate(ids, start=1):
        spec = PROVIDERS[provider_id]
        ctx.console.print(f"[cyan]{index}[/] {spec.label} [dim]{spec.default_model}[/]")
    choice = ask(ctx.console, "Provider number: ")
    if not choice.isdigit() or not 1 <= int(choice) <= len(ids):
        ctx.console.print("[yellow]No change.[/]")
        return
    provider_id = ids[int(choice) - 1]
    spec = PROVIDERS[provider_id]
    ctx.state.settings["provider"] = provider_id
    ctx.state.settings["model"] = spec.default_model
    ctx.state.settings["base_url"] = ""
    if provider_id == "custom":
        url = ask(ctx.console, "Base URL (ends with /v1): ")
        ctx.state.settings["base_url"] = url.strip()
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Provider set to {spec.label}. Model is {ctx.state.settings['model']}.[/]")


def _set_key(ctx: AppContext) -> None:
    ctx.console.print("[dim]Typing stays hidden. The key is stored in .env and is never shown again.[/]")
    try:
        value = getpass("API key: ")
    except Exception:
        ctx.console.print("[yellow]Hidden input is unavailable. Edit .env and set NEXUS_API_KEY.[/]")
        return
    if not value.strip():
        ctx.console.print("[dim]Key unchanged.[/]")
        return
    update_env_key("NEXUS_API_KEY", value.strip())
    ctx.console.print(f"[green]API key {mask_status(value.strip())}.[/]")


def _set_model(ctx: AppContext) -> None:
    model = ask(ctx.console, "Model name: ")
    if not model:
        ctx.console.print("[dim]No change.[/]")
        return
    ctx.state.settings["model"] = model[:120]
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Model set to {ctx.state.settings['model']}.[/]")


def _set_style(ctx: AppContext) -> None:
    for index, style in enumerate(STYLES, start=1):
        ctx.console.print(f"[cyan]{index}[/] {style}")
    choice = ask(ctx.console, "Style number: ")
    if choice.isdigit() and 1 <= int(choice) <= len(STYLES):
        ctx.state.settings["style"] = STYLES[int(choice) - 1]
        save_settings(ctx.state.settings)
        ctx.console.print(f"[green]Style set to {ctx.state.settings['style']}.[/]")
        return
    if choice.lower() in STYLES:
        ctx.state.settings["style"] = choice.lower()
        save_settings(ctx.state.settings)
        ctx.console.print(f"[green]Style set to {ctx.state.settings['style']}.[/]")
        return
    ctx.console.print("[yellow]No change.[/]")


def _set_temperature(ctx: AppContext) -> None:
    raw = ask(ctx.console, "Temperature from 0 to 2: ")
    if not raw:
        ctx.console.print("[dim]No change.[/]")
        return
    try:
        value = float(raw)
    except ValueError:
        ctx.console.print("[yellow]Enter a number, for example 0.7.[/]")
        return
    if not 0 <= value <= 2:
        ctx.console.print("[yellow]Temperature must be between 0 and 2.[/]")
        return
    ctx.state.settings["temperature"] = value
    save_settings(ctx.state.settings)
    ctx.console.print(f"[green]Temperature set to {value}.[/]")


def _set_memory(ctx: AppContext) -> None:
    current = "on" if ctx.state.settings.get("memory_enabled", True) else "off"
    choice = ask(ctx.console, f"Memory is {current}. Turn it on? [dim](y/n)[/] ").lower()
    if choice in {"y", "yes", "on"}:
        ctx.state.settings["memory_enabled"] = True
    elif choice in {"n", "no", "off"}:
        ctx.state.settings["memory_enabled"] = False
    else:
        ctx.console.print("[dim]No change.[/]")
        return
    save_settings(ctx.state.settings)
    state = "on" if ctx.state.settings["memory_enabled"] else "off"
    ctx.console.print(f"[green]Memory is {state}.[/]")


def _set_base_url(ctx: AppContext) -> None:
    ctx.console.print("[dim]Press Enter to clear an override and use the provider default.[/]")
    url = ask(ctx.console, "Base URL: ")
    ctx.state.settings["base_url"] = url.strip()
    save_settings(ctx.state.settings)
    shown = resolved_base_url(ctx.state.settings) or "(not set)"
    ctx.console.print(f"[green]Base URL is {shown}.[/]")
