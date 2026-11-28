"""SQLite storage for sessions, messages, and approved memories."""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path


def _locked(method):
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapped


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._create()

    def _create(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                saved INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
            CREATE INDEX IF NOT EXISTS idx_memories_key ON memories(key);

            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self.conn.execute("DROP TABLE IF EXISTS token_account")
        self.conn.commit()

    @_locked
    def close(self) -> None:
        self.conn.close()

    @_locked
    def create_session(self, title: str = "New conversation") -> int:
        stamp = _now()
        cursor = self.conn.execute(
            "INSERT INTO sessions (title, created_at, updated_at, saved) VALUES (?, ?, ?, 0)",
            (title.strip() or "New conversation", stamp, stamp),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    @_locked
    def get_session(self, session_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    @_locked
    def rename_session(self, session_id: int, title: str) -> None:
        clean = " ".join(title.split())[:80] or "New conversation"
        self.conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (clean, _now(), session_id),
        )
        self.conn.commit()

    @_locked
    def touch_session(self, session_id: int) -> None:
        self.conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            (_now(), session_id),
        )
        self.conn.commit()

    @_locked
    def mark_saved(self, session_id: int) -> None:
        self.conn.execute(
            "UPDATE sessions SET saved = 1, updated_at = ? WHERE id = ?",
            (_now(), session_id),
        )
        self.conn.commit()

    @_locked
    def list_sessions(self) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT
                s.id,
                s.title,
                s.created_at,
                s.updated_at,
                s.saved,
                (
                    SELECT COUNT(*)
                    FROM messages m
                    WHERE m.session_id = s.id
                      AND m.role IN ('user', 'assistant')
                ) AS message_count
            FROM sessions s
            ORDER BY s.updated_at DESC, s.id DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]

    @_locked
    def delete_session(self, session_id: int) -> None:
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        self.conn.commit()

    @_locked
    def add_message(self, session_id: int, role: str, content: str) -> int:
        cursor = self.conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, _now()),
        )
        self.conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            (_now(), session_id),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    @_locked
    def get_messages(self, session_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, session_id, role, content, created_at FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @_locked
    def search_messages(self, query: str, exclude_session: int | None, limit: int = 3) -> list[dict]:
        words = []
        seen: set[str] = set()
        for word in re.findall(r"[A-Za-z0-9_]{4,}", query.lower()):
            if word not in seen:
                seen.add(word)
                words.append(word)
            if len(words) == 5:
                break
        if not words:
            return []
        clauses = " OR ".join("LOWER(m.content) LIKE ?" for _ in words)
        params: list[object] = [f"%{word}%" for word in words]
        session_clause = ""
        if exclude_session is not None:
            session_clause = "AND m.session_id != ?"
            params.insert(0, exclude_session)
        params.append(limit)
        rows = self.conn.execute(
            f"""
            SELECT m.session_id, m.role, m.content, m.created_at, s.title
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE m.role = 'user'
              {session_clause}
              AND ({clauses})
            ORDER BY m.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    @_locked
    def add_memory(self, key: str, value: str) -> int:
        stamp = _now()
        cursor = self.conn.execute(
            "INSERT INTO memories (key, value, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (key, value, stamp, stamp),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    @_locked
    def update_memory(self, memory_id: int, value: str) -> None:
        self.conn.execute(
            "UPDATE memories SET value = ?, updated_at = ? WHERE id = ?",
            (value, _now(), memory_id),
        )
        self.conn.commit()

    @_locked
    def find_memory_key(self, key: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM memories WHERE LOWER(key) = LOWER(?) ORDER BY id DESC LIMIT 1",
            (key.strip(),),
        ).fetchone()
        return dict(row) if row else None

    @_locked
    def list_memories(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, key, value, created_at, updated_at FROM memories ORDER BY id DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    @_locked
    def delete_memory(self, memory_id: int) -> bool:
        cursor = self.conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    @_locked
    def count_accounts(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS total FROM accounts").fetchone()
        return int(row["total"])

    @_locked
    def create_account(self, email: str, name: str, password_hash: str) -> int:
        cursor = self.conn.execute(
            "INSERT INTO accounts (email, name, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (email.strip().lower(), name.strip(), password_hash, _now()),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    @_locked
    def update_account_password(self, account_id: int, password_hash: str) -> None:
        self.conn.execute(
            "UPDATE accounts SET password_hash = ? WHERE id = ?",
            (password_hash, account_id),
        )
        self.conn.commit()

    @_locked
    def find_account_by_email(self, email: str) -> dict | None:
        row = self.conn.execute(
            "SELECT id, email, name, password_hash, created_at FROM accounts WHERE email = ?",
            (email.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None

    @_locked
    def find_account(self, account_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT id, email, name, created_at FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        return dict(row) if row else None
