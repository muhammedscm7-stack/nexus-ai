"""Approved long-term memory stored in SQLite."""

from __future__ import annotations

import re

from database.database import Database


class MemoryStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(self, key: str, value: str) -> int:
        clean_key = " ".join(key.split())[:80] or "note"
        clean_value = value.strip()[:2000]
        if not clean_value:
            raise ValueError("Memory value is empty.")
        existing = self.db.find_memory_key(clean_key)
        if existing:
            self.db.update_memory(int(existing["id"]), clean_value)
            return int(existing["id"])
        return self.db.add_memory(clean_key, clean_value)

    def all(self) -> list[dict]:
        return self.db.list_memories()

    def delete(self, memory_id: int) -> bool:
        return self.db.delete_memory(memory_id)

    def relevant(self, query: str, limit: int = 8) -> list[dict]:
        rows = self.all()
        if len(rows) <= limit:
            return rows
        words = set(re.findall(r"[a-z0-9_]{3,}", query.lower()))

        def score(row: dict) -> int:
            text = f"{row['key']} {row['value']}".lower()
            return sum(1 for word in words if word in text)

        return sorted(rows, key=score, reverse=True)[:limit]

    def prompt_block(self, query: str) -> str:
        rows = self.relevant(query)
        if not rows:
            return "No saved memories yet."
        lines = [f"- {row['key']}: {row['value']}" for row in rows]
        return "Saved memory about the user:\n" + "\n".join(lines)
