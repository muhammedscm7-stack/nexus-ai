"""Chat sessions and the context window sent to the model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from database.database import Database

MAX_CONTEXT_CHARS = 20_000
_PHOTO_PAYLOAD = re.compile(
    r"\[\[nexus-photo:data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+\]\]"
)


@dataclass
class SessionState:
    conversation: Conversation
    settings: dict
    workspace: Path
    approve_all_writes: bool = False


class Conversation:
    def __init__(self, db: Database, session_id: int) -> None:
        self.db = db
        self.session_id = session_id

    @property
    def id(self) -> int:
        return self.session_id

    def messages(self) -> list[dict]:
        return self.db.get_messages(self.session_id)

    def add_user(self, content: str) -> None:
        self._ensure_title(content)
        self.db.add_message(self.session_id, "user", content)

    def add_assistant(self, content: str) -> None:
        if content.strip():
            self.db.add_message(self.session_id, "assistant", content)

    def add_tool(self, content: str) -> None:
        self.db.add_message(self.session_id, "tool", content)

    def _ensure_title(self, content: str) -> None:
        session = self.db.get_session(self.session_id)
        if not session or session["title"] not in {"", "New conversation"}:
            return
        title = " ".join(content.strip().split())
        if not title:
            return
        if len(title) > 48:
            title = title[:47] + "…"
        self.db.rename_session(self.session_id, title)

    def related_context(self, query: str) -> str:
        hits = self.db.search_messages(query, exclude_session=self.session_id, limit=3)
        if not hits:
            return ""
        lines = []
        for hit in hits:
            snippet = " ".join(hit["content"].split())[:180]
            title = hit.get("title") or "untitled"
            lines.append(f"- {title}: {snippet}")
        return "Relevant notes from earlier sessions:\n" + "\n".join(lines)

    def model_messages(self, system: str, max_chars: int = MAX_CONTEXT_CHARS) -> list[dict]:
        rows = self.messages()
        selected_rev: list[dict] = []
        used = 0
        for row in reversed(rows):
            size = len(_PHOTO_PAYLOAD.sub("[photo]", row["content"]))
            if selected_rev and used + size > max_chars:
                break
            selected_rev.append(row)
            used += size
        selected = list(reversed(selected_rev))
        omitted = rows[: len(rows) - len(selected)]
        payload = [{"role": "system", "content": system}]
        if omitted:
            payload.append({"role": "system", "content": _earlier_note(omitted)})
        for row in selected:
            role = row["role"]
            if role == "tool":
                payload.append({"role": "user", "content": row["content"]})
            elif role in {"user", "assistant", "system"}:
                payload.append({"role": role, "content": row["content"]})
        return payload


def _earlier_note(omitted: list[dict]) -> str:
    bits: list[str] = []
    for row in omitted:
        if row["role"] != "user":
            continue
        line = " ".join(row["content"].split())[:120]
        if line:
            bits.append(line)
        if len(bits) == 8:
            break
    if not bits:
        return f"{len(omitted)} earlier messages were left out of the active context."
    return "Earlier topics in this conversation: " + " | ".join(bits)
