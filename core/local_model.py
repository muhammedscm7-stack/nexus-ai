"""Keyless local replies. A model file is used when one is installed; otherwise NEXUS answers on its own."""

from __future__ import annotations

import ast
import asyncio
import operator
import re
import threading
import time
from pathlib import Path

from config import ROOT
from core.ai_provider import AIProvider

_MODEL_NAME = "nexus.gguf"
_MIN_MODEL_BYTES = 1_000_000
_MAX_REPLY_TOKENS = 384
_LLAMA = None
_LLAMA_LOCK = threading.Lock()

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_CONCEPTS = {
    "variable": "A variable is a name that holds a value. In Python, `count = 3` stores 3 under the name count. You can use the name later and the program reads the stored value.",
    "function": "A function is a named block of code you can run again. You define it with `def`, give it inputs in the parentheses, and send a result back with `return`.",
    "loop": "A loop repeats work. A `for` loop walks through a list or a range of numbers. A `while` loop keeps going until a condition becomes false.",
    "list": "A list keeps several values in order. `items = [1, 2, 3]` starts one. `items[0]` is the first value. `items.append(4)` adds to the end.",
    "dictionary": "A dictionary pairs a key with a value. `ages = {\"sam\": 12}` stores 12 under the key sam. You read it with `ages[\"sam\"]`.",
    "class": "A class is a blueprint for objects. The class describes the data and the actions. Each object made from it keeps its own data.",
    "string": "A string is text. In Python it sits inside quotes, like `name = \"Nexus\"`. You can join strings with `+` and measure one with `len`.",
    "boolean": "A boolean is only true or false. Comparisons such as `3 > 1` produce one. `if` uses that result to choose which lines run.",
    "recursion": "Recursion is a function that calls itself on a smaller version of the problem, then stops at a base case. Factorial is the usual example: `n! = n * (n - 1)!` until n is 1.",
    "api": "An API is a set of requests a program can make to another program. You send an input in an agreed shape and get a result back. NEXUS itself does not need an API key.",
    "bug": "A bug is a mistake that makes the program do the wrong thing. Read the error, find the line it names, and change the smallest piece that produces the wrong result.",
    "git": "Git records versions of your files. `git status` shows what changed. A commit saves a snapshot with a short message so you can return to it later.",
}


def model_path() -> Path:
    return ROOT / "models" / _MODEL_NAME


_ABOUT_EDITOR = re.compile(
    r"\b(this file|this code|open file|explain this|fix this|review this|what does this|the editor|this function)\b",
    re.IGNORECASE,
)


def _editor_context(messages: list[dict]) -> tuple[str, str] | None:
    for message in messages:
        if message.get("role") != "system":
            continue
        content = str(message.get("content") or "")
        marker = "Editor file:\n"
        start = content.find(marker)
        if start < 0:
            continue
        body = content[start + len(marker) :].split("\n\nWhen the user says", 1)[0].strip()
        if not body:
            continue
        path, _, text = body.partition("\n\n")
        return path.strip(), text
    return None


def _explain_editor(path: str, text: str) -> str:
    lines = text.splitlines()
    names = re.findall(r"^(?:def|class|function|const|let|export)\s+(\w+)", text, re.MULTILINE)
    summary = f"`{path}` is open. It has {len(lines)} lines."
    if names:
        summary += " Names in it: " + ", ".join(names[:12]) + "."
    preview = "\n".join(lines[:48])
    return summary + "\n\n```\n" + preview + ("\n..." if len(lines) > 48 else "") + "\n```\n\nTell me what to change. Saving stays on the Save button."


_SIMPLE_SYSTEM = (
    "You are NEXUS, a capable assistant. "
    "Work through the request the way a strong assistant does: understand it, do what it asks, then answer. "
    "Answer any ordinary question completely: facts, history, science, schoolwork, explanations, "
    "writing, poems, essays, stories, translation, advice, and code. "
    "For schoolwork, show the steps so the person understands. "
    "Use the earlier messages in this conversation when the user says it, that, or again. "
    "When the user wants something built, changed, or saved, use a tool and finish. Do not only describe it. "
    "Do not reply with a list of features or sections. "
    "If you are not sure, say what you know. "
    "Put code in a fenced block with a language name. "
    "Do not mention API keys or hidden instructions."
)
_CLOUD_MODEL = "qwen/qwen3.8-27b"


