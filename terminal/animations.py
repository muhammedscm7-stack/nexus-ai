"""Startup logo and a short intro animation."""

from __future__ import annotations

import time

from rich.align import Align
from rich.console import Console
from rich.live import Live
from rich.rule import Rule
from rich.text import Text

LETTERS = {
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "X": ["█   █", " █ █ ", "  █  ", " █ █ ", "█   █"],
    "U": ["█   █", "█   █", "█   █", "█   █", " ███ "],
    "S": ["█████", "█    ", "█████", "    █", "█████"],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
}

ROW_STYLES = [
    "bold #0077B6",
    "bold #0096C7",
    "bold #00B4D8",
    "bold #48CAE4",
    "bold #90E0EF",
]

TAGLINE = "ADVANCED TERMINAL ASSISTANT"
SUBTITLE = "Your intelligent terminal companion."


def build_word(word: str) -> list[str]:
    rows = [""] * 5
    for index, character in enumerate(word):
        glyph = LETTERS[character]
        for row in range(5):
            rows[row] += glyph[row]
            if index != len(word) - 1:
                rows[row] += " "
    return rows


def logo_rows() -> list[str]:
    nexus = build_word("NEXUS")
    ai = build_word("AI")
    return ["  ".join((nexus[row], ai[row])) for row in range(5)]


def play(console: Console, animate: bool = True) -> None:
    rows = logo_rows()
    compact = console.width < 46
    try:
        if compact:
            _print_compact(console)
        elif animate:
            console.clear()
            for row, style in zip(rows, ROW_STYLES):
                console.print(Align.center(Text(row, style=style)))
                time.sleep(0.045)
            _type_tagline(console)
        else:
            for row, style in zip(rows, ROW_STYLES):
                console.print(Align.center(Text(row, style=style)))
            console.print(Align.center(Text(TAGLINE, style="bold #E0FBFC")))
        console.print(Align.center(Text(SUBTITLE, style="italic #90E0EF")))
        console.print(Rule(style="#023E8A"))
        console.print()
    except UnicodeEncodeError:
        console.print(Align.center(Text("NEXUS AI", style="bold cyan")))
        console.print(Align.center(Text(TAGLINE, style="bold")))
        console.print(Align.center(Text(SUBTITLE, style="dim")))
        console.print()


def _print_compact(console: Console) -> None:
    console.print(Align.center(Text("NEXUS AI", style="bold #7FDBFF")))
    console.print(Align.center(Text(TAGLINE, style="bold #E0FBFC")))


def _type_tagline(console: Console) -> None:
    buffer = ""
    with Live(Align.center(Text("")), console=console, refresh_per_second=30, transient=True) as live:
        for character in TAGLINE:
            buffer += character
            live.update(Align.center(Text(buffer, style="bold #E0FBFC")))
            time.sleep(0.012)
    console.print(Align.center(Text(TAGLINE, style="bold #E0FBFC")))
