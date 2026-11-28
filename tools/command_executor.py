"""Run a single approved shell command and refuse destructive ones."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from tools.file_manager import SafetyError, is_protected, resolve_user_path

DENY_RULES: list[tuple[str, str]] = [
    (r"(?i)\bformat(?:-volume)?\s+[a-z]:", "Formatting a drive is blocked."),
    (r"(?i)\b(diskpart|clear-disk|mkfs(\.\w+)?)\b", "Disk tools are blocked."),
    (r"(?i)\bcipher\s+/w\b", "Disk wiping is blocked."),
    (r"(?i)\b(shutdown|restart-computer|stop-computer)\b", "Power commands are blocked."),
    (r"(?i)\breg\s+delete\b", "Registry deletion is blocked."),
    (r"(?i)\b(del|erase)\b[^\n]*\s/[sq]", "Recursive or quiet deletes are blocked."),
    (r"(?i)\b(rd|rmdir)\b[^\n]*\s/s\b", "Recursive directory deletion is blocked."),
    (r"(?i)\brm\s+-[^\n]*r", "Recursive rm is blocked."),
    (r"(?i)remove-item[^\n]*-recurse", "Recursive Remove-Item is blocked."),
    (r"(?i)invoke-expression|\biex\s*\(", "Invoke-Expression is blocked."),
    (r"(?i)powershell[^\n]*-enc(?:odedcommand)?", "Encoded PowerShell is blocked."),
    (r"(?i)\|\s*(powershell|pwsh|cmd|bash)\b", "Piping a command into a shell is blocked."),
    (r"(?i)(curl|wget|iwr|invoke-webrequest)[^\n]*\|\s*(iex|powershell|pwsh)", "Download-and-execute is blocked."),
    (r"(?i)\b(OPENAI_API_KEY|NEXUS_API_KEY|GROQ_API_KEY|OPENROUTER_API_KEY|ANTHROPIC_API_KEY)\b", "Commands that mention API keys are blocked."),
    (r"(?i)(^|[\\/\s])\.env(\s|$)", "Commands that touch .env are blocked."),
    (r"(?i)%(systemroot|windir)%|\$env:(systemroot|windir)", "Commands that target the Windows directory are blocked."),
]


def assess_command(command: str) -> tuple[bool, str]:
    """Return whether a command may be offered for approval."""
    cleaned = command.strip()
    if not cleaned:
        return False, "The command is empty."
    if len(cleaned) > 1000:
        return False, "The command is too long."
    if "\n" in cleaned or "\r" in cleaned:
        return False, "Commands must be a single line."
    for pattern, reason in DENY_RULES:
        if re.search(pattern, cleaned):
            return False, reason
    if _mentions_protected_path(cleaned):
        return False, "Commands that target a protected system path are blocked."
    return True, ""


def _mentions_protected_path(command: str) -> bool:
    for match in re.finditer(r"[A-Za-z]:\\[^\"'\r\n]*", command):
        raw = match.group(0).strip().rstrip("\\").rstrip(".,);")
        if not raw:
            continue
        try:
            if is_protected(Path(raw)):
                return True
        except OSError:
            return True
    return False


def resolve_cwd(raw: str | None, workspace: Path) -> Path:
    if not raw or not str(raw).strip():
        return workspace
    path = resolve_user_path(str(raw), workspace)
    if is_protected(path):
        raise SafetyError("That working directory is protected.")
    if not path.exists() or not path.is_dir():
        raise SafetyError("The working directory does not exist.")
    return path


def execute_command(command: str, cwd: Path, timeout: int = 45) -> str:
    """Run a command that has already been assessed and approved."""
    allowed, reason = assess_command(command)
    if not allowed:
        return f"Refused to run this command. {reason}"
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return f"The command timed out after {timeout} seconds and was stopped."
    except OSError as exc:
        return f"The command could not start: {exc}"

    stdout = (completed.stdout or "").strip()
    stderr = (completed.stderr or "").strip()
    parts = [f"Exit code: {completed.returncode}"]
    if stdout:
        parts.append("stdout:\n" + stdout[:12000])
    if stderr:
        parts.append("stderr:\n" + stderr[:4000])
    if not stdout and not stderr:
        parts.append("No output.")
    return "\n\n".join(parts)