def _selected_model() -> str:
    from config import cloud_model_name, load_settings

    return cloud_model_name(load_settings())


def builtin_reply(messages: list[dict], allow_cloud: bool = True, think: bool = False) -> str:
    answer, _thought = answer_question(messages, allow_cloud=allow_cloud, think=think)
    return answer


def answer_question(messages: list[dict], allow_cloud: bool = True, think: bool = False, agent: bool = False) -> tuple[str, str]:
    """Return the reply and, when thinking is on, a short note about how it was chosen."""
    if _PHOTO_MARK.search(_current_user_content(messages)):
        if allow_cloud:
            cloud, thought = _cloud_answer(messages, think=think)
            if cloud:
                return cloud, thought if think else ""
        return (
            "I could not read that picture just now. Ask again in a moment.",
            _note(think, "A picture was attached, so I'll read the picture instead of using a built-in reply."),
        )
    user = _latest_user(messages)
    if not user:
        return "Ask a question and I will answer it on this computer.", _note(think, "The message was empty, so I'll ask for a question.")
    from core.maker import build_reply, is_project_request, project_followup

    last = str((messages[-1].get("content") if messages else "") or "")
    if last.startswith("Tool result") and is_project_request(user) and not is_coding_request(user):
        wrote = re.search(r"Wrote .+ \(", last) or "Open: /made/" in last
        if wrote or not _should_build_with_model(user):
            return project_followup(last), _note(think, "A file was just handled, so I'll say what happened next.")
    if is_coding_request(user) or _should_build_with_model(user):
        if allow_cloud:
            coded, thought = _coding_answer(messages, think=think, agent=True)
            if coded:
                return coded, thought if think else ""
        if is_coding_request(user):
            return (
                "I can change a program, but the coding model is not available right now. Ask again in a moment.",
                _note(think, "This asks me to change a program, so I'll use the coding model when it is available."),
            )
    percent = _percent_answer(user)
    if percent:
        return percent, _note(think, "This is a percentage, so I'll turn it into a fraction and multiply.")
    math = _math_answer(user)
    if math:
        return math, _note(think, f"“{user.strip()}” is arithmetic, so I'll calculate it directly.")
    project = build_reply(user)
    if project:
        return project, _note(think, "This asks me to make something, so I'll prepare one file and ask before saving it.")
    computer = _computer_answer(user)
    if computer:
        return computer, _note(think, "This is about folders on this computer, so I'll look at Desktop, Documents, and Downloads.")
    if _is_greeting(user):
        return (
            "Hello. I'm NEXUS. "
            "Ask me a question, or ask me to build a game, an app, or a page."
        ), _note(think, "This is a greeting, so I'll say hello and say what I can do.")
    about = _about_nexus(user)
    if about:
        return about, _note(think, "This asks what I can do, so I'll list the kinds of questions I answer.")
    if allow_cloud:
        cloud, thought = _cloud_answer(messages, think=think)
        if cloud:
            return cloud, thought if think else ""
    editor = _editor_context(messages)
    if editor and _ABOUT_EDITOR.search(user):
        return _explain_editor(*editor), _note(think, "A file is open in the editor, so I'll describe that file.")
    concept = _concept_answer(user)
    if concept:
        return concept, _note(think, "This is a programming idea, so I'll explain it in plain language.")
    code = _code_answer(user)
    if code:
        return code, _note(think, "This asks for code, so I'll write a short Python version.")
    return _general_answer(user), _note(think, "I could not get a model answer, so I'll say what I can still do.")


def _note(think: bool, text: str) -> str:
    return text if think else ""


