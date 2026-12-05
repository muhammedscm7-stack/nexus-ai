"""Safe file helpers. Callers must confirm overwrites and deletes."""

from __future__ import annotations

import difflib
import os
from pathlib import Path

from config import data_dir

SENSITIVE_NAMES = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "credentials.json",
    "secrets.json",
    "service-account.json",
}
SENSITIVE_SUFFIXES = {".pem", ".p12", ".pfx", ".kdbx", ".key"}


class SafetyError(Exception):
    """A file action was refused to protect the user or the system."""


def protected_roots() -> list[Path]:
    roots: list[Path] = []
    for name in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        raw = os.environ.get(name)
        if raw:
            roots.append(Path(raw))
    for raw in (r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData"):
        roots.append(Path(raw))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def is_protected(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return True
    anchor = Path(resolved.anchor)
    if resolved == anchor or resolved.parent == anchor:
        return True
    for root in protected_roots():
        try:
            resolved.relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def is_sensitive(path: Path) -> bool:
    name = path.name.lower()
    if name in SENSITIVE_NAMES or name.startswith(".env"):
        return True
    return path.suffix.lower() in SENSITIVE_SUFFIXES


def is_internal_data(path: Path) -> bool:
    try:
        path.resolve().relative_to(data_dir().resolve())
        return True
    except (ValueError, OSError):
        return False


def write_roots(workspace: Path) -> list[Path]:
    """Folders the agent may create, edit, delete, or serve."""
    from config import made_dir, projects_dir

    roots: list[Path] = []
    for folder in (workspace, projects_dir(), made_dir()):
        try:
            resolved = folder.resolve()
        except OSError:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return roots


def in_write_sandbox(path: Path, workspace: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in write_roots(workspace):
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def is_app_source(path: Path) -> bool:
    """True for the NEXUS program itself. Built pages under made/ stay writable."""
    from config import ROOT, made_dir

    try:
        resolved = path.resolve()
    except OSError:
        return True
    try:
        resolved.relative_to(ROOT.resolve())
    except ValueError:
        return False
    for allowed in (made_dir(),):
        try:
            resolved.relative_to(allowed.resolve())
            return False
        except ValueError:
            continue
    from config import projects_dir

    try:
        resolved.relative_to(projects_dir().resolve())
        return False
    except (OSError, ValueError):
        return True


def resolve_user_path(raw: str, workspace: Path) -> Path:
    cleaned = raw.strip().strip('"').strip("'")
    if not cleaned:
        raise SafetyError("A file path is required.")
    path = Path(cleaned)
    if not path.is_absolute():
        path = workspace / path
    try:
        return path.resolve()
    except OSError as exc:
        raise SafetyError(f"Could not understand that path: {exc}") from exc


def ensure_not_sensitive(path: Path) -> None:
    if is_sensitive(path):
        raise SafetyError(
            f"Refusing to touch {path.name}. Credential files and .env stay closed."
        )
    if is_internal_data(path):
        raise SafetyError("Refusing to touch NEXUS data files. Use /settings or /memory instead.")
    if is_protected(path):
        raise SafetyError("That path is in a protected system location.")


def read_text(path: Path, limit: int = 60_000, *, allow_truncate: bool = True) -> str:
    ensure_not_sensitive(path)
    if not path.exists():
        raise SafetyError("File not found.")
    if path.is_dir():
        raise SafetyError("That path is a folder. List it instead of reading it as a file.")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise SafetyError(f"Could not read that file: {exc}") from exc
    if size > 1_000_000:
        raise SafetyError("That file is larger than 1 MB, so NEXUS will not read it.")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SafetyError(f"Could not read that file: {exc}") from exc
    if "\x00" in text[:4000]:
        raise SafetyError("That file looks binary. NEXUS reads text files.")
    if len(text) > limit:
        if not allow_truncate:
            raise SafetyError("That file is too long to change safely in one edit.")
        return text[:limit] + "\n\n[Truncated. The file is longer than the read limit.]"
    return text


def preview_text(content: str, lines: int = 18) -> str:
    chunk = content.splitlines()
    shown = "\n".join(chunk[:lines])
    if len(chunk) > lines:
        shown += "\n…"
    if len(shown) > 1600:
        shown = shown[:1600] + "\n…"
    return shown or "(empty file)"


def write_text(path: Path, content: str) -> None:
    ensure_not_sensitive(path)
    if path.exists() and path.is_dir():
        raise SafetyError("That path is a folder, not a file.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise SafetyError(f"Could not write that file: {exc}") from exc


def create_folder(path: Path) -> str:
    ensure_not_sensitive(path)
    if path.exists() and not path.is_dir():
        raise SafetyError("A file already exists at that path.")
    if path.exists():
        return f"Folder already exists: {path}"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SafetyError(f"Could not create that folder: {exc}") from exc
    return f"Created folder: {path}"


def list_dir(path: Path, limit: int = 200) -> str:
    ensure_not_sensitive(path)
    if is_protected(path):
        raise SafetyError("That folder is in a protected system location.")
    if not path.exists():
        raise SafetyError("Folder not found.")
    if not path.is_dir():
        raise SafetyError("That path is a file. Read it instead of listing it.")
    lines: list[str] = []
    try:
        children = sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    except OSError as exc:
        raise SafetyError(f"Could not list that folder: {exc}") from exc
    for child in children:
        if is_sensitive(child):
            continue
        if len(lines) >= limit:
            lines.append(f"… {len(children) - limit} more")
            break
        kind = "dir " if child.is_dir() else "file"
        lines.append(f"{kind}  {child.name}")
    return "\n".join(lines) if lines else "(empty)"


def delete_path(path: Path) -> str:
    ensure_not_sensitive(path)
    if not path.exists():
        raise SafetyError("Nothing exists at that path.")
    try:
        if path.is_dir():
            if any(path.iterdir()):
                raise SafetyError(
                    "That folder is not empty. NEXUS will not delete a folder that still has files in it."
                )
            path.rmdir()
            return f"Removed empty folder: {path}"
        path.unlink()
        return f"Deleted file: {path}"
    except SafetyError:
        raise
    except OSError as exc:
        raise SafetyError(f"Could not delete that path: {exc}") from exc


def unified_diff(path: Path, before: str, after: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=str(path),
        tofile=str(path),
        lineterm="",
        n=2,
    )
    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:4000] + "\n…"
    return text or "(no changes)"


def replace_once(original: str, old: str, new: str) -> str:
    if not old:
        raise SafetyError("The text to replace is empty.")
    count = original.count(old)
    if count == 0:
        raise SafetyError("That text was not found in the file.")
    if count > 1:
        raise SafetyError("That text appears more than once. Include more surrounding lines so the edit is unique.")
    return original.replace(old, new, 1)
