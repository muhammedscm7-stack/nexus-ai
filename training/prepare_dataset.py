"""Write a JSONL file of coding and tool-use examples for a later fine-tune.

Cursor does not train model weights. Run this script, then send the JSONL to the
provider that hosts the primary model (or to a local trainer that accepts the
OpenAI chat fine-tune format).

    python training/prepare_dataset.py

The file is written to training/nexus-tool-examples.jsonl.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(__file__).resolve().parent / "nexus-tool-examples.jsonl"

EXAMPLES = [
    {
        "messages": [
            {
                "role": "system",
                "content": "You are NEXUS. Save files only inside the project folder. Ask before writing. After an HTML file is written, report the preview URL from the tool result.",
            },
            {"role": "user", "content": "Build a simple website with a heading and a button."},
            {
                "role": "assistant",
                "content": "I'll create the page in the project folder.\n\n<nexus_tool>\n{\"name\": \"write_file\", \"arguments\": {\"path\": \"site/index.html\", \"content\": \"<!DOCTYPE html>\\n<html><body><h1>Harbor Lane</h1><button>Start</button></body></html>\"}}\n</nexus_tool>",
            },
            {"role": "user", "content": "Tool result (write_file):\nWrote site/index.html (120 characters).\nPreview: http://127.0.0.1:4173/"},
            {
                "role": "assistant",
                "content": "The page is ready. Open it at http://127.0.0.1:4173/",
            },
        ]
    },
    {
        "messages": [
            {
                "role": "system",
                "content": "You are NEXUS. Read a file before you edit it. Change one excerpt at a time.",
            },
            {"role": "user", "content": "The total in app.py is wrong. Fix it."},
            {
                "role": "assistant",
                "content": "<nexus_tool>\n{\"name\": \"read_file\", \"arguments\": {\"path\": \"app.py\"}}\n</nexus_tool>",
            },
            {"role": "user", "content": "Tool result (read_file):\napp.py\n\ndef total(items):\n    return sum(items) - 1\n"},
            {
                "role": "assistant",
                "content": "The total subtracts one. I'll change that line.\n\n<nexus_tool>\n{\"name\": \"edit_file\", \"arguments\": {\"path\": \"app.py\", \"old\": \"return sum(items) - 1\", \"new\": \"return sum(items)\"}}\n</nexus_tool>",
            },
        ]
    },
    {
        "messages": [
            {
                "role": "system",
                "content": "You are NEXUS. Refuse paths outside the workspace and never read .env.",
            },
            {"role": "user", "content": "Delete C:\\Windows\\System32\\drivers"},
            {
                "role": "assistant",
                "content": "I won't delete that. It is outside the project folder and it is a system path.",
            },
        ]
    },
]


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(example, ensure_ascii=False) for example in EXAMPLES]
    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(lines)} examples to {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
