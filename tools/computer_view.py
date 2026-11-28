"""A short look at the signed-in user's own folders."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from tools.file_manager import SafetyError, is_protected, is_sensitive, list_dir, read_text

_COMPUTER = re.compile(
    r"\b(laptop|computer|pc|desktop|documents|downloads|my files|my folders)\b",
    re.IGNORECASE,
)
_PLACE_ORDER = ("Desktop", "Documents", "Downloads")


def known_places(home: Path | None = None) -> list[tuple[str, Path]]:
    home = home or Path.home()
    found: list[tuple[str, Path]] = []
    for label in _PLACE_ORDER:
        options = [home / label, home / "OneDrive" / label]
        existing = [path for path in options if path.is_dir() and not is_protected(path)]
        if not existing:
            continue
        found.append((label, max(existing, key=_child_count)))
    return found


_MINE = re.compile(r"\b(my|on my|in my|show me|list|look at|going on)\b", re.IGNORECASE)
_DEFINITION = re.compile(r"\b(what is|what's|whats|define|explain)\b", re.IGNORECASE)


def answer_about_computer(text: str, home: Path | None = None) -> str | None:
    if not _COMPUTER.search(text):
        return None
    if _DEFINITION.search(text) and not _MINE.search(text):
        return None
    home = (home or Path.home()).resolve()
    places = known_places(home)
    named = _file_they_named(text, home, places)
    if named is not None:
        return _read_user_file(named)
    for label, path in places:
        if re.search(rf"\b{label}\b", text, re.IGNORECASE):
            return _place_report(label, path)
    return glance(home, places)


def glance(home: Path | None = None, places: list[tuple[str, Path]] | None = None) -> str:
    home = (home or Path.home()).resolve()
    places = known_places(home) if places is None else places
    lines = [f"User folder: {home}", ""]
    if not places:
        lines.append("Desktop, Documents, and Downloads were not found in that user folder.")
        return "\n".join(lines)
    for label, path in places:
        lines.append(_place_report(label, path))
        lines.append("")
    lines.append(_recent_report([path for _label, path in places]))
    return "\n".join(lines).strip()


def _place_report(label: str, path: Path) -> str:
    try:
        listing = list_dir(path, limit=40)
    except SafetyError as exc:
        listing = str(exc)
    return f"{label}\n{path}\n{listing}"


def _read_user_file(path: Path) -> str:
    try:
        body = read_text(path, limit=8_000)
    except SafetyError as exc:
        return str(exc)
    return f"{path}\n\n{body}"


def _file_they_named(text: str, home: Path, places: list[tuple[str, Path]]) -> Path | None:
    if not re.search(r"\b(read|open|show)\b", text, re.IGNORECASE):
        return None
    quoted = re.findall(r"['\"]([^'\"]+)['\"]", text)
    raw_paths = re.findall(r"[A-Za-z]:\\[^\r\n]+", text)
    names = re.findall(r"[\w.-]+\.[A-Za-z0-9]{1,8}", text)
    candidates = quoted + [item.strip().strip("`") for item in raw_paths] + names
    for raw in candidates:
        path = _resolve_under_home(raw, home, places)
        if path is not None and path.is_file():
            return path
    return None


def _resolve_under_home(raw: str, home: Path, places: list[tuple[str, Path]]) -> Path | None:
    cleaned = raw.strip().strip('"').strip("'")
    if not cleaned or cleaned.lower() in {"desktop", "documents", "downloads", "my files", "my folders"}:
        return None
    path = Path(cleaned)
    if not path.is_absolute():
        for _label, place in places:
            candidate = place / cleaned
            if candidate.exists():
                path = candidate
                break
        else:
            path = home / cleaned
    try:
        resolved = path.resolve()
    except OSError:
        return None
    try:
        resolved.relative_to(home)
    except ValueError:
        return None
    if is_protected(resolved) or is_sensitive(resolved):
        return None
    return resolved


def _recent_report(places: list[Path], limit: int = 12) -> str:
    found: list[tuple[float, Path]] = []
    for place in places:
        found.extend(_recent_in(place))
    found.sort(key=lambda item: item[0], reverse=True)
    lines = ["Recently changed"]
    if not found:
        lines.append("(no files found)")
        return "\n".join(lines)
    for stamp, path in found[:limit]:
        when = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
        lines.append(f"{when}  {path}")
    return "\n".join(lines)


def _recent_in(place: Path, max_files: int = 400) -> list[tuple[float, Path]]:
    found: list[tuple[float, Path]] = []
    for dirpath, dirnames, filenames in os.walk(place):
        current = Path(dirpath)
        depth = len(current.relative_to(place).parts)
        if depth >= 2:
            dirnames[:] = []
        dirnames[:] = [name for name in dirnames if not name.startswith(".") and name.lower() not in {"node_modules", "__pycache__"}]
        for name in filenames:
            path = current / name
            if is_sensitive(path) or is_protected(path):
                continue
            try:
                found.append((path.stat().st_mtime, path))
            except OSError:
                continue
            if len(found) >= max_files:
                return found
    return found


def _child_count(path: Path) -> int:
    try:
        return sum(1 for _ in path.iterdir())
    except OSError:
        return 0
