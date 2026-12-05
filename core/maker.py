"""Turn a request for an app, game, or page into a file the user can open."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tools.computer_view import known_places

_TYPOS = {
    "bild": "build",
    "biuld": "build",
    "buid": "build",
    "buidl": "build",
    "bulid": "build",
    "buld": "build",
    "buil": "build",
    "creat": "create",
    "crate": "create",
    "craete": "create",
    "cerate": "create",
    "mkae": "make",
    "maek": "make",
    "mak": "make",
    "desgin": "design",
    "desing": "design",
    "gaem": "game",
    "gmae": "game",
    "geme": "game",
    "gamr": "game",
    "aplication": "application",
    "appication": "application",
    "websit": "website",
    "webstie": "website",
    "webiste": "website",
    "shool": "school",
    "schol": "school",
    "dashbaord": "dashboard",
    "dashbord": "dashboard",
    "programe": "program",
    "calulator": "calculator",
    "calculater": "calculator",
}
_VERB = re.compile(r"\b(build|make|create|generate|design|code|write)\b", re.IGNORECASE)
_ASKING = re.compile(r"\b(can you|could you|would you|please|i want|i need|let's|lets)\b", re.IGNORECASE)
_QUESTION = re.compile(r"\b(what|why|when|who|explain|define|how does|how do)\b", re.IGNORECASE)
_NOUN = re.compile(
    r"\b(games?|apps?|applications?|websites?|web\s*sites?|web\s*pages?|sites?|tools?|programs?|"
    r"calculators?|todos?|to-dos?|notes?|quizzes|quiz|drawings?|timers?|chats?)\b",
    re.IGNORECASE,
)
_KINDS = (
    ("dashboard", re.compile(r"\bdashboards?\b", re.IGNORECASE)),
    ("ad", re.compile(r"\b(ads?|advertisements?|adverts?|commercials?|banners?)\b", re.IGNORECASE)),
    ("poster", re.compile(r"\b(flyers?|posters?|menus?)\b", re.IGNORECASE)),
    ("driving", re.compile(r"driv|racing|race car|\bcar\b|\broad\b", re.IGNORECASE)),
    ("snake", re.compile(r"snake", re.IGNORECASE)),
    ("platform", re.compile(r"platform|jumper|\bjump\b|mario", re.IGNORECASE)),
    ("clicker", re.compile(r"clicker|\bidle\b|tapper", re.IGNORECASE)),
    ("quiz", re.compile(r"quiz|trivia", re.IGNORECASE)),
    ("todo", re.compile(r"to-?do|\btasks?\b|checklist", re.IGNORECASE)),
    ("notes", re.compile(r"\bnotes?\b|journal", re.IGNORECASE)),
    ("calculator", re.compile(r"calc", re.IGNORECASE)),
    ("timer", re.compile(r"timer|pomodoro|stopwatch|countdown", re.IGNORECASE)),
    ("draw", re.compile(r"draw|paint|sketch|doodle", re.IGNORECASE)),
    ("chat", re.compile(r"\bchats?\b|messenger|message board", re.IGNORECASE)),
    ("site", re.compile(r"websites?|web\s*sites?|\bsites?\b|landing|portfolio|web\s*pages?", re.IGNORECASE)),
    ("arcade", re.compile(r"\bgames?\b", re.IGNORECASE)),
)
_ACCENTS = ("#3ec8e0", "#7dcea0", "#f0c14d", "#e07ad4", "#f0a05a", "#8eb4ff")


def _normalize(text: str) -> str:
    def swap(match: re.Match[str]) -> str:
        word = match.group(0)
        fixed = _TYPOS.get(word.lower())
        return fixed if fixed else word

    return re.sub(r"[A-Za-z]+", swap, text)


def is_project_request(text: str) -> bool:
    """True when the user wants a page, game, or app, not a written answer."""
    cleaned = _normalize(text)
    code_only = re.search(r"\b(function|factorial|fibonacci|fizz|palindrome|script)\b", cleaned, re.IGNORECASE)
    if code_only and not _NOUN.search(cleaned):
        return False
    if _QUESTION.search(cleaned) and not _VERB.search(cleaned):
        return False
    kind = _kind(cleaned)
    if kind != "board" and (_VERB.search(cleaned) or _ASKING.search(cleaned)):
        return True
    if _VERB.search(cleaned) and _NOUN.search(cleaned):
        return True
    if _NOUN.search(cleaned) and _ASKING.search(cleaned):
        return True
    return bool(_VERB.search(cleaned) and re.search(r"\b(something|anything)\b", cleaned, re.IGNORECASE))


def build_reply(text: str, home: Path | None = None) -> str | None:
    if not is_project_request(text):
        return None
    cleaned = _normalize(text)
    kind = _kind(cleaned)
    title = _display_title(_title(cleaned), kind)
    accent = _ACCENTS[sum(ord(char) for char in title) % len(_ACCENTS)]
    python = bool(re.search(r"\bpython\b", text, re.IGNORECASE)) and kind in {"calculator", "todo", "notes", "quiz", "board"}
    if python:
        path = _destination(title, home, ".py")
        content = _python_program(title, kind)
        how = "Allow the file, then run it with Python."
    else:
        path = _destination(title, home, ".html")
        content = _page(title, accent, kind, text)
        how = "Allow the file, then it opens in the browser below."
    if kind == "poster":
        intro = _blurb(title, cleaned) + "\n\n" + how
    elif kind == "ad":
        intro = f"I'll make this ad: {title}. {how}"
    else:
        intro = f"I'll build this: {title}. {how}"
    payload = {"name": "write_file", "arguments": {"path": str(path), "content": content}}
    return intro + "\n\n<nexus_tool>\n" + json.dumps(payload) + "\n</nexus_tool>"


def project_followup(tool_text: str) -> str:
    lowered = tool_text.lower()
    if "declined" in lowered or "not changed" in lowered:
        return "I did not create it, because the file was not allowed. Ask again when you want it saved."
    opened = re.search(r"Open:\s*(/made/\S+)", tool_text)
    if opened:
        return f"It's ready. Use it here:\n{opened.group(1)}"
    match = re.search(r"Wrote (.+?) \(", tool_text)
    if not match:
        return "That file was not created. Tell me the app or game again and I will try once more."
    path = match.group(1).strip()
    if path.lower().endswith(".py"):
        return f"The program is saved at:\n{path}\n\nRun that file with Python."
    link = made_link(path)
    if link:
        return f"It's ready. Use it here:\n{link}"
    return f"It's ready. Open this file in your browser:\n{path}"


_FILLER = {
    "a", "an", "the", "me", "my", "for", "and", "with", "about", "please", "some", "just",
    "simple", "basic", "small", "little", "nice", "cool", "modern", "new", "good",
}
_PLAIN = {
    "website", "websites", "site", "sites", "webpage", "webpages", "page", "pages", "web",
    "app", "apps", "application", "applications", "program", "programs",
}
_NAMES = (
    "Northline",
    "Brightfield",
    "Harbor Lane",
    "Kindred",
    "Paper Pine",
    "Little Orbit",
    "Golden Hour",
    "Studio Meadow",
    "Open Window",
    "Blue Finch",
    "Copper Lane",
    "Soft Landing",
    "Morning Post",
    "Field Note",
    "Clearwater",
    "Juniper",
    "Halcyon",
    "Willow",
    "Lumen",
    "Driftwood",
)


def _title(text: str) -> str:
    cleaned = re.sub(
        r"(?i)^(please\s+)?(can you\s+|could you\s+|i want you to\s+|i want\s+)?"
        r"(build|make|create|generate|design|code|write)(\s+me)?(\s+an|\s+a|\s+the|\s+some)?\s+",
        "",
        " ".join(text.split()),
    )
    cleaned = cleaned.strip(" .!?")
    return cleaned[:72] or "NEXUS project"


def _invented_name(text: str) -> str:
    return _NAMES[sum(ord(char) for char in text.lower()) % len(_NAMES)]


def _display_title(title: str, kind: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", title)
    specific = [word for word in words if word.lower() not in _FILLER and word.lower() not in _PLAIN]
    if kind == "site" and specific:
        return " ".join(word.capitalize() for word in specific[:4])
    if not specific:
        return _invented_name(title)
    return title


def _kind(text: str) -> str:
    for name, pattern in _KINDS:
        if pattern.search(text):
            return name
    return "board"


def made_link(path: str) -> str | None:
    """Turn a saved page path into the address the chat can open."""
    from config import made_dir

    try:
        relative = Path(path).resolve().relative_to(made_dir().resolve())
    except (ValueError, OSError):
        return None
    if not relative.parts:
        return None
    slug = relative.parts[0]
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        return None
    return f"/made/{slug}/"


def _destination(title: str, home: Path | None, suffix: str) -> Path:
    from config import made_dir

    home = home or Path.home()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "nexus-project"
    if suffix == ".html":
        root = made_dir()
        folder = root / slug
        number = 2
        while (folder / "index.html").exists():
            folder = root / f"{slug}-{number}"
            number += 1
            if number > 30:
                break
        return folder / "index.html"
    places = dict(known_places(home))
    root = places.get("Desktop") or (home / "Desktop")
    folder = root / "NEXUS" / slug
    number = 2
    while (folder / f"index{suffix}").exists() or (folder / f"app{suffix}").exists():
        folder = root / "NEXUS" / f"{slug}-{number}"
        number += 1
        if number > 30:
            break
    name = "app.py" if suffix == ".py" else "index.html"
    return folder / name


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _page(title: str, accent: str, kind: str, request: str) -> str:
    builders = {
        "driving": _driving,
        "snake": _snake,
        "platform": _platform,
        "clicker": _clicker,
        "quiz": _quiz,
        "todo": _todo,
        "notes": _notes,
        "calculator": _calculator,
        "timer": _timer,
        "draw": _draw,
        "chat": _chat,
        "site": _site,
        "poster": _poster,
        "ad": _ad,
        "arcade": _arcade,
        "dashboard": _dashboard,
        "board": _board,
    }
    body, script, extra = builders[kind](title, request)
    if 'id="game"' in body:
        body = (
            '<div class="pad">'
            '<button type="button" data-key="ArrowLeft">Left</button>'
            '<button type="button" data-key="ArrowRight">Right</button>'
            '<button type="button" data-key="ArrowUp">Up</button>'
            '<button type="button" data-key="ArrowDown">Down</button>'
            '<button type="button" data-key=" ">Jump</button>'
            '<button type="button" data-key="r">Restart</button>'
            "</div>"
            + body
        )
        script += """
