"""Folders and files the editor is allowed to open."""

from __future__ import annotations

from pathlib import Path

from tools.computer_view import known_places
from tools.file_manager import SafetyError, ensure_not_sensitive, is_protected, is_sensitive, read_text, resolve_user_path, write_text

_SKIP = {".git", ".venv", "node_modules", "__pycache__", "dist"}


def editor_roots(project: Path | None = None) -> list[dict[str, str]]:
    project = (project or Path.cwd()).resolve()
    roots = [{"name": "Project", "path": str(project)}]
    for label, path in known_places():
        roots.append({"name": label, "path": str(path)})
    return roots


def list_folder(raw: str, workspace: Path) -> dict:
    path = resolve_user_path(raw, workspace)
    ensure_not_sensitive(path)
    if is_protected(path):
        raise SafetyError("That folder is in a protected system location.")
    if not path.exists() or not path.is_dir():
        raise SafetyError("Folder not found.")
    entries: list[dict[str, object]] = []
    try:
        children = sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    except OSError as exc:
        raise SafetyError(f"Could not list that folder: {exc}") from exc
    for child in children:
        if child.name in _SKIP or child.name.startswith(".") or is_sensitive(child):
            continue
        entries.append({"name": child.name, "path": str(child), "dir": child.is_dir()})
        if len(entries) >= 200:
            break
    return {"path": str(path), "entries": entries}


def read_editor_file(raw: str, workspace: Path) -> dict:
    path = resolve_user_path(raw, workspace)
    text = read_text(path, limit=200_000)
    return {"path": str(path), "name": path.name, "content": text}


def save_editor_file(raw: str, content: str, workspace: Path) -> dict:
    path = resolve_user_path(raw, workspace)
    if len(content) > 200_000:
        raise SafetyError("That file is too large to save from the editor.")
    write_text(path, content)
    return {"path": str(path), "saved": True}
