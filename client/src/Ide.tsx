import { ChangeEvent, FormEvent, useEffect, useRef, useState } from "react";

type Turn = {
  status: string;
  reply: string;
  thinking: string;
  notices: { kind: string; text: string }[];
  outputs: { title: string; text: string }[];
  steps: { phase: string; text: string; status: string }[];
  pending: { title: string; detail: string; allow_all: boolean } | null;
  error: string;
  hint: string;
};

type SessionItem = { id: number; title: string; messages: number };

type State = {
  provider: string;
  model: string;
  models?: string[];
  session_id?: number;
  sessions?: SessionItem[];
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
  steps: [],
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

const photoMark = /\[\[nexus-photo:(data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+)\]\]/;

function compressImage(image: CanvasImageSource, width: number, height: number) {
  const longest = Math.max(width, height) || 1;
  let scale = longest > 1280 ? 1280 / longest : 1;
  let quality = 0.72;
  let url = "";
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const pen = canvas.getContext("2d");
    if (!pen) return "";
    pen.drawImage(image, 0, 0, canvas.width, canvas.height);
    url = canvas.toDataURL("image/jpeg", quality);
    if (url.length <= 320000) return url;
    quality = Math.max(0.32, quality - 0.12);
    scale *= 0.75;
  }
  return url.length <= 320000 ? url : "";
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <pre className="codeblock">
      <span>
        {language || "code"}
        <button
          type="button"
          onClick={() => {
            navigator.clipboard.writeText(code).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1200);
            }).catch(() => setCopied(false));
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </span>
      <code>{code.replace(/\n$/, "")}</code>
    </pre>
  );
}