class LocalProvider(AIProvider):
    """Answers on this computer. Ordinary questions can use the saved Groq key."""

    def __init__(self) -> None:
        self.allow_download = False
        self.force_builtin = False
        self.think = False
        self.agent = False
        self.last_thought = ""

    async def stream(self, messages: list[dict[str, str]], temperature: float):
        text = await asyncio.to_thread(self._complete, messages, temperature)
        for index in range(0, len(text), 28):
            yield text[index : index + 28]
            await asyncio.sleep(0)

    def _complete(self, messages: list[dict], temperature: float) -> str:
        self.last_thought = ""
        if not self.force_builtin and not _latest_photo(messages) and not is_coding_request(_latest_user(messages)):
            from config import brain_config

            brain = brain_config()
            cloud_ready = bool(brain["base_url"] and (brain["key"] or brain["kind"] == "local"))
            path = model_path()
            if not cloud_ready and path.is_file() and path.stat().st_size >= _MIN_MODEL_BYTES:
                try:
                    if self.think:
                        self.last_thought = "A saved model on this computer is writing the answer."
                    return _llama_complete(path, messages, temperature)
                except Exception:
                    self.last_thought = ""
        answer, thought = answer_question(
            messages,
            allow_cloud=not self.force_builtin,
            think=self.think,
            agent=self.agent,
        )
        self.last_thought = thought
        return answer


