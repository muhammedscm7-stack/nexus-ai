"""Configuration, provider registry, and secret handling for NEXUS AI."""

from __future__ import annotations

import json
import os
import re
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

APP_NAME = "NEXUS AI"
VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent
STYLES = ("concise", "balanced", "detailed", "tutor")

DEFAULT_SETTINGS = {
    "provider": "nexus",
    "model": "nexus-local",
    "base_url": "",
    "temperature": 0.7,
    "style": "balanced",
    "memory_enabled": True,
    "last_session_id": None,
}


def app_home() -> Path:
    override = os.environ.get("NEXUS_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return ROOT


def data_dir() -> Path:
    return app_home() / "data"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def database_path() -> Path:
    return data_dir() / "nexus.db"


def saved_dir() -> Path:
    return app_home() / "saved"


def made_dir() -> Path:
    """Pages NEXUS builds and serves in the browser."""
    folder = app_home() / "made"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def projects_dir() -> Path:
    """Folder where NEXUS saves programs it builds or edits."""
    home = Path.home()
    folder = app_home() / "projects"
    for desktop in (home / "Desktop", home / "OneDrive" / "Desktop"):
        if desktop.is_dir():
            folder = desktop / "NEXUS"
            break
    else:
        try:
            folder.resolve().relative_to(ROOT.resolve())
            folder = home / "nexus-projects"
        except (OSError, ValueError):
            pass
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def env_path() -> Path:
    override = os.environ.get("NEXUS_ENV_FILE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return ROOT / ".env"


@dataclass(frozen=True)
class ProviderSpec:
    """An AI backend. Register a new spec to add an OpenAI-compatible provider."""

    id: str
    label: str
    base_url: str
    default_model: str
    key_env: str | None
    requires_key: bool
    extra_headers: dict[str, str] = field(default_factory=dict)


CLOUD_MODELS = ("qwen/qwen3.8-27b",)


def cloud_model_name(settings: dict) -> str:
    """The cloud model used for answers. The key stays in the environment."""
    chosen = str(settings.get("cloud_model") or "").strip()
    if chosen in CLOUD_MODELS:
        return chosen
    return CLOUD_MODELS[0]


PROVIDERS: dict[str, ProviderSpec] = {
    "nexus": ProviderSpec(
        id="nexus",
        label="Nexus",
        base_url="",
        default_model="nexus-local",
        key_env=None,
        requires_key=False,
    ),
    "openai": ProviderSpec(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        key_env="OPENAI_API_KEY",
        requires_key=True,
    ),
    "groq": ProviderSpec(
        id="groq",
        label="Groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="openai/gpt-oss-20b",
        key_env="GROQ_API_KEY",
        requires_key=True,
    ),
    "openrouter": ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="openai/gpt-4o-mini",
        key_env="OPENROUTER_API_KEY",
        requires_key=True,
        extra_headers={
            "HTTP-Referer": "http://localhost/nexus-ai",
            "X-Title": "NEXUS AI",
        },
    ),
    "ollama": ProviderSpec(
        id="ollama",
        label="Ollama",
        base_url="http://127.0.0.1:11434/v1",
        default_model="llama3.2",
        key_env=None,
        requires_key=False,
    ),
    "custom": ProviderSpec(
        id="custom",
        label="Custom",
        base_url="",
        default_model="gpt-4o-mini",
        key_env="NEXUS_API_KEY",
        requires_key=False,
    ),
}


def register_provider(spec: ProviderSpec) -> None:
    """Add a provider without changing the chat loop."""
    PROVIDERS[spec.id] = spec


def reload_env() -> None:
    path = env_path()
    if path.exists():
        load_dotenv(path, override=False)


def _clamp_temperature(value: object) -> float:
    try:
        temperature = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        temperature = 0.7
    return max(0.0, min(2.0, temperature))


def _clean_model(value: object) -> str:
    return " ".join(str(value or "").split())[:120]


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> dict:
    """Load saved preferences. The API key is intentionally not part of this file."""
    reload_env()
    settings = dict(DEFAULT_SETTINGS)
    path = settings_path()
    stored: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            stored = loaded
            for key in DEFAULT_SETTINGS:
                if key in stored:
                    settings[key] = stored[key]
    else:
        provider = os.environ.get("NEXUS_PROVIDER", "").strip().lower()
        if provider in PROVIDERS:
            settings["provider"] = provider
        model = _clean_model(os.environ.get("NEXUS_MODEL", ""))
        if model:
            settings["model"] = model
        base_url = os.environ.get("NEXUS_BASE_URL", "").strip()
        if base_url:
            settings["base_url"] = base_url
        if os.environ.get("NEXUS_TEMPERATURE", "").strip():
            settings["temperature"] = _clamp_temperature(os.environ["NEXUS_TEMPERATURE"])
        style = os.environ.get("NEXUS_STYLE", "").strip().lower()
        if style in STYLES:
            settings["style"] = style
        if os.environ.get("NEXUS_MEMORY", "").strip():
            settings["memory_enabled"] = _env_flag("NEXUS_MEMORY", True)

    provider = str(settings.get("provider") or "openai").strip().lower()
    settings["provider"] = provider if provider in PROVIDERS else "nexus"
    settings["temperature"] = _clamp_temperature(settings.get("temperature", 0.7))
    style = str(settings.get("style") or "balanced").strip().lower()
    settings["style"] = style if style in STYLES else "balanced"
    settings["memory_enabled"] = bool(settings.get("memory_enabled", True))
    settings["base_url"] = str(settings.get("base_url") or "").strip()
    model = _clean_model(settings.get("model"))
    settings["model"] = model or PROVIDERS[settings["provider"]].default_model
    settings["last_session_id"] = _optional_int(settings.get("last_session_id"))
    return settings


def save_settings(settings: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {key: settings.get(key, DEFAULT_SETTINGS[key]) for key in DEFAULT_SETTINGS}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def provider_spec(settings: dict) -> ProviderSpec:
    provider_id = str(settings.get("provider") or "openai").lower()
    return PROVIDERS.get(provider_id, PROVIDERS["openai"])


def resolved_base_url(settings: dict) -> str:
    custom = str(settings.get("base_url") or "").strip()
    if custom:
        return custom.rstrip("/")
    if settings.get("provider") == "custom":
        return os.environ.get("NEXUS_BASE_URL", "").strip().rstrip("/")
    return provider_spec(settings).base_url.rstrip("/")


def _dotenv_value(key: str) -> str:
    path = env_path()
    if not path.exists():
        return ""
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=\s*(.*)$")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = pattern.match(line)
        if match:
            return match.group(1).strip().strip('"').strip("'")
    return ""


def brain_config() -> dict[str, str]:
    """One primary model. A cloud endpoint wins. A local OpenAI-compatible URL is the fallback."""
    key = (_dotenv_value("NEXUS_API_KEY") or os.environ.get("NEXUS_API_KEY", "").strip())
    if not key:
        key = (_dotenv_value("GROQ_API_KEY") or os.environ.get("GROQ_API_KEY", "").strip())
    cloud_url = (_dotenv_value("NEXUS_BASE_URL") or os.environ.get("NEXUS_BASE_URL", "")).strip().rstrip("/")
    local_url = (_dotenv_value("NEXUS_LOCAL_BASE_URL") or os.environ.get("NEXUS_LOCAL_BASE_URL", "")).strip().rstrip("/")
    model = (_dotenv_value("NEXUS_MODEL") or os.environ.get("NEXUS_MODEL", "")).strip()
    if cloud_url or key:
        if not model:
            model = cloud_model_name(load_settings())
        return {
            "base_url": cloud_url or "https://api.groq.com/openai/v1",
            "model": model,
            "key": key,
            "kind": "cloud",
        }
    if local_url:
        local_model = (_dotenv_value("NEXUS_LOCAL_MODEL") or os.environ.get("NEXUS_LOCAL_MODEL", "")).strip()
        return {
            "base_url": local_url,
            "model": local_model or "llama3.2",
            "key": "",
            "kind": "local",
        }
    return {"base_url": "", "model": "", "key": "", "kind": ""}


def log_action(tool: str, detail: str) -> None:
    """Append one redacted line about a tool. Failures to log do not stop the tool."""
    try:
        folder = data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        line = f"{datetime.now().isoformat(timespec='seconds')} {tool} {redact(detail)[:300]}\n"
        with (folder / "agent.log").open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        return


def get_api_key(settings: dict) -> str:
    """Read the key from .env or the process environment. Never from settings.json."""
    generic = _dotenv_value("NEXUS_API_KEY") or os.environ.get("NEXUS_API_KEY", "").strip()
    if generic:
        return generic
    spec = provider_spec(settings)
    if not spec.key_env:
        return ""
    return _dotenv_value(spec.key_env) or os.environ.get(spec.key_env, "").strip()


def update_env_key(key: str, value: str, path: Path | None = None) -> None:
    """Store one secret in the .env file. The value is never logged."""
    target = path or env_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    existing: list[str] = []
    if target.exists():
        existing = target.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    clean = value.replace("\n", "").replace("\r", "")
    output: list[str] = []
    replaced = False
    for line in existing:
        if pattern.match(line):
            output.append(f"{key}={clean}")
            replaced = True
        else:
            output.append(line)
    if not replaced:
        if output and output[-1].strip():
            output.append("")
        output.append(f"{key}={clean}")
    target.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    os.environ[key] = clean


def mask_status(value: str) -> str:
    if not value:
        return "not set"
    return f"set ({len(value)} characters)"


SECRET_RE = re.compile(
    r"(?i)(?:"
    r"\b((?:api[_-]?key|access[_-]?token|secret[_-]?key|password))\b\s*[=:]\s*['\"]?[^\s'\"]{4,}"
    r"|\b(OPENAI_API_KEY|NEXUS_API_KEY|GROQ_API_KEY|OPENROUTER_API_KEY|ANTHROPIC_API_KEY|AWS_SECRET_ACCESS_KEY)\s*=\s*\S+"
    r"|authorization\s*[:=]\s*bearer\s+\S+"
    r"|sk-proj-[a-z0-9_\-]{12,}"
    r"|sk-[a-z0-9_\-]{16,}"
    r"|gsk_[a-z0-9]{12,}"
    r"|ghp_[a-z0-9]{12,}"
    r"|github_pat_[a-z0-9_]{12,}"
    r"|xox[baprs]-[a-z0-9\-]{12,}"
    r"|akia[0-9a-z]{16}"
    r")"
)


_PHOTO_MARK = re.compile(
    r"(\[\[nexus-photo:data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+\]\])"
)


def redact(text: str) -> str:
    if not text:
        return ""
    parts = _PHOTO_MARK.split(text)
    cleaned: list[str] = []
    for index, part in enumerate(parts):
        cleaned.append(part if index % 2 else SECRET_RE.sub("[REDACTED]", part))
    return "".join(cleaned)


def log_exception(exc: BaseException) -> None:
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    trace = redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    with (directory / "nexus.log").open("a", encoding="utf-8") as handle:
        handle.write(f"\n[{stamp}]\n{trace}\n")
