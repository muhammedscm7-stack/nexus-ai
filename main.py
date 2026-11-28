"""Launch NEXUS AI in the terminal."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _configured_python(root: Path) -> Path | None:
    """Return NEXUS_PYTHON from the environment or .env when that file exists."""
    value = os.environ.get("NEXUS_PYTHON", "").strip().strip('"')
    if not value:
        env_file = root / ".env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                name, raw = stripped.split("=", 1)
                if name.strip() == "NEXUS_PYTHON":
                    value = raw.strip().strip('"')
                    break
    if not value:
        return None
    path = Path(value)
    return path if path.is_file() else None


def _venv_python(root: Path) -> Path | None:
    """Return the project interpreter only when its base Python still exists."""
    if os.name == "nt":
        candidate = root / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = root / ".venv" / "bin" / "python"
    config = root / ".venv" / "pyvenv.cfg"
    if not candidate.is_file() or not config.is_file():
        return None
    home = ""
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("home ="):
            home = line.split("=", 1)[1].strip()
            break
    if home and not Path(home).exists():
        return None
    return candidate


def _relaunch_with_project_python() -> None:
    """Switch interpreters when the opened Python does not have NEXUS packages."""
    root = Path(__file__).resolve().parent
    try:
        import dotenv  # noqa: F401
        import httpx  # noqa: F401
        import rich  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    script = str(root / "main.py")
    for candidate in (_venv_python(root), _configured_python(root)):
        if candidate is None:
            continue
        try:
            if Path(sys.executable).resolve() == candidate.resolve():
                continue
        except OSError:
            continue
        completed = subprocess.run([str(candidate), script, *sys.argv[1:]])
        raise SystemExit(completed.returncode)

    print("NEXUS AI could not find a Python install with its packages.")
    print("Set NEXUS_PYTHON in .env to the full path of python.exe, then run Start NEXUS.bat.")
    raise SystemExit(1)


_relaunch_with_project_python()

import argparse

from config import APP_NAME, VERSION
from terminal.interface import NexusApp


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 10):
        print("NEXUS AI needs Python 3.10 or newer.")
        return 1
    parser = argparse.ArgumentParser(prog="nexus", description="NEXUS AI terminal assistant")
    parser.add_argument("--no-anim", action="store_true", help="Skip the startup animation")
    parser.add_argument("--version", action="store_true", help="Print the version and exit")
    parser.add_argument("--web", action="store_true", help="Open NEXUS in the browser on this computer")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {VERSION}")
        return 0
    if args.web:
        from web.server import main as web_main

        return web_main()
    NexusApp(animate=not args.no_anim).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