function RichText({ text }: { text: string }) {
  const chunks = text.split("```");
  return (
    <>
      {chunks.map((chunk, index) => {
        if (index % 2 === 1) {
          const breakAt = chunk.indexOf("\n");
          const language = breakAt === -1 ? "" : chunk.slice(0, breakAt).trim();
          const code = breakAt === -1 ? chunk : chunk.slice(breakAt + 1);
          return <CodeBlock key={index} language={language} code={code} />;
        }
        return chunk.split(/\n{2,}/).filter(Boolean).map((paragraph, paragraphIndex) => (
          <p key={`${index}-${paragraphIndex}`}>
            {paragraph.split(/(`[^`]+`)/).map((part, partIndex) =>
              part.startsWith("`") && part.endsWith("`") ? <code key={partIndex}>{part.slice(1, -1)}</code> : part.replace(/\*\*/g, ""),
            )}
          </p>
        ));
      })}
    </>
  );
}

function MessageBody({ content, rich }: { content: string; rich?: boolean }) {
  const photo = content.match(photoMark);
  const text = content.replace(photoMark, "").trim();
  const preview = previewLink(text);
  const picture = photo ? <img className="shot" alt="Photo sent to NEXUS" src={photo[1]} /> : null;
  const show = (value: string) => (rich ? <RichText text={value} /> : <p>{value}</p>);
  if (!preview) {
    return (
      <>
        {text ? show(text) : null}
        {picture}
      </>
    );
  }
  const [before, after] = text.split(preview);
  return (
    <>
      <p>
        {before}
        <a href={preview} target="_blank" rel="noreferrer">
          Open it
        </a>
        {after}
      </p>
      {picture}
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
  const [agent, setAgent] = useState(() => localStorage.getItem("nexus-agent") === "1");
  const [titleDraft, setTitleDraft] = useState("");
  const [thoughts, setThoughts] = useState<Record<number, string>>({});
  const [photo, setPhoto] = useState("");
  const [photoError, setPhotoError] = useState("");
  const [cameraOn, setCameraOn] = useState(false);
  const gutter = useRef<HTMLPreElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const photoInput = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const tab = tabs.find((item) => item.path === active);

  useEffect(() => {
    api("/api/state").then(async (response) => {
      if (response.ok) setState(await response.json());
    });
  }, []);

  useEffect(() => {
    const current = (state?.sessions || []).find((item) => item.id === state?.session_id);
    setTitleDraft(current?.title || "");
  }, [state?.session_id]);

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

  function stopCamera() {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    setCameraOn(false);
  }

  useEffect(() => () => stopCamera(), []);

  useEffect(() => {
    const video = videoRef.current;
    const stream = streamRef.current;
    if (!cameraOn || !video || !stream) return;
    video.srcObject = stream;
    video.play().catch(() => undefined);
  }, [cameraOn]);

  async function openCamera() {
    setPhotoError("");
    if (!navigator.mediaDevices?.getUserMedia) {
      photoInput.current?.click();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" } },
      });
      streamRef.current = stream;
      setCameraOn(true);
    } catch {
      photoInput.current?.click();
    }
  }

  function usePicture(shot: string) {
    if (!shot) {
      setPhotoError("That photo is too large. Move closer and try again.");
      return;
    }
    setPhoto(shot);
    setPhotoError("");
  }

  function takePicture() {
    const video = videoRef.current;
    if (!video || !video.videoWidth) return;
    usePicture(compressImage(video, video.videoWidth, video.videoHeight));
    stopCamera();
  }

  function onPhotoFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setPhotoError("Choose a picture.");
      return;
    }
    const image = new Image();
    const url = URL.createObjectURL(file);
    image.onload = () => {
      URL.revokeObjectURL(url);
      usePicture(compressImage(image, image.naturalWidth, image.naturalHeight));
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      setPhotoError("That picture could not be opened.");
    };
    image.src = url;
  }

  async function watch(request: Promise<Response>) {
    let finished = false;
    const result = request.then(async (response) => {
      finished = true;
      return response.json();
    });
    while (!finished) {
      await new Promise((resolve) => setTimeout(resolve, 350));
      if (finished) break;
      try {
        const snapshot = await (await api("/api/turn")).json();
        setState(snapshot);
        rememberThought(snapshot);
      } catch {
        break;
      }
    }
    const data = await result;
    if (data?.turn) await follow(data);
    return data;
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = message.trim();
    if ((!text && !photo) || busy) return;
    const sentPhoto = photo;
    setMessage("");
    setPhoto("");
    setBusy(true);
    setWaiting(true);
    setThinkingNow(think);
    const body: { message: string; think: boolean; agent: boolean; image?: string; file?: { path: string; content: string } } = {
      message: text,
      think,
      agent,
    };
    if (sentPhoto) body.image = sentPhoto;
    if (tab) body.file = { path: tab.path, content: tab.content.slice(0, 12000) };
    try {
      const data = await watch(api("/api/chat", body));
      if (data.error && !data.turn) {
        setPhoto(sentPhoto);
        setPhotoError(data.error);
        setBusy(false);
        return;
      }
    } catch {
      setPhoto(sentPhoto);
      setBusy(false);
    } finally {
      setWaiting(false);
      setThinkingNow(false);
    }
  }

  async function choose(choice: string) {
    setBusy(true);
    await watch(api("/api/confirm", { choice }));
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
            className={agent ? "mode on" : "mode"}
            aria-pressed={agent}
            title="Let NEXUS plan, use tools, and check the result"
            onClick={() => {
              const next = !agent;
              setAgent(next);
              localStorage.setItem("nexus-agent", next ? "1" : "0");
            }}
          >
            Agent
          </button>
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
        <div className="chat-body">
        <aside className="sessions">
          <p>Conversations</p>
          <input
            aria-label="Conversation name"
            value={titleDraft}
            onChange={(event) => setTitleDraft(event.target.value)}
            onBlur={async () => {
              const title = titleDraft.trim();
              if (!state?.session_id || !title) return;
              setState(await (await api("/api/session", { id: state.session_id, title })).json());
            }}
          />
          {(state?.sessions || []).map((item) => (
            <button
              key={item.id}
              type="button"
              className={item.id === state?.session_id ? "on" : ""}
              disabled={busy}
              onClick={async () => {
                if (item.id === state?.session_id) return;
                setThoughts({});
                setState(await (await api("/api/session/open", { id: item.id })).json());
              }}
            >
              {item.title}
            </button>
          ))}
          <label>
            Model
            <select
              value={state?.model || ""}
              disabled={busy}
              onChange={async (event) => {
                setState(await (await api("/api/model", { model: event.target.value })).json());
              }}
            >
              {(state?.models || [state?.model || "qwen/qwen3.8-27b"]).map((model) => (
                <option key={model} value={model}>{model}</option>
              ))}
            </select>
          </label>
        </aside>
        <div className="chat-main">
        <div className="log" ref={logRef}>
          {messages.length === 0 && turn.status === "idle" ? (
            <p className="tree-note">Ask a question, take a photo, or ask NEXUS to build or change a program. It asks before it saves a file.</p>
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
              <MessageBody content={item.content} rich={item.role === "assistant"} />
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
              <MessageBody content={turn.reply} rich />
            </article>
          ) : null}
          {turn.error ? <p className="error">{turn.hint ? `${turn.error} ${turn.hint}` : turn.error}</p> : null}
        </div>
        {turn.steps?.length ? (
          <ol className="steps">
            {turn.steps.map((step, index) => (
              <li key={`${step.phase}-${index}`} className={step.status === "failed" ? "failed" : ""}>
                <b>{step.phase}</b> {step.text}
              </li>
            ))}
          </ol>
        ) : null}
        {photo ? (
          <div className="photo-preview">
            <img alt="Photo ready to send" src={photo} />
            <span>Photo ready</span>
            <button type="button" className="quiet" onClick={() => setPhoto("")} disabled={busy}>
              Remove
            </button>
          </div>
        ) : null}
        {photoError ? <p className="error photo-error">{photoError}</p> : null}
        <form className="composer" onSubmit={send}>
          <input ref={photoInput} className="photo-file" type="file" accept="image/*" onChange={onPhotoFile} />
          <button type="button" className="photo" disabled={busy} onClick={openCamera}>
            Photo
          </button>
          <textarea
            value={message}
            placeholder={photo ? "Ask about this photo" : tab ? `Ask about ${tab.name}` : "Ask NEXUS something"}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <button type="submit" disabled={busy || (!message.trim() && !photo)}>
            Send
          </button>
        </form>
        {busy && !turn.pending ? <p className="wait-note">NEXUS is answering. Send turns back on when it finishes.</p> : null}
        </div>
        </div>
      </section>
      {cameraOn ? (
        <div className="modal">
          <div>
            <h2>Take a picture</h2>
            <video ref={videoRef} autoPlay playsInline muted />
            <button type="button" onClick={takePicture}>
              Take picture
            </button>
            <button
              type="button"
              onClick={() => {
                stopCamera();
                photoInput.current?.click();
              }}
            >
              Choose a saved photo
            </button>
            <button type="button" onClick={stopCamera}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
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