document.querySelectorAll("[data-key]").forEach((button) => {
  const key = button.getAttribute("data-key");
  const fire = (type) => document.dispatchEvent(new KeyboardEvent(type, {key, bubbles: true}));
  button.addEventListener("pointerdown", (event) => { event.preventDefault(); fire("keydown"); });
  const release = () => fire("keyup");
  button.addEventListener("pointerup", release);
  button.addEventListener("pointercancel", release);
  button.addEventListener("pointerleave", release);
});
"""
    safe = _esc(title)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe}</title>
<style>
  :root {{ color-scheme: dark; --accent: {accent}; --ink: #f5f7fb; --muted: #93a4b8; --line: rgba(255,255,255,.1); }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; min-height: 100vh; font-family: "Segoe UI Variable", "Avenir Next", "Segoe UI", sans-serif; color: var(--ink); background: radial-gradient(900px 420px at 8% -10%, color-mix(in srgb, var(--accent) 32%, transparent), transparent 60%), radial-gradient(720px 380px at 100% 0%, rgba(124,92,255,.22), transparent 55%), #090d14; }}
  header {{ position: sticky; top: 0; z-index: 2; display: flex; justify-content: space-between; gap: 12px; align-items: center; padding: 18px 22px; background: rgba(9,13,20,.72); backdrop-filter: blur(16px); border-bottom: 1px solid var(--line); }}
  h1 {{ margin: 0; font-size: 28px; letter-spacing: -.04em; }}
  h2, h3 {{ letter-spacing: -.04em; }}
  p {{ color: var(--muted); }}
  button, input, textarea {{ font: inherit; }}
  button {{ background: var(--accent); color: #071016; border: 0; border-radius: 999px; padding: 11px 16px; font-weight: 700; cursor: pointer; box-shadow: 0 10px 24px color-mix(in srgb, var(--accent) 28%, transparent); }}
  button:hover {{ transform: translateY(-1px); }}
  input, textarea {{ width: 100%; padding: 14px 16px; border-radius: 16px; border: 1px solid var(--line); background: rgba(255,255,255,.04); color: var(--ink); }}
  main {{ padding: 28px 20px 48px; max-width: 920px; margin: 0 auto; }}
  canvas {{ display: block; width: min(100%, 520px); margin: 8px auto 16px; background: #101826; border-radius: 24px; border: 1px solid var(--line); box-shadow: 0 24px 60px rgba(0,0,0,.35); }}
  .row, .pad {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
  .pad {{ margin: 0 0 12px; }}
  .pad button {{ touch-action: none; }}
  .card {{ background: rgba(16,24,36,.72); backdrop-filter: blur(18px); border: 1px solid var(--line); border-radius: 22px; padding: 18px; margin-top: 12px; box-shadow: 0 16px 40px rgba(0,0,0,.2); }}
  .hero {{ display: grid; gap: 8px; padding: 12px 0 8px; }}
  .hero h2 {{ margin: 0; font-size: clamp(36px, 6vw, 64px); line-height: .92; }}
  .kicker {{ width: fit-content; margin: 0; padding: 6px 12px; border-radius: 999px; letter-spacing: .14em; text-transform: uppercase; color: var(--accent); font-size: 12px; font-weight: 700; background: color-mix(in srgb, var(--accent) 16%, transparent); border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent); }}
  .grid3, .stats {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }}
  .chip {{ display: inline-block; margin-left: 8px; padding: 3px 8px; border-radius: 999px; font-size: 12px; color: var(--accent); border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent); }}
  .bar {{ height: 8px; border-radius: 999px; background: rgba(255,255,255,.08); overflow: hidden; }}
  .bar span {{ display: block; height: 100%; width: var(--n); background: var(--accent); }}
  footer {{ display: flex; justify-content: space-between; gap: 12px; padding: 18px 22px 32px; color: var(--muted); border-top: 1px solid var(--line); }}
  #score, #clock, #screen {{ font-size: 40px; font-weight: 750; letter-spacing: -.05em; color: var(--ink); }}
  @media (max-width: 700px) {{ .grid3, .stats {{ grid-template-columns: 1fr; }} }}
  {extra}
</style>
</head>
<body>
<header><h1>{safe}</h1><span id="state"></span></header>
<main>
{body}
</main>
<footer><span>Made with NEXUS</span><span>Open, click, and add to this page</span></footer>
<script>
{script}
</script>
</body>
</html>
"""


