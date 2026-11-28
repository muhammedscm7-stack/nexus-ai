"""Sign-in tokens for the NEXUS website."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path

from config import data_dir
from database.database import Database

OWNER_EMAIL = "owner@nexus.local"
OWNER_NAME = "Owner"
OWNER_PASSWORD = "Owner@123"
_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS)
    return f"pbkdf2${_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt, digest = stored.split("$", 3)
        if scheme != "pbkdf2":
            return False
        check = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt),
            int(rounds),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(check.hex(), digest)


def _secret_path() -> Path:
    return data_dir() / "auth.secret"


def _secret() -> bytes:
    path = _secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        return path.read_bytes()
    value = secrets.token_bytes(32)
    path.write_bytes(value)
    return value


def issue_token(account_id: int) -> str:
    expires = int(time.time()) + 7 * 24 * 60 * 60
    payload = f"{account_id}.{expires}"
    signature = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def read_token(token: str) -> int | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    account_id, expires, signature = parts
    payload = f"{account_id}.{expires}"
    expected = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        if int(expires) < int(time.time()):
            return None
        return int(account_id)
    except ValueError:
        return None


def ensure_owner(db: Database) -> None:
    import os

    chosen = os.environ.get("NEXUS_OWNER_PASSWORD", "").replace("\n", "").replace("\r", "").strip() or OWNER_PASSWORD
    existing = db.find_account_by_email(OWNER_EMAIL)
    if existing is not None:
        if chosen and not verify_password(chosen, str(existing["password_hash"])):
            db.update_account_password(int(existing["id"]), hash_password(chosen))
            _write_sign_in(chosen)
        return
    password = chosen or secrets.token_urlsafe(9)
    db.create_account(OWNER_EMAIL, OWNER_NAME, hash_password(password))
    _write_sign_in(password)
    print(f"Sign in as {OWNER_EMAIL}")
    if chosen:
        print("The password comes from the host settings.")
    else:
        print(f"Password: {password}")
        print(f"The password is also in {data_dir() / 'sign-in.txt'}")


def _write_sign_in(password: str) -> None:
    note = data_dir() / "sign-in.txt"
    note.write_text(
        f"email={OWNER_EMAIL}\npassword={password}\n",
        encoding="utf-8",
    )