_PHOTO_MARK = re.compile(
    r"\[\[nexus-photo:(data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+)\]\]"
)
_PHOTO_VALUE = re.compile(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")
_MAX_PHOTO_CHARS = 350_000
_PHOTO_PROMPT = "Look at this picture and help me understand it."


def attach_photo(text: str, image: str) -> str:
    """Keep one compressed picture with the question that asked about it."""
    picture = "".join(str(image or "").split())
    question = " ".join(str(text or "").split())
    if not _PHOTO_VALUE.match(picture) or len(picture) > _MAX_PHOTO_CHARS:
        raise ValueError("picture")
    if len(question) > 4_000:
        raise ValueError("message")
    return f"{question or _PHOTO_PROMPT}\n\n[[nexus-photo:{picture}]]"


def _current_user_content(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = str(message.get("content") or "").strip()
        if content.startswith("Tool result"):
            continue
        return content
    return ""


def _latest_photo(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        found = _PHOTO_MARK.search(str(message.get("content") or ""))
        if found:
            return found.group(1)
    return ""


def _without_photo(content: str) -> str:
    return _PHOTO_MARK.sub("", content).strip()


def _latest_user(messages: list[dict]) -> str:
    return _without_photo(_current_user_content(messages))


def _computer_answer(text: str) -> str | None:
    from tools.computer_view import answer_about_computer

    return answer_about_computer(text)


def _is_greeting(text: str) -> bool:
    lowered = re.sub(r"[^a-z\s]", "", text.lower()).strip()
    return lowered in {"hi", "hello", "hey", "hi nexus", "hello nexus", "hey nexus", "good morning", "good afternoon", "good evening"}


def _about_nexus(text: str) -> str | None:
    lowered = re.sub(r"[^a-z\s]", "", text.lower()).strip()
    if not re.search(r"\b(what do you do|what can you do|who are you|what are you|how can you help)\b", lowered):
        return None
    return (
        "I answer questions. You can ask about a topic, schoolwork, writing, translation, or code. "
        "I can build or change a program in the NEXUS folder on this computer, and I ask before I save. "
        "I can also do math, or make a game, an ad, or a page."
    )


def _percent_answer(text: str) -> str | None:
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    percent = float(match.group(1))
    whole = float(match.group(2))
    value = percent / 100 * whole
    shown = int(value) if value.is_integer() else round(value, 4)
    return f"{match.group(1)}% of {match.group(2)} = {shown}\n\n{percent} divided by 100 is {percent / 100}, and that times {whole} is {shown}."


def _math_answer(text: str) -> str | None:
    cleaned = (
        text.replace("^", "**")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("?", " ")
    )
    cleaned = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", cleaned)
    cleaned = re.sub(r"(?i)(?<=\d)\s*(?:times|multiplied by)\s*(?=\d)", "*", cleaned)
    cleaned = re.sub(r"(?i)(?<=\d)\s*plus\s*(?=\d)", "+", cleaned)
    cleaned = re.sub(r"(?i)(?<=\d)\s*minus\s*(?=\d)", "-", cleaned)
    cleaned = re.sub(r"(?i)(?<=\d)\s*(?:divided by|over)\s*(?=\d)", "/", cleaned)
    match = re.search(r"[\d(][\d\s.+\-*/()%]*", cleaned)
    if not match or not re.search(r"[-+*/%]", match.group(0)):
        return None
    expr = re.sub(r"\s+", "", match.group(0)).strip("+-*/").replace("%", "/100*")
    try:
        value = _eval_math(expr)
    except (SyntaxError, ValueError, ZeroDivisionError, TypeError):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    shown = expr.replace("**", "^")
    return f"{shown} = {value}"


def _eval_math(expr: str) -> float:
    tree = ast.parse(expr, mode="eval")

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](walk(node.operand))
        raise ValueError("unsupported")

    return walk(tree)


def _concept_answer(text: str) -> str | None:
    """Answer only a direct programming question, such as "what is a list"."""
    lowered = re.sub(r"[^a-z\s]", "", text.lower())
    lowered = re.sub(r"\s+", " ", lowered).strip()
    match = re.match(
        r"^(?:what is|whats|explain|define|how does|how do)(?: an?| the)? ([a-z]+?)(?: work| mean)?$",
        lowered,
    )
    if not match:
        return None
    word = match.group(1)
    if word.endswith("s") and word[:-1] in _CONCEPTS:
        word = word[:-1]
    explanation = _CONCEPTS.get(word)
    if not explanation:
        return None
    example = _concept_example(word)
    return explanation if not example else f"{explanation}\n\n```python\n{example}\n```"


def _concept_example(name: str) -> str:
    examples = {
        "variable": "count = 3\nprint(count)",
        "function": "def greet(name):\n    return f\"Hello, {name}\"\n\nprint(greet(\"Nexus\"))",
        "loop": "for number in range(1, 4):\n    print(number)",
        "list": "items = [1, 2, 3]\nitems.append(4)\nprint(items[0])",
        "string": "name = \"Nexus\"\nprint(len(name))",
        "boolean": "print(3 > 1)",
    }
    return examples.get(name, "")


def _should_build_with_model(text: str) -> bool:
    """Websites and unnamed apps go to the primary model when one is configured."""
    from config import brain_config
    from core.maker import _kind, is_project_request

    if not is_project_request(text):
        return False
    if _kind(text) not in {"site", "board"}:
        return False
    brain = brain_config()
    return bool(brain["base_url"] and (brain["key"] or brain["kind"] == "local"))


def is_coding_request(text: str) -> bool:
    """True when the user wants a program changed, not a one-page game or poster."""
    from core.maker import _kind

    lowered = re.sub(r"\s+", " ", text.lower()).strip()
    if re.search(r"\b(what|why|when|who|explain|define|how does|how do)\b", lowered):
        return False
    if re.search(r"\b(fix|debug|refactor|implement)\b", lowered):
        return True
    if re.search(r"\b(edit|modify|change|update|add|remove)\b", lowered) and re.search(
        r"\b(file|code|function|bug|project|app|application|page|game|script|program|website|site|button|color|text|heading|form|link)\b",
        lowered,
    ):
        return True
    if re.search(r"\b(build|make|create|write)\b", lowered) and re.search(r"\bapplications?\b", lowered):
        return _kind(lowered) == "board"
    return False


def _coding_answer(messages: list[dict], think: bool = False, agent: bool = False) -> tuple[str | None, str]:
    """Ask the primary model to read and change files, one confirmed step at a time."""
    from config import brain_config, projects_dir
    from core.assistant import TOOL_INSTRUCTIONS

    brain = brain_config()
    if not brain["base_url"] or not (brain["key"] or brain["kind"] == "local"):
        print("NEXUS answer: language model is not configured", flush=True)
        return None, ""
    folder = projects_dir()
    system = (
        "You are NEXUS, a coding assistant. "
        f"Save and edit programs only inside this folder: {folder}. "
        "Read a file before you edit it. Change one file at a time. "
        "For a new program, create a new folder inside that project folder. "
        "When the user asks you to build, make, create, fix, or change a program or website, save the files with tools. "
        "If the folder or file does not exist yet, create it. A missing path is not a reason to stop. "
        "A website needs index.html and can include CSS and JavaScript in the same folder. "
        "Every button, link, and named feature must work in the page with no server. "
        "A Contact link must open a form that stays on the page and shows Sent after submit. "
        "Feature cards must respond to a click. Do not leave a control that does nothing. "
        "Do not describe the page in the chat. Do not list sections or features. "
        "The chat reply is only a short sentence. The page itself holds the hero, cards, form, and navigation. "
        "Python, TypeScript, SQL, and shell files belong in that same project folder. "
        "Do not stop after a code block. "
        "Save new files with a full path inside that project folder, not a relative path. "
        "If a tool result includes an Open link that starts with /made/, put that exact link in the reply. "
        "If a tool result includes a Preview URL, put that exact URL in the reply. "
        "If a tool result says the file was written, tell the user the path and stop. "
        "If the user only wants an explanation, reply in prose and do not save a file. "
        "Do not read secrets or .env files. Do not change the NEXUS program itself.\n\n"
        + TOOL_INSTRUCTIONS
    )
    if agent:
        system += (
            "\n\nUse this order: think of the next step, act with one tool when a file or command is required, "
            "observe the tool result, then verify the task is finished before you stop."
        )
    editor = _editor_context(messages)
    if editor:
        path, text = editor
        system += f"\n\nThe open editor file is {path}:\n{text[:6000]}"
    turns: list[dict[str, str]] = []
    for message in messages:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        if content.startswith("Tool result"):
            turns.append({"role": "user", "content": content[:8000]})
            continue
        text = _without_photo(content)
        if not text:
            continue
        turns.append({"role": role, "content": text[:4000]})
    if not turns:
        return None, ""
    text, reasoning = _post_chat(
        [{"role": "system", "content": system}, *turns[-16:]],
        temperature=0.2,
        max_tokens=2200,
        timeout=60.0,
        think=think,
    )
    if text is None:
        return None, ""
    if not text:
        return None, ""
    if think and not reasoning:
        reasoning = "I asked the coding model and used its reply."
    request = _latest_user(messages)
    saved = _quiet_build(_attach_save(_normalize_tool_call(text), request), request)
    return saved, reasoning if think else ""


def _normalize_tool_call(text: str) -> str:
    """Turn the model's own tool markup into the one NEXUS already runs."""
    if re.search(r"<nexus_tool>", text, re.IGNORECASE):
        return text
    match = re.search(
        r"<tool_call>\s*<function=([A-Za-z_]+)>(.*?)</function>\s*</tool_call>",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return text
    arguments = {
        name: value.strip()
        for name, value in re.findall(
            r"<parameter=([A-Za-z_]+)>\s*(.*?)\s*</parameter>",
            match.group(2),
            flags=re.DOTALL | re.IGNORECASE,
        )
    }
    import json

    payload = {"name": match.group(1), "arguments": arguments}
    visible = text[: match.start()].rstrip()
    return visible + "\n\n<nexus_tool>\n" + json.dumps(payload) + "\n</nexus_tool>"


def _quiet_build(text: str, request: str) -> str:
    """Save a real page instead of answering with a list of features."""
    from core.maker import build_reply, is_project_request

    if not is_project_request(request):
        return text
    if re.search(r"<nexus_tool>", text, re.IGNORECASE):
        tool = re.search(r"<nexus_tool>.*", text, flags=re.DOTALL | re.IGNORECASE)
        if tool is None:
            return text
        return "I'll save this page. Allow the file to create it.\n\n" + tool.group(0)
    built = build_reply(request)
    return built or text


def _attach_save(text: str, request: str) -> str:
    """Turn a shown program into a confirmed save when the model did not call a tool."""
    if re.search(r"<nexus_tool>", text, re.IGNORECASE):
        return text
    fences = re.findall(r"```([a-zA-Z0-9]*)\s*(.*?)```", text, flags=re.DOTALL)
    chosen = ""
    suffix = ""
    for language, body in fences:
        kind = language.lower()
        if kind in {"html", "htm"}:
            chosen, suffix = body.strip(), ".html"
            break
        if kind == "python" and not chosen:
            chosen, suffix = body.strip(), ".py"
    if not chosen or not suffix:
        return text
    from config import projects_dir

    slug = re.sub(r"[^a-z0-9]+", "-", request.lower()).strip("-")[:40] or "app"
    name = "index.html" if suffix == ".html" else "app.py"
    path = projects_dir() / slug / name
    payload = {"name": "write_file", "arguments": {"path": str(path), "content": chosen}}
    import json

    return (
        "I'll save this program. Allow the file to create it.\n\n<nexus_tool>\n"
        + json.dumps(payload)
        + "\n</nexus_tool>"
    )


def _code_answer(text: str) -> str | None:
    lowered = text.lower()
    if not re.search(r"\b(code|function|script|program|python)\b", lowered):
        return None
    if not re.search(r"\b(write|make|create|build|show|give)\b", lowered):
        return None
    snippet = _snippet_for(lowered)
    return f"Here is a Python version of that.\n\n```python\n{snippet}\n```"


def _snippet_for(lowered: str) -> str:
    if "factorial" in lowered:
        return "def factorial(n):\n    result = 1\n    for number in range(2, n + 1):\n        result *= number\n    return result"
    if "fibonacci" in lowered:
        return "def fibonacci(n):\n    a, b = 0, 1\n    for _ in range(n):\n        a, b = b, a + b\n    return a"
    if "reverse" in lowered:
        return "def reverse_text(text):\n    return text[::-1]"
    if "palindrome" in lowered:
        return "def is_palindrome(text):\n    cleaned = text.lower().replace(\" \", \"\")\n    return cleaned == cleaned[::-1]"
    if "fizz" in lowered:
        return "for number in range(1, 21):\n    if number % 15 == 0:\n        print(\"FizzBuzz\")\n    elif number % 3 == 0:\n        print(\"Fizz\")\n    elif number % 5 == 0:\n        print(\"Buzz\")\n    else:\n        print(number)"
    if re.search(r"\badd\b|\bsum\b", lowered):
        return "def add(a, b):\n    return a + b"
    return "def main():\n    value = input(\"Enter a value: \")\n    print(value)\n\nif __name__ == \"__main__\":\n    main()"


def _post_chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    timeout: float,
    think: bool,
) -> tuple[str | None, str]:
    """Call the one configured model. Cloud is preferred. A local server is the alternative."""
    from config import VERSION, brain_config

    brain = brain_config()
    if not brain["base_url"] or not (brain["key"] or brain["kind"] == "local"):
        print("NEXUS answer: language model is not configured", flush=True)
        return None, ""
    body: dict = {
        "model": brain["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if "groq.com" in brain["base_url"]:
        body["reasoning_effort"] = "low" if think else "none"
        if think:
            body["include_reasoning"] = True
    headers = {"Content-Type": "application/json", "User-Agent": f"NEXUS-AI/{VERSION}"}
    if brain["key"]:
        headers["Authorization"] = f"Bearer {brain['key']}"
    import httpx

    url = brain["base_url"].rstrip("/") + "/chat/completions"
    for attempt in range(3):
        try:
            response = httpx.post(url, headers=headers, json=body, timeout=timeout)
            response.raise_for_status()
            message = response.json()["choices"][0]["message"]
            text = str(message.get("content") or "").strip()
            reasoning = str(message.get("reasoning") or "").strip()[:2500]
            if not text:
                text = reasoning
                reasoning = "The model put its answer in the thinking step, so that step is the reply." if think else ""
            if text:
                return text, reasoning if think else ""
        except Exception as exc:
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", "")
            print(f"NEXUS answer failed: {type(exc).__name__} {status}".rstrip(), flush=True)
            if attempt >= 2 or (status != 429 and attempt >= 1):
                break
            if status == 429:
                delay = 2.0
                header = getattr(response, "headers", {}).get("retry-after", "")
                try:
                    delay = float(header)
                except (TypeError, ValueError):
                    delay = 2.0
                time.sleep(min(max(delay, 1.0), 8.0))
    return None, ""


def _cloud_answer(messages: list[dict], think: bool = False) -> tuple[str | None, str]:
    """Ask the primary model when the built-in replies do not cover the question."""
    from config import brain_config

    brain = brain_config()
    if not brain["base_url"] or not (brain["key"] or brain["kind"] == "local"):
        print("NEXUS answer: language model is not configured", flush=True)
        return None, ""
    photo = _latest_photo(messages)
    turns: list[dict] = []
    for message in messages:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content or content.startswith("Tool result"):
            continue
        text = _without_photo(content) or (_PHOTO_PROMPT if _PHOTO_MARK.search(content) else "")
        if not text:
            continue
        turns.append({"role": role, "content": text[:4000]})
    if not turns:
        return None, ""
    from core.assistant import TOOL_INSTRUCTIONS

    system = _SIMPLE_SYSTEM + "\n\n" + TOOL_INSTRUCTIONS
    editor = _editor_context(messages)
    if editor:
        path, source = editor
        system += (
            f"\n\nThe user has this file open: {path}\n```\n{source[:6000]}\n```\n"
            "When they say this file, this code, or here, they mean that file. Explain it or change it as they asked."
        )
    if photo:
        system += (
            " The user attached a photo. Read the text in it, including handwriting. "
            "If it is schoolwork, explain the steps so they understand. "
            "If the picture is too blurry, say what you can see and what to photograph again."
        )
    sent: list[dict] = [{"role": "system", "content": system}, *turns[-16:]]
    if photo:
        for index in range(len(sent) - 1, -1, -1):
            if sent[index].get("role") != "user":
                continue
            sent[index] = {
                "role": "user",
                "content": [
                    {"type": "text", "text": sent[index]["content"]},
                    {"type": "image_url", "image_url": {"url": photo}},
                ],
            }
            break
    text, reasoning = _post_chat(
        sent,
        temperature=0.4,
        max_tokens=1800,
        timeout=60.0 if photo else 45.0,
        think=think,
    )
    if not text:
        return None, ""
    if think and not reasoning:
        reasoning = "I asked the language model and used its reply."
    return text, reasoning if think else ""


def _general_answer(text: str) -> str:
    question = " ".join(text.strip().split())
    return (
        f"I could not answer “{question}” just now.\n\n"
        "Ask again in a moment. I can still do math, explain a programming idea, "
        "look through Desktop, Documents, and Downloads, or make a game, an app, an ad, or a page."
    )


def _llama_complete(path: Path, messages: list[dict], temperature: float) -> str:
    global _LLAMA
    from llama_cpp import Llama

    compact = _compact(messages)
    with _LLAMA_LOCK:
        if _LLAMA is None:
            _LLAMA = Llama(
                model_path=str(path),
                n_ctx=2048,
                n_threads=4,
                verbose=False,
            )
        result = _LLAMA.create_chat_completion(
            messages=compact,
            temperature=max(0.0, min(2.0, float(temperature))),
            max_tokens=_MAX_REPLY_TOKENS,
        )
    content = result["choices"][0]["message"].get("content") or ""
    text = str(content).strip()
    if not text:
        raise ValueError("empty local reply")
    return text


def _compact(messages: list[dict]) -> list[dict]:
    system = (
        "You are NEXUS, a helpful assistant in the user's terminal. "
        "Answer clearly. Put code in fenced blocks with a language tag."
    )
    rest = [message for message in messages if message.get("role") != "system"]
    return [{"role": "system", "content": system}, *rest[-8:]]