def _driving(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<canvas id="game" width="400" height="560"></canvas><p id="score"></p>'
    script = """
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
const keys = {};
let carX = 180, score = 0, over = false, tick = 0;
const blocks = [];
addEventListener("keydown", (event) => { keys[event.key] = true; if (event.key === "r" || event.key === "R") reset(); });
addEventListener("keyup", (event) => { keys[event.key] = false; });
function reset() { carX = 180; score = 0; over = false; blocks.length = 0; }
function frame() {
  tick += 1;
  if (!over) {
    if (keys.ArrowLeft) carX -= 5;
    if (keys.ArrowRight) carX += 5;
    carX = Math.max(36, Math.min(324, carX));
    if (tick % 45 === 0) blocks.push({ x: 50 + Math.random() * 260, y: -90, w: 54, h: 84 });
    const speed = 4 + score / 30;
    for (const block of blocks) {
      block.y += speed;
      const hit = carX < block.x + block.w && carX + 40 > block.x && 450 < block.y + block.h && 520 > block.y;
      if (hit) over = true;
    }
    for (let index = blocks.length - 1; index >= 0; index -= 1) {
      if (blocks[index].y > 560) { blocks.splice(index, 1); score += 1; }
    }
  }
  ctx.fillStyle = "#14202b";
  ctx.fillRect(0, 0, 400, 560);
  ctx.fillStyle = "#243428";
  ctx.fillRect(28, 0, 344, 560);
  ctx.strokeStyle = "#f0c14d";
  ctx.setLineDash([16, 14]);
  ctx.beginPath();
  ctx.moveTo(200, (tick * 6) % 30);
  ctx.lineTo(200, 560);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--accent") || "#3ec8e0";
  ctx.fillRect(carX, 450, 40, 70);
  ctx.fillStyle = "#e07a7a";
  for (const block of blocks) ctx.fillRect(block.x, block.y, block.w, block.h);
  document.getElementById("score").textContent = "Score " + score + (over ? "  ·  crashed, press R" : "  ·  arrow keys steer");
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
"""
    return body, script, ""


def _snake(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<canvas id="game" width="400" height="400"></canvas><p id="score"></p>'
    script = """
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
const size = 20;
let snake = [{x: 8, y: 10}, {x: 7, y: 10}, {x: 6, y: 10}];
let dir = {x: 1, y: 0};
let next = {x: 1, y: 0};
let food = {x: 14, y: 10};
let score = 0;
let over = false;
addEventListener("keydown", (event) => {
  const map = {ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0]};
  if (event.key === "r" || event.key === "R") { snake = [{x: 8, y: 10}, {x: 7, y: 10}]; dir = {x: 1, y: 0}; next = dir; score = 0; over = false; place(); return; }
  const turn = map[event.key];
  if (!turn || (turn[0] === -dir.x && turn[1] === -dir.y)) return;
  next = {x: turn[0], y: turn[1]};
});
function place() {
  do { food = {x: Math.floor(Math.random() * size), y: Math.floor(Math.random() * size)}; }
  while (snake.some((part) => part.x === food.x && part.y === food.y));
}
function step() {
  if (!over) {
    dir = next;
    const head = {x: snake[0].x + dir.x, y: snake[0].y + dir.y};
    if (head.x < 0 || head.y < 0 || head.x >= size || head.y >= size || snake.some((part) => part.x === head.x && part.y === head.y)) over = true;
    else {
      snake.unshift(head);
      if (head.x === food.x && head.y === food.y) { score += 1; place(); }
      else snake.pop();
    }
  }
  ctx.fillStyle = "#101b26";
  ctx.fillRect(0, 0, 400, 400);
  ctx.fillStyle = "#f0c14d";
  ctx.fillRect(food.x * 20, food.y * 20, 18, 18);
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--accent") || "#3ec8e0";
  for (const part of snake) ctx.fillRect(part.x * 20, part.y * 20, 18, 18);
  document.getElementById("score").textContent = "Score " + score + (over ? "  ·  press R to restart" : "  ·  arrow keys");
}
setInterval(step, 130);
"""
    return body, script, ""


def _platform(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<canvas id="game" width="480" height="320"></canvas><p id="score"></p>'
    script = """
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
const keys = {};
const platforms = [{x: 0, y: 280, w: 480, h: 40}, {x: 70, y: 210, w: 120, h: 14}, {x: 250, y: 160, w: 130, h: 14}, {x: 140, y: 100, w: 90, h: 14}];
let coins = [{x: 110, y: 180}, {x: 300, y: 130}, {x: 170, y: 70}];
let player = {x: 40, y: 220, vy: 0};
let score = 0;
addEventListener("keydown", (event) => { keys[event.key] = true; });
addEventListener("keyup", (event) => { keys[event.key] = false; });
function frame() {
  if (keys.ArrowLeft) player.x -= 4;
  if (keys.ArrowRight) player.x += 4;
  player.vy += 0.45;
  player.y += player.vy;
  player.x = Math.max(0, Math.min(456, player.x));
  for (const platform of platforms) {
    const landing = player.vy >= 0 && player.x + 24 > platform.x && player.x < platform.x + platform.w && player.y + 28 > platform.y && player.y + 28 < platform.y + 18;
    if (landing) { player.y = platform.y - 28; player.vy = 0; if (keys.ArrowUp || keys[" "]) player.vy = -9; }
  }
  coins = coins.filter((coin) => {
    const got = Math.abs(coin.x - player.x) < 22 && Math.abs(coin.y - player.y) < 22;
    if (got) score += 1;
    return !got;
  });
  if (player.y > 340) { player.x = 40; player.y = 220; player.vy = 0; }
  ctx.fillStyle = "#101b26";
  ctx.fillRect(0, 0, 480, 320);
  ctx.fillStyle = "#243428";
  for (const platform of platforms) ctx.fillRect(platform.x, platform.y, platform.w, platform.h);
  ctx.fillStyle = "#f0c14d";
  for (const coin of coins) ctx.fillRect(coin.x, coin.y, 12, 12);
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--accent") || "#3ec8e0";
  ctx.fillRect(player.x, player.y, 24, 28);
  document.getElementById("score").textContent = "Coins " + score + " / 3  ·  arrows move, up jumps";
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
"""
    return body, script, ""


def _arcade(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<canvas id="game" width="400" height="520"></canvas><p id="score"></p>'
    script = """
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
const keys = {};
let x = 180, score = 0, over = false, tick = 0;
const drops = [];
addEventListener("keydown", (event) => { keys[event.key] = true; if (event.key === "r" || event.key === "R") { x = 180; score = 0; over = false; drops.length = 0; } });
addEventListener("keyup", (event) => { keys[event.key] = false; });
function frame() {
  tick += 1;
  if (!over) {
    if (keys.ArrowLeft) x -= 5;
    if (keys.ArrowRight) x += 5;
    x = Math.max(8, Math.min(360, x));
    if (tick % 30 === 0) drops.push({ x: Math.random() * 360, y: -20 });
    for (const drop of drops) {
      drop.y += 4 + score / 20;
      if (drop.y > 470 && drop.x < x + 40 && drop.x + 16 > x) over = true;
    }
    for (let index = drops.length - 1; index >= 0; index -= 1) {
      if (drops[index].y > 520) { drops.splice(index, 1); score += 1; }
    }
  }
  ctx.fillStyle = "#101b26";
  ctx.fillRect(0, 0, 400, 520);
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--accent") || "#3ec8e0";
  ctx.fillRect(x, 470, 40, 18);
  ctx.fillStyle = "#e07a7a";
  for (const drop of drops) ctx.fillRect(drop.x, drop.y, 16, 16);
  document.getElementById("score").textContent = "Score " + score + (over ? "  ·  press R" : "  ·  arrow keys dodge");
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
"""
    return body, script, ""


def _clicker(title: str, _request: str) -> tuple[str, str, str]:
    body = f'<div class="card"><p id="score">0</p><div class="row"><button id="tap">Tap</button><button id="auto">Buy helper</button></div><p>Helpers cost 25.</p></div>'
    script = """
let score = 0, helpers = 0;
const scoreNode = document.getElementById("score");
document.getElementById("tap").onclick = () => { score += 1; draw(); };
document.getElementById("auto").onclick = () => { if (score >= 25) { score -= 25; helpers += 1; draw(); } };
setInterval(() => { score += helpers; draw(); }, 1000);
function draw() { scoreNode.textContent = score + " points, " + helpers + " helpers"; }
draw();
"""
    return body, script, ""


def _quiz(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<div class="card"><p id="prompt"></p><div id="choices" class="row"></div><p id="score"></p></div>'
    script = """
const questions = [
  ["What does HTML stand for?", ["HyperText Markup Language", "High Tech Machine Language", "Home Tool Markup"], 0],
  ["Which one is a loop?", ["for", "print", "string"], 0],
  ["What is 6 times 7?", ["42", "36", "48"], 0],
  ["Which file usually opens in a browser?", ["index.html", "notes.docx", "photo.raw"], 0],
  ["A variable is a name that...", ["holds a value", "is a monitor", "is a password"], 0]
];
let index = 0, score = 0;
const prompt = document.getElementById("prompt");
const choices = document.getElementById("choices");
const scoreNode = document.getElementById("score");
function draw() {
  if (index >= questions.length) { prompt.textContent = "Finished."; choices.innerHTML = ""; scoreNode.textContent = "Score " + score + " / " + questions.length; return; }
  prompt.textContent = questions[index][0];
  choices.innerHTML = "";
  questions[index][1].forEach((label, choice) => {
    const button = document.createElement("button");
    button.textContent = label;
    button.onclick = () => { if (choice === questions[index][2]) score += 1; index += 1; draw(); };
    choices.appendChild(button);
  });
  scoreNode.textContent = "Question " + (index + 1) + " of " + questions.length;
}
draw();
"""
    return body, script, ""


def _todo(_title: str, _request: str) -> tuple[str, str, str]:
    body = """
<section class="hero"><p class="kicker">List</p><h2>Tasks</h2><p id="count">Nothing yet</p></section>
<section class="card"><div class="row"><button id="open" type="button">Open</button><button id="done" type="button">Done</button><button id="all" type="button">All</button></div>
<div class="row"><input id="text" placeholder="Add something"><button id="add">Add</button></div><div id="list"></div></section>
"""
    script = """
const key = "nexus-todo";
let items = JSON.parse(localStorage.getItem(key) || "null");
if (!Array.isArray(items)) items = [{text: "Plan the first step", done: false}, {text: "Check it off", done: false}];
let filter = "all";
const list = document.getElementById("list");
function save() { localStorage.setItem(key, JSON.stringify(items)); draw(); }
function draw() {
  list.innerHTML = "";
  const shown = items.filter((item) => filter === "all" || (filter === "done" ? item.done : !item.done));
  shown.forEach((item) => {
    const index = items.indexOf(item);
    const row = document.createElement("div");
    row.className = "card";
    const button = document.createElement("button");
    button.textContent = item.done ? "Done" : "Open";
    button.onclick = () => { items[index].done = !items[index].done; save(); };
    const remove = document.createElement("button");
    remove.textContent = "Remove";
    remove.onclick = () => { items.splice(index, 1); save(); };
    row.append(item.text + " ", button, " ", remove);
    list.appendChild(row);
  });
  const left = items.filter((item) => !item.done).length;
  document.getElementById("count").textContent = left + " still open";
  document.getElementById("state").textContent = left ? "In progress" : "Clear";
}
document.getElementById("open").onclick = () => { filter = "open"; draw(); };
document.getElementById("done").onclick = () => { filter = "done"; draw(); };
document.getElementById("all").onclick = () => { filter = "all"; draw(); };
document.getElementById("add").onclick = () => {
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  items.push({text, done: false});
  document.getElementById("text").value = "";
  save();
};
draw();
"""
    return body, script, ""


def _notes(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<textarea id="note" rows="16" placeholder="Write here"></textarea><p><button id="save">Save on this computer</button></p>'
    script = """
const box = document.getElementById("note");
box.value = localStorage.getItem("nexus-notes") || "";
document.getElementById("save").onclick = () => { localStorage.setItem("nexus-notes", box.value); document.getElementById("state").textContent = "Saved in this browser"; };
"""
    return body, script, ""


def _calculator(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<div class="card"><p id="screen">0</p><div id="keys" class="row"></div></div>'
    script = """
const screen = document.getElementById("screen");
const keys = ["7","8","9","/","4","5","6","*","1","2","3","-","0",".","=","+","C"];
let current = "0", stored = null, op = null;
function show(value) { screen.textContent = value; }
function number(digit) { current = current === "0" && digit !== "." ? digit : current + digit; show(current); }
function apply(next) {
  const value = Number(current);
  if (stored === null) stored = value;
  else if (op === "+") stored += value;
  else if (op === "-") stored -= value;
  else if (op === "*") stored *= value;
  else if (op === "/" && value !== 0) stored /= value;
  op = next;
  current = "0";
  show(stored);
}
for (const key of keys) {
  const button = document.createElement("button");
  button.textContent = key;
  button.onclick = () => {
    if ((key >= "0" && key <= "9") || key === ".") number(key);
    else if (key === "C") { current = "0"; stored = null; op = null; show("0"); }
    else if (key === "=") apply(null);
    else apply(key);
  };
  document.getElementById("keys").appendChild(button);
}
"""
    return body, script, ""


def _timer(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<div class="card"><p id="clock">25:00</p><div class="row"><input id="minutes" type="number" value="25" min="1" max="180"><button id="start">Start</button><button id="pause">Pause</button><button id="reset">Reset</button></div></div>'
    script = """
let left = 25 * 60, timer = null;
const clock = document.getElementById("clock");
function draw() {
  const minutes = String(Math.floor(left / 60)).padStart(2, "0");
  const seconds = String(left % 60).padStart(2, "0");
  clock.textContent = minutes + ":" + seconds;
}
document.getElementById("start").onclick = () => {
  if (timer) return;
  if (left <= 0) left = Number(document.getElementById("minutes").value || 25) * 60;
  timer = setInterval(() => { if (left > 0) left -= 1; draw(); if (left === 0) { clearInterval(timer); timer = null; } }, 1000);
};
document.getElementById("pause").onclick = () => { clearInterval(timer); timer = null; };
document.getElementById("reset").onclick = () => { clearInterval(timer); timer = null; left = Number(document.getElementById("minutes").value || 25) * 60; draw(); };
draw();
"""
    return body, script, ""


def _draw(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<canvas id="game" width="480" height="360"></canvas><div class="row"><button id="ink">Ink</button><button id="gold">Gold</button><button id="clear">Clear</button></div>'
    script = """
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
ctx.fillStyle = "#101b26";
ctx.fillRect(0, 0, canvas.width, canvas.height);
ctx.lineWidth = 4;
ctx.strokeStyle = "#3ec8e0";
ctx.lineCap = "round";
let drawing = false;
function point(event) {
  const rect = canvas.getBoundingClientRect();
  return {x: (event.clientX - rect.left) * (canvas.width / rect.width), y: (event.clientY - rect.top) * (canvas.height / rect.height)};
}
canvas.onpointerdown = (event) => { drawing = true; const p = point(event); ctx.beginPath(); ctx.moveTo(p.x, p.y); };
canvas.onpointermove = (event) => { if (!drawing) return; const p = point(event); ctx.lineTo(p.x, p.y); ctx.stroke(); };
addEventListener("pointerup", () => { drawing = false; });
document.getElementById("ink").onclick = () => { ctx.strokeStyle = "#3ec8e0"; };
document.getElementById("gold").onclick = () => { ctx.strokeStyle = "#f0c14d"; };
document.getElementById("clear").onclick = () => { ctx.fillStyle = "#101b26"; ctx.fillRect(0, 0, canvas.width, canvas.height); };
"""
    return body, script, ""


def _chat(_title: str, _request: str) -> tuple[str, str, str]:
    body = '<div id="list"></div><div class="row"><input id="text" placeholder="Write a message"><button id="send">Send</button></div><p>Messages stay in this browser.</p>'
    script = """
const key = "nexus-chat";
let messages = JSON.parse(localStorage.getItem(key) || "[]");
function draw() {
  const list = document.getElementById("list");
  list.innerHTML = "";
  for (const message of messages) {
    const card = document.createElement("div");
    card.className = "card";
    card.textContent = message;
    list.appendChild(card);
  }
}
document.getElementById("send").onclick = () => {
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  messages.push(text);
  localStorage.setItem(key, JSON.stringify(messages));
  document.getElementById("text").value = "";
  draw();
};
draw();
"""
    return body, script, ""


def _blurb(title: str, request: str) -> str:
    name = title.strip() or "This"
    if re.search(r"food|pizza|burger|taco|restaurant|cafe|meal|snack|kitchen|drink|dessert", request, re.IGNORECASE):
        return f"{name}\n\nHot, fresh, and ready when you are.\nOne bite and you will be back.\nOrder today."
    if re.search(r"\b(ads?|advertisements?|adverts?|flyers?|posters?|commercials?|banners?)\b", request, re.IGNORECASE):
        return f"{name}\n\nMade to be noticed.\nBold, simple, and easy to remember.\nSee it today."
    return f"{name}\n\nHere is a first version you can open and change."


def _poster(title: str, request: str) -> tuple[str, str, str]:
    lines = [line for line in _blurb(title, request).split("\n") if line.strip()]
    headline, *rest = lines or [title]
    paragraphs = "\n".join(f"<p>{_esc(line)}</p>" for line in rest)
    body = f'<section class="poster"><p class="kicker">New</p><h2>{_esc(headline)}</h2>{paragraphs}</section>'
    extra = (
        ".poster { min-height: 560px; display: grid; align-content: end; gap: 8px; padding: 36px; border-radius: 32px; overflow: hidden; "
        "background: radial-gradient(480px 260px at 88% 12%, color-mix(in srgb, var(--accent) 70%, white), transparent 62%), linear-gradient(165deg, #1b2636, #0b1018 68%); "
        "border: 1px solid rgba(255,255,255,.12); box-shadow: 0 30px 80px rgba(0,0,0,.35); } "
        ".kicker { width: fit-content; margin: 0; padding: 6px 12px; border-radius: 999px; letter-spacing: .14em; text-transform: uppercase; color: var(--accent); font-size: 12px; font-weight: 700; "
        "background: color-mix(in srgb, var(--accent) 16%, transparent); border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent); } "
        ".poster h2 { font-size: clamp(48px, 8vw, 84px); line-height: .9; letter-spacing: -.06em; margin: 8px 0 4px; } "
        ".poster p { font-size: 20px; color: #e8eef6; margin: 0; } "
        ".poster p:last-child { margin-top: 18px; width: fit-content; padding: 12px 18px; border-radius: 999px; color: #071016; background: var(--accent); font-weight: 750; }"
    )
    return body, "", extra


def _ad(title: str, request: str) -> tuple[str, str, str]:
    lines = [line for line in _blurb(title, request).split("\n") if line.strip()]
    headline, *rest = lines or [title]
    cta = rest[-1] if rest else "Learn more"
    copy = rest[:-1]
    paragraphs = "\n".join(f"<p>{_esc(line)}</p>" for line in copy)
    body = (
        f'<section class="ad"><div class="ad-visual" aria-hidden="true"></div>'
        f'<div class="ad-copy"><p class="kicker">Sponsored</p><h2>{_esc(headline)}</h2>'
        f"{paragraphs}<button type=\"button\">{_esc(cta)}</button></div></section>"
    )
    extra = (
        ".ad { display: grid; grid-template-columns: 1.15fr .85fr; min-height: 340px; border-radius: 28px; overflow: hidden; "
        "border: 1px solid rgba(255,255,255,.12); background: #101722; box-shadow: 0 24px 60px rgba(0,0,0,.35); } "
        ".ad-visual { background: radial-gradient(280px 180px at 30% 30%, color-mix(in srgb, var(--accent) 75%, white), transparent 70%), "
        "linear-gradient(160deg, color-mix(in srgb, var(--accent) 55%, #1b2636), #0c121b 72%); } "
        ".ad-copy { display: grid; align-content: center; gap: 10px; padding: 28px; } "
        ".ad .kicker { width: fit-content; margin: 0; padding: 6px 12px; border-radius: 999px; letter-spacing: .14em; text-transform: uppercase; "
        "color: var(--accent); font-size: 12px; font-weight: 700; background: color-mix(in srgb, var(--accent) 16%, transparent); "
        "border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent); } "
        ".ad h2 { font-size: clamp(32px, 5vw, 52px); line-height: .95; letter-spacing: -.05em; margin: 0; } "
        ".ad p { margin: 0; color: #e8eef6; font-size: 16px; } "
        ".ad button { justify-self: start; margin-top: 8px; } "
        "@media (max-width: 700px) { .ad { grid-template-columns: 1fr; } .ad-visual { min-height: 150px; } }"
    )
    return body, "", extra


def _sections(title: str) -> list[tuple[str, str]]:
    stop = {
        "a", "an", "the", "me", "my", "for", "and", "with", "app", "application", "page",
        "website", "program", "tool", "please", "some", "small", "simple", "new",
    }
    words = [word.capitalize() for word in re.findall(r"[A-Za-z0-9]+", title) if word.lower() not in stop][:3]
    fillers = ["Overview", "Details", "Next"]
    while len(words) < 3:
        words.append(fillers[len(words)])
    notes = (
        "The part someone sees first.",
        "The details that make it useful.",
        "A place to add what comes next.",
    )
    return list(zip(words, notes))


def _site(title: str, _request: str) -> tuple[str, str, str]:
    sections = _sections(title)
    cards = "".join(
        f'<article class="card"><h3>{_esc(name)}</h3><p class="more" hidden>{_esc(note)}</p><button type="button" data-part="{_esc(name)}">Open</button></article>'
        for name, note in sections
    )
    body = f"""
<section class="hero">
  <p class="kicker">Open</p>
  <h2>{_esc(title)}</h2>
  <p>Choose a part, or send a note. Both work on this page.</p>
  <div class="row"><a href="#parts">See the parts</a><a href="#contact">Contact</a></div>
</section>
<section class="grid3" id="parts">{cards}</section>
<p id="picked">Choose a part.</p>
<section class="card" id="contact">
  <h2>Contact</h2>
  <form id="contact-form">
    <div class="row"><input id="text" name="name" placeholder="Your name"><button type="submit">Send</button></div>
  </form>
  <p id="sent"></p>
  <div id="list"></div>
</section>
"""
    script = """
document.getElementById("state").textContent = "Ready";
const picked = document.getElementById("picked");
document.querySelectorAll("[data-part]").forEach((button) => {
  button.onclick = () => {
    const more = button.parentElement.querySelector(".more");
    const show = more.hidden;
    document.querySelectorAll(".more").forEach((item) => { item.hidden = true; });
    more.hidden = !show;
    button.textContent = show ? "Close" : "Open";
    picked.textContent = show ? "Open: " + button.getAttribute("data-part") : "Choose a part.";
  };
});
const notes = [];
const list = document.getElementById("list");
document.getElementById("contact-form").onsubmit = (event) => {
  event.preventDefault();
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  notes.unshift(text);
  list.innerHTML = "";
  notes.forEach((note) => {
    const line = document.createElement("p");
    line.textContent = note;
    list.appendChild(line);
  });
  document.getElementById("sent").textContent = "Sent, " + text + ".";
  document.getElementById("text").value = "";
};
"""
    extra = "a { color: #071016; background: var(--accent); text-decoration: none; border-radius: 999px; padding: 11px 16px; font-weight: 700; } main { max-width: 1040px; } .card button { margin-top: 8px; }"
    return body, script, extra


def _dashboard(title: str, request: str) -> tuple[str, str, str]:
    request = _normalize(request)
    school = bool(re.search(r"\b(school|class|homework|student|teacher)\b", request, re.IGNORECASE))
    if school:
        cards = (("Classes", "4"), ("Due today", "2"), ("Average", "88"), ("Attendance", "96%"))
        rows = (
            ("Math", "9:00", "Room 12"),
            ("Science", "10:30", "Lab"),
            ("English", "1:00", "Room 4"),
            ("History", "2:15", "Room 8"),
        )
        heading = "Today"
        items = (("Essay draft", "Due today"), ("Lab report", "Due today"), ("Read chapter 4", "Tomorrow"))
        grades = (("Math", "92"), ("Science", "85"), ("English", "88"))
        notes = ("Essay draft is due before English.", "Lab kits are on the science bench.", "Club photos go up Friday.")
        placeholder = "Add an assignment"
    else:
        cards = (("Open", "12"), ("Done", "7"), ("Waiting", "3"), ("This week", "5"))
        rows = (
            ("Review", "Today", "Needs a look"),
            ("Update", "This week", "In progress"),
            ("Share", "Friday", "Ready to send"),
        )
        heading = title
        items = (("New update", "Today"), ("Follow up", "Waiting"), ("Check the notes", "Open"))
        grades = (("Review", "80%"), ("Update", "45%"), ("Share", "20%"))
        notes = ("The first item is ready to review.", "Two items are still waiting.", "Friday is the next share.")
        placeholder = "Add an update"
    stats = "".join(
        f'<article class="card stat"><span>{_esc(label)}</span><strong>{_esc(value)}</strong></article>'
        for label, value in cards
    )
    schedule = "".join(
        f'<p><b>{_esc(name)}</b> · {_esc(when)}<span class="chip">{_esc(where)}</span></p>'
        for name, when, where in rows
    )
    listing = "".join(
        f'<p data-item="1"><b>{_esc(item)}</b><span class="chip">{_esc(when)}</span></p>'
        for item, when in items
    )
    progress = "".join(
        f'<p><b>{_esc(name)}</b> {_esc(value)}</p><div class="bar"><span style="--n:{_esc(value if str(value).endswith("%") else value + "%")}"></span></div>'
        for name, value in grades
    )
    news = "".join(f"<p>{_esc(note)}</p>" for note in notes)
    body = f"""
<section class="hero">
  <p class="kicker">Overview</p>
  <h2>{_esc(heading)}</h2>
  <p>Numbers, the schedule, work that is waiting, and a short list of news.</p>
</section>
<section class="stats">{stats}</section>
<section class="dash">
  <article class="card"><h2>Schedule</h2>{schedule}</article>
  <article class="card"><h2>To do</h2><div id="list">{listing}</div>
    <div class="row"><input id="text" placeholder="{placeholder}"><button id="add">Add</button></div>
  </article>
</section>
<section class="grid3">
  <article class="card"><h2>Progress</h2>{progress}</article>
  <article class="card"><h2>News</h2>{news}</article>
  <article class="card"><h2>Focus</h2><p>Finish the items marked due, then add anything that is missing.</p><p id="focus"></p></article>
</section>
"""
    script = """
document.getElementById("state").textContent = "Today";
const list = document.getElementById("list");
function countOpen() {
  const open = list.querySelectorAll("p").length;
  document.getElementById("focus").textContent = open + " items on the list";
}
document.getElementById("add").onclick = () => {
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  const line = document.createElement("p");
  const name = document.createElement("b");
  name.textContent = text;
  const chip = document.createElement("span");
  chip.className = "chip";
  chip.textContent = "Added";
  line.append(name, chip);
  list.appendChild(line);
  document.getElementById("text").value = "";
  countOpen();
};
list.onclick = (event) => {
  const line = event.target.closest("p");
  if (!line) return;
  line.remove();
  countOpen();
};
countOpen();
"""
    extra = (
        "main { max-width: 1100px; } "
        ".stats { grid-template-columns: repeat(4, 1fr); } "
        ".stat strong { display: block; margin-top: 6px; font-size: 36px; letter-spacing: -.05em; color: var(--ink); } "
        ".stat span { color: var(--muted); font-size: 13px; } "
        ".dash { display: grid; grid-template-columns: 1.15fr .85fr; gap: 12px; } "
        ".dash p, .grid3 p { margin: 10px 0; } "
        "@media (max-width: 800px) { .stats, .dash, .grid3 { grid-template-columns: 1fr; } }"
    )
    return body, script, extra


def _board(title: str, _request: str) -> tuple[str, str, str]:
    sections = _sections(title)
    cards = "".join(
        f'<article class="card"><p class="kicker">{index + 1:02d}</p><h3>{_esc(name)}</h3><p>{_esc(note)}</p></article>'
        for index, (name, note) in enumerate(sections)
    )
    seed = json.dumps([name for name, _note in sections])
    body = f"""
<section class="hero">
  <p class="kicker">Working page</p>
  <h2>{_esc(title)}</h2>
  <p>Three parts are already here. Add your own, or remove one by clicking it.</p>
</section>
<section class="grid3">{cards}</section>
<section class="dash">
  <article class="card">
    <h2>Items</h2>
    <div id="list"></div>
    <div class="row"><input id="text" placeholder="Add an item"><button id="add">Add</button></div>
  </article>
  <article class="card">
    <h2>How to use it</h2>
    <p>Start with the first card, then fill the list with the real names.</p>
    <p>Items stay in this browser after you add them.</p>
    <div class="bar"><span id="meter" style="--n:33%"></span></div>
  </article>
</section>
"""
    script = f"""
const key = "nexus-board";
let items = JSON.parse(localStorage.getItem(key) || "null");
if (!Array.isArray(items) || !items.length) items = {seed};
function draw() {{
  const list = document.getElementById("list");
  list.innerHTML = "";
  items.forEach((item, index) => {{
    const row = document.createElement("p");
    const name = document.createElement("b");
    name.textContent = item;
    const button = document.createElement("button");
    button.textContent = "Remove";
    button.onclick = () => {{ items.splice(index, 1); localStorage.setItem(key, JSON.stringify(items)); draw(); }};
    row.append(name, " ", button);
    list.appendChild(row);
  }});
  document.getElementById("state").textContent = items.length ? "Ready" : "Empty";
  document.getElementById("meter").style.setProperty("--n", Math.min(100, items.length * 20) + "%");
}}
document.getElementById("add").onclick = () => {{
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  items.push(text);
  document.getElementById("text").value = "";
  localStorage.setItem(key, JSON.stringify(items));
  draw();
}};
draw();
"""
    extra = "main { max-width: 1040px; } .dash { display: grid; grid-template-columns: 1.2fr .8fr; gap: 12px; } @media (max-width: 800px) { .dash { grid-template-columns: 1fr; } }"
    return body, script, extra


def _python_program(title: str, kind: str) -> str:
    safe = title.replace('"', "'")
    if kind == "calculator":
        body = """value = input("Expression, such as 2 + 2: ")
allowed = set("0123456789+-*/(). ")
if value and set(value) <= allowed:
    print(eval(value, {"__builtins__": {}}, {}))
else:
    print("Use only numbers and + - * / ( )")
"""
    elif kind == "todo":
        body = """items = []
while True:
    print("Items:", items or "none")
    text = input("Add an item, or press enter to stop: ").strip()
    if not text:
        break
    items.append(text)
print("Saved for this run:", items)
"""
    else:
        body = """print("This program is ready.")
note = input("Type a note: ")
print("You wrote:", note)
"""
    return f"# {safe}\n{body}"
