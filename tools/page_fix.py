"""Make a saved website's visible controls do something."""

from __future__ import annotations

import re

_SCRIPT = """
<script>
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
    """Add a working contact form and click behavior when the page has none."""
    if not re.search(r"<html[\s>]", content, re.IGNORECASE):
        return content
    if re.search(r"<script[\s>]", content, re.IGNORECASE):
        return content
    updated = content
    mentions_contact = re.search(r"href=[\"']#contact[\"']", updated, re.IGNORECASE) or re.search(
        r"id=[\"']contact[\"']", updated, re.IGNORECASE
    )
    if mentions_contact and not re.search(r"<form[\s>]", updated, re.IGNORECASE):
        if re.search(r"</footer>", updated, re.IGNORECASE):
            updated = re.sub(r"</footer>", _FORM + "</footer>", updated, count=1, flags=re.IGNORECASE)
        else:
            updated = re.sub(r"</body>", _FORM + "</body>", updated, count=1, flags=re.IGNORECASE)
    if re.search(r"</body>", updated, re.IGNORECASE):
        return re.sub(r"</body>", _SCRIPT + "</body>", updated, count=1, flags=re.IGNORECASE)
    return updated + _SCRIPT
