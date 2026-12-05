"""Make a saved website's visible controls do something."""

from __future__ import annotations

import re

_SHIM = """
<script data-nexus-fix>
try { localStorage.getItem("nexus-probe"); }
catch (error) {
  const memory = {};
  const store = {
    getItem(key) { return Object.prototype.hasOwnProperty.call(memory, key) ? memory[key] : null; },
    setItem(key, value) { memory[key] = String(value); },
    removeItem(key) { delete memory[key]; },
    clear() { Object.keys(memory).forEach((key) => delete memory[key]); },
    key(index) { return Object.keys(memory)[index] || null; },
    get length() { return Object.keys(memory).length; }
  };
  try { Object.defineProperty(window, "localStorage", { configurable: true, get() { return store; } }); }
  catch (ignored) {}
}
</script>
"""

_SCRIPT = """
<script data-nexus-fix>
document.querySelectorAll('a[href^="#"]').forEach((link) => {
  link.addEventListener("click", (event) => {
    const id = (link.getAttribute("href") || "").slice(1);
    const target = id && document.getElementById(id);
    if (!target) return;
    event.preventDefault();
    target.scrollIntoView({behavior: "smooth", block: "start"});
  });
});
document.querySelectorAll(".card").forEach((card) => {
  card.style.cursor = "pointer";
  card.addEventListener("click", () => {
    document.querySelectorAll(".card").forEach((item) => { item.style.outline = ""; });
    card.style.outline = "2px solid #38bdf8";
    const title = card.querySelector("h3, h2");
    let note = document.getElementById("picked");
    if (!note) {
      note = document.createElement("p");
      note.id = "picked";
      (card.parentElement || document.body).appendChild(note);
    }
    note.textContent = title ? "Selected: " + title.textContent : "Selected";
  });
});
document.querySelectorAll("button").forEach((button) => {
  if (button.closest("form") || button.hasAttribute("data-key") || button.getAttribute("onclick") || button.onclick) return;
  button.addEventListener("click", () => {
    const label = (button.textContent || "Button").trim();
    let note = document.getElementById("picked");
    if (!note) {
      note = document.createElement("p");
      note.id = "picked";
      (button.parentElement || document.body).appendChild(note);
    }
    note.textContent = label + " is on.";
  });
});
document.querySelectorAll("[data-key]").forEach((button) => {
  const key = button.getAttribute("data-key");
  const fire = (type) => document.dispatchEvent(new KeyboardEvent(type, {key, bubbles: true}));
  button.addEventListener("pointerdown", (event) => { event.preventDefault(); fire("keydown"); });
  const release = () => fire("keyup");
  button.addEventListener("pointerup", release);
  button.addEventListener("pointercancel", release);
  button.addEventListener("pointerleave", release);
});
document.querySelectorAll("form").forEach((form) => {
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    let sent = form.querySelector("[data-sent]");
    if (!sent) {
      sent = document.createElement("p");
      sent.setAttribute("data-sent", "1");
      form.appendChild(sent);
    }
    const name = form.querySelector("input");
    const who = name && name.value.trim();
    sent.textContent = who ? "Sent, " + who + "." : "Sent.";
    form.reset();
  });
});
</script>
"""

_FORM = """
<form id="contact-form">
  <h2>Contact</h2>
  <p><input name="name" placeholder="Your name"></p>
  <p><textarea name="message" placeholder="Message"></textarea></p>
  <p><button type="submit">Send</button></p>
</form>
"""


def activate_html(content: str) -> str:
    """Keep buttons, forms, and saved notes working inside the chat preview."""
    if not re.search(r"<html[\s>]", content, re.IGNORECASE):
        return content
    if "data-nexus-fix" in content:
        return content
    updated = content
    mentions_contact = re.search(r"href=[\"']#contact[\"']", updated, re.IGNORECASE) or re.search(
        r"id=[\"']contact[\"']", updated, re.IGNORECASE
    )
    if re.search(r"<canvas[\s>]", updated, re.IGNORECASE) and "data-key" not in updated:
        pad = (
            '<div class="pad">'
            '<button type="button" data-key="ArrowLeft">Left</button>'
            '<button type="button" data-key="ArrowRight">Right</button>'
            '<button type="button" data-key="ArrowUp">Up</button>'
            '<button type="button" data-key="ArrowDown">Down</button>'
            '<button type="button" data-key=" ">Jump</button>'
            '<button type="button" data-key="r">Restart</button>'
            "</div>"
        )
        updated = re.sub(r"<canvas", pad + "<canvas", updated, count=1, flags=re.IGNORECASE)
    if mentions_contact and not re.search(r"<form[\s>]", updated, re.IGNORECASE):
        if re.search(r"</footer>", updated, re.IGNORECASE):
            updated = re.sub(r"</footer>", _FORM + "</footer>", updated, count=1, flags=re.IGNORECASE)
        else:
            updated = re.sub(r"</body>", _FORM + "</body>", updated, count=1, flags=re.IGNORECASE)
    if re.search(r"</head>", updated, re.IGNORECASE):
        updated = re.sub(r"</head>", _SHIM + "</head>", updated, count=1, flags=re.IGNORECASE)
    elif re.search(r"<body[^>]*>", updated, re.IGNORECASE):
        updated = re.sub(r"<body[^>]*>", lambda match: match.group(0) + _SHIM, updated, count=1, flags=re.IGNORECASE)
    if re.search(r"</body>", updated, re.IGNORECASE):
        return re.sub(r"</body>", _SCRIPT + "</body>", updated, count=1, flags=re.IGNORECASE)
    return updated + _SHIM + _SCRIPT
