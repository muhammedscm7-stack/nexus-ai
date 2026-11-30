import { FormEvent, useEffect, useRef, useState } from "react";

type Turn = {
  status: string;
  reply: string;
  thinking: string;
  notices: { kind: string; text: string }[];
  outputs: { title: string; text: string }[];
  pending: { title: string; detail: string; allow_all: boolean } | null;
  error: string;
  hint: string;
};

type State = {
  provider: string;
  model: string;
  messages: { role: string; content: string }[];
  turn: Turn;
  error?: string;
};

type Tab = { path: string; name: string; content: string; saved: string };

const emptyTurn: Turn = {
  status: "idle",
  reply: "",
  thinking: "",
  notices: [],
  outputs: [],
  pending: null,
  error: "",
  hint: "",
};

function authHeaders(): HeadersInit {
  const token = localStorage.getItem("nexus-token") || "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function api(url: string, body?: unknown): Promise<Response> {
  return fetch(url, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function previewLink(content: string) {
  const match = content.match(/\/made\/[a-z0-9-]+\/?/);
  if (!match) return "";
  return match[0].endsWith("/") ? match[0] : `${match[0]}/`;
}

function MessageBody({ content }: { content: string }) {
  const preview = previewLink(content);
  if (!preview) return <p>{content}</p>;
  const [before, after] = content.split(preview);
  return (
    <>
      <p>
        {before}
        <a href={preview} target="_blank" rel="noreferrer">
          Open it
        </a>
        {after}
      </p>
      <iframe className="preview" title="Built by NEXUS" src={preview} sandbox="allow-scripts" />
    </>
  );
}

function fileKind(name: string) {
  const ext = name.split(".").pop()?.toLowerCase() || "";
  if (["py"].includes(ext)) return "py";
  if (["ts", "tsx", "js", "jsx"].includes(ext)) return "code";
  if (["json"].includes(ext)) return "json";
  if (["md", "txt"].includes(ext)) return "doc";
  if (["css", "html"].includes(ext)) return "web";
  if (["bat", "ps1", "cmd"].includes(ext)) return "shell";
  return "file";
}

export function Ide({ onSignOut }: { onSignOut: () => void }) {
  const [panel, setPanel] = useState<"all" | "chat">("all");
  const [tabs, setTabs] = useState<Tab[]>([]);
  const [active, setActive] = useState("");
  const [fileError, setFileError] = useState("");
  const [savedNote, setSavedNote] = useState("");
  const [state, setState] = useState<State | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [thinkingNow, setThinkingNow] = useState(false);
  const [think, setThink] = useState(() => localStorage.getItem("nexus-think") === "1");
  const [thoughts, setThoughts] = useState<Record<number, string>>({});
  const gutter = useRef<HTMLPreElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const tab = tabs.find((item) => item.path === active);

  useEffect(() => {
    api("/api/state").then(async (response) => {
      if (response.ok) setState(await response.json());
    });
  }, []);

  function updateContent(content: string) {
    setTabs((current) => current.map((item) => (item.path === active ? { ...item, content } : item)));
    setSavedNote("");
  }

  async function save() {
    if (!tab || tab.content === tab.saved) return;
    const response = await api("/api/file", { path: tab.path, content: tab.content });
    const data = await response.json();
    if (!response.ok) {
      setFileError(data.error || "Could not save.");
      return;
    }
    setTabs((current) => current.map((item) => (item.path === tab.path ? { ...item, saved: item.content } : item)));
    setSavedNote("Saved");
  }

  function rememberThought(data: State) {
    const text = data.turn?.thinking || "";
    if (!text) return;
    setThinkingNow(false);
    const rows = data.messages || [];
    for (let index = rows.length - 1; index >= 0; index -= 1) {
      if (rows[index].role === "assistant") {
        setThoughts((current) => ({ ...current, [index]: text }));
        return;
      }
    }
  }

  async function follow(data: State) {
    setState(data);
    rememberThought(data);
    let turn = data.turn || emptyTurn;
    while (turn.status === "running") {
      await new Promise((resolve) => setTimeout(resolve, 300));
      const next = await (await api("/api/turn")).json();
      setState(next);
      rememberThought(next);
      turn = next.turn || emptyTurn;
    }
    setBusy(turn.status === "confirm");
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = message.trim();
    if (!text || busy) return;
    setMessage("");
    setBusy(true);
    setWaiting(true);
    setThinkingNow(think);
    const body: { message: string; think: boolean; file?: { path: string; content: string } } = { message: text, think };
    if (tab) body.file = { path: tab.path, content: tab.content.slice(0, 12000) };
    try {
      await follow(await (await api("/api/chat", body)).json());
    } catch {
      setBusy(false);
    } finally {
      setWaiting(false);
      setThinkingNow(false);
    }
  }

  async function choose(choice: string) {
    setBusy(true);
    await follow(await (await api("/api/confirm", { choice })).json());
  }

  const turn = state?.turn || emptyTurn;
  const messages = state?.messages || [];
  const lines = (tab?.content || "").split("\n");

  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [messages, turn.reply, turn.thinking, turn.error, busy, waiting, thoughts]);

  return (
    <div className={`ide panel-${panel}`}>
      <nav className="activity">
        <p className="mark" aria-hidden="true">N</p>
        <button type="button" className={panel === "chat" ? "on" : ""} aria-label="Chat" title="Chat" onClick={() => setPanel(panel === "chat" ? "all" : "chat")}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5.5A2.5 2.5 0 0 1 7.5 3h9A2.5 2.5 0 0 1 19 5.5v8A2.5 2.5 0 0 1 16.5 16H9l-4 4v-14.5Z" /></svg>
        </button>
        <button type="button" className="quiet" aria-label="Sign out" title="Sign out" onClick={onSignOut}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 4H6.5A2.5 2.5 0 0 0 4 6.5v11A2.5 2.5 0 0 0 6.5 20H10M10 12h10m0 0-3.5-3.5M20 12l-3.5 3.5" /></svg>
        </button>
      </nav>
      <section className="editor">
        <div className="tabs">
          {tabs.length === 0 ? <span className="tab idle">No file open</span> : null}
          {tabs.map((item) => (
            <button key={item.path} type="button" className={item.path === active ? "tab on" : "tab"} onClick={() => setActive(item.path)}>
              <i className={fileKind(item.name)} />
              {item.name}
              {item.content !== item.saved ? <b className="dirty" /> : null}
              <span
                aria-label="Close"
                onClick={(event) => {
                  event.stopPropagation();
                  setTabs((current) => {
                    const next = current.filter((tabItem) => tabItem.path !== item.path);
                    if (active === item.path) setActive(next[0]?.path || "");
                    return next;
                  });
                }}
              >
                ×
              </span>
            </button>
          ))}
          <button type="button" className="save" disabled={!tab || tab.content === tab.saved} onClick={save}>
            Save
          </button>
        </div>
        {tab ? (
          <div className="code">
            <pre ref={gutter}>{lines.map((_, index) => String(index + 1)).join("\n")}</pre>
            <textarea
              value={tab.content}
              spellCheck={false}
              onChange={(event) => updateContent(event.target.value)}
              onScroll={(event) => {
                if (gutter.current) gutter.current.scrollTop = event.currentTarget.scrollTop;
              }}
              onKeyDown={(event) => {
                if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
                  event.preventDefault();
                  save();
                }
              }}
            />
          </div>
        ) : (
          <div className="empty">
            <p className="mark">N</p>
            <h1>NEXUS AI</h1>
            <p>Ask the chat to build a game, an app, or a page. It saves a file you can open.</p>
          </div>
        )}
        <footer>
          <span>{fileError || (tab ? tab.path : "Editor · Chat")}</span>
          <span>{savedNote || (state ? `${state.provider} · ${state.model}` : "NEXUS")}</span>
        </footer>
      </section>
      <section className="chatpane">
        <header>
          <span>Chat</span>
          <em>{tab ? tab.name : "No file"}</em>
          <button
            type="button"
            className={think ? "think on" : "think"}
            aria-pressed={think}
            title="Show how NEXUS reaches the answer"
            onClick={() => {
              const next = !think;
              setThink(next);
              localStorage.setItem("nexus-think", next ? "1" : "0");
            }}
          >
            Think
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setThoughts({});
              setState(await (await api("/api/new", {})).json());
            }}
          >
            New
          </button>
        </header>
        <div className="log" ref={logRef}>
          {messages.length === 0 && turn.status === "idle" ? (
            <p className="tree-note">Ask for a game, an app, or a website. You still approve the file before it is saved.</p>
          ) : null}
          {messages.map((item, index) => (
            <article key={index} className={item.role}>
              {item.role === "assistant" && thoughts[index] ? (
                <details className="thought" open>
                  <summary>Thinking</summary>
                  <p>{thoughts[index]}</p>
                </details>
              ) : null}
              <span>{item.role === "user" ? "YOU" : "NEXUS"}</span>
              <MessageBody content={item.content} />
            </article>
          ))}
          {thinkingNow ? (
            <article className="assistant">
              <details className="thought" open>
                <summary>Thinking</summary>
                <p>Thinking…</p>
              </details>
            </article>
          ) : null}
          {turn.reply && messages.at(-1)?.content !== turn.reply ? (
            <article className="assistant">
              <span>NEXUS</span>
              <MessageBody content={turn.reply} />
            </article>
          ) : null}
          {turn.error ? <p className="error">{turn.hint ? `${turn.error} ${turn.hint}` : turn.error}</p> : null}
        </div>
        <form className="composer" onSubmit={send}>
          <textarea
            value={message}
            placeholder={tab ? `Ask about ${tab.name}` : "Ask NEXUS something"}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <button type="submit" disabled={busy}>
            Send
          </button>
        </form>
        {busy && !turn.pending ? <p className="wait-note">NEXUS is answering. Send turns back on when it finishes.</p> : null}
      </section>
      {turn.pending ? (
        <div className="modal">
          <div>
            <h2>{turn.pending.title}</h2>
            <pre>{turn.pending.detail}</pre>
            <button type="button" onClick={() => choose("yes")}>
              Allow
            </button>
            {turn.pending.allow_all ? (
              <button type="button" onClick={() => choose("all")}>
                Allow new files in this reply
              </button>
            ) : null}
            <button type="button" onClick={() => choose("no")}>
              Don't allow
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
