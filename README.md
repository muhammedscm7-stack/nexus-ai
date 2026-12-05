# NEXUS AI

NEXUS AI is a terminal assistant for Windows Command Prompt, PowerShell, and the VS Code terminal. You talk to it the way you would talk to a chat app: ask questions, work through problems, write and debug code, and keep the conversation going. History and approved memories stay on your machine in a local SQLite database.

```
NEXUS AI
Your intelligent terminal companion.

[YOU] Hello Nexus!

[NEXUS] Hello. How can I help you today?
```

## What it can do

- Answer questions, explain difficult ideas in plain language, and keep a natural conversation
- Show the steps for math and schoolwork
- Write, summarize, and translate text, and help brainstorm
- Explain, write, fix, and improve code, with syntax highlighting in the terminal
- Create and edit files and folders after you confirm
- Run a shell command only after showing it to you and waiting for approval
- Remember preferences you approve, and pick up the last conversation the next time you launch it

## Requirements

- Windows 10 or later
- Python 3.10 or newer

The default Nexus provider runs on this computer and does not need an API key.

## Install

Open a terminal in the `nexus-ai` folder.

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Command Prompt:

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env
```

VS Code: open the `nexus-ai` folder, choose **Terminal → New Terminal**, then run the PowerShell or Command Prompt steps above. The VS Code terminal uses the same app.

If `python` opens the Microsoft Store instead of running Python, install Python 3.12 from [python.org](https://www.python.org/downloads/windows/) and enable **Add python.exe to PATH**. You can also turn off the `python.exe` app execution alias under **Settings → Apps → Advanced app settings → App execution aliases**.

## Configure an optional cloud provider

The default provider is Nexus. It runs on this computer and does not ask for an API key. Cloud providers are optional. If you switch to one in `/settings`, that provider can use a key in `.env`. NEXUS does not print the key.

Edit `.env` in the `nexus-ai` folder only if you want OpenAI, Groq, OpenRouter, or another server. The key stays in that file. NEXUS reads it when it talks to that provider and does not print it.

OpenAI:

```env
NEXUS_PROVIDER=openai
NEXUS_API_KEY=your-key-here
```

Groq:

```env
NEXUS_PROVIDER=groq
NEXUS_API_KEY=your-key-here
```

OpenRouter:

```env
NEXUS_PROVIDER=openrouter
NEXUS_API_KEY=your-key-here
```

Ollama does not need a key. Start Ollama, pull a model, and point NEXUS at it:

```powershell
ollama pull llama3.2
```

```env
NEXUS_PROVIDER=ollama
NEXUS_MODEL=llama3.2
```

A custom OpenAI-compatible server:

```env
NEXUS_PROVIDER=custom
NEXUS_BASE_URL=http://127.0.0.1:8000/v1
NEXUS_MODEL=your-model
NEXUS_API_KEY=
```

You can change the provider, model, style, temperature, memory, and key later with `/settings` and `/model`. The key is typed with hidden input and saved to `.env`. Other preferences are saved in `data/settings.json`.

| Provider | Default model | Key variable |
| --- | --- | --- |
| Nexus | `nexus-local` | none |
| OpenAI | `gpt-4o-mini` | `NEXUS_API_KEY` or `OPENAI_API_KEY` |
| Groq | `openai/gpt-oss-20b` | `NEXUS_API_KEY` or `GROQ_API_KEY` |
| OpenRouter | `openai/gpt-4o-mini` | `NEXUS_API_KEY` or `OPENROUTER_API_KEY` |
| Ollama | `llama3.2` | none |
| Custom | `gpt-4o-mini` | `NEXUS_API_KEY` if the server requires one |

On the first launch, `NEXUS_PROVIDER`, `NEXUS_MODEL`, `NEXUS_BASE_URL`, `NEXUS_TEMPERATURE`, `NEXUS_STYLE`, and `NEXUS_MEMORY` seed the settings. After that, `/settings` is what NEXUS uses. The API key is always read from `.env` or the process environment.

## Web assistant

From the `nexus-ai` folder, with the virtual environment active:

```powershell
python -m web.server
```

Open http://127.0.0.1:4000 and sign in. The password is written to `data/sign-in.txt` the first time the server starts. Leave that window open.

**New** starts another conversation. **Agent** makes NEXUS plan a task, use a tool when one is needed, and show Think, Act, Observe, and Verify. **Think** shows how an answer was chosen. Replies can include Markdown and a Copy button on code blocks. The key already stored in `.env` or `NEXUS_API_KEY` is used for answers. The key is not shown in the page.

Built pages, photos, and file confirmation stay in the same chat. A game, ad, poster, or dashboard is still one page you allow before it is saved. A website or program is built in the NEXUS folder on the Desktop, after you allow each file. An HTML file also starts a preview at `http://127.0.0.1` on a free port. Open that address in the browser. The preview listens on this computer only.

## Primary model

NEXUS uses one model for answers and for building software. Set it in `.env`:

```powershell
NEXUS_API_KEY=your-key-here
NEXUS_MODEL=qwen/qwen3.8-27b
NEXUS_BASE_URL=https://api.groq.com/openai/v1
```

Leave `NEXUS_BASE_URL` empty to use Groq with `NEXUS_API_KEY`. To use a local server instead, leave the cloud key empty and set `NEXUS_LOCAL_BASE_URL` to an OpenAI-compatible address such as `http://127.0.0.1:11434/v1`. That address works on this computer. If another machine or Cursor has to call it, put the server behind a tunnel such as ngrok or Cloudflare Tunnel. Do not expect a bare localhost URL to be reachable from somewhere else.

File tools stay inside the chat workspace, the Desktop NEXUS folder, and the built-pages folder. Commands, writes, and the preview server refuse other paths. Each tool adds a line to `data/agent.log`. The log does not include the API key.

To prepare fine-tuning examples without training inside the editor:

```powershell
python training/prepare_dataset.py
```

That writes `training/nexus-tool-examples.jsonl` in the chat fine-tune format. Send that file to the provider that hosts the primary model when you want a fine-tune. NEXUS does not start a training job by itself.

## Launch

Typing `python` by itself opens a blank `>>>` prompt. That prompt is Python, not NEXUS.

Double-click `Start NEXUS.bat` in the `NEXUS AI` folder, or in the `nexus-ai` folder, to use the terminal. Double-click `Start NEXUS Web.bat` to open the website. The API listens on `http://127.0.0.1:4000` and serves the site from the same address. Sign in as `owner@nexus.local`. The password is written to `nexus-ai/data/sign-in.txt` the first time the server starts. Leave the start window open while you use it.

The same layout as a hosted app is available when Node.js is installed. From the `nexus-ai` folder:

```powershell
npm install
npm run install:all
npm run dev
```

The website is [http://localhost:5173](http://localhost:5173). The API is [http://127.0.0.1:4000](http://127.0.0.1:4000). `npm run build` then `npm start` serves the built website and the API together on port 4000. On a server, set `NEXUS_HOST=0.0.0.0` before `npm start` so the site name can point at that machine. People still sign in. File tools act on the computer that is running the server.

On another computer, install Python 3.10 or newer and double-click the same file. If Python is not on PATH, set `NEXUS_PYTHON` in `.env` to that computer’s `python.exe`. The copied `.venv` folder is not reused when its Python path no longer exists. `Start NEXUS.bat` creates a new one and installs the requirements.

From a terminal opened in the `nexus-ai` folder:

```powershell
python main.py
```

Useful flags:

```powershell
python main.py --no-anim
python main.py --version
```

Launch NEXUS from the project folder you want it to work in. Relative file paths are based on that folder.

```powershell
cd C:\path\to\your\project
& "C:\path\to\nexus-ai\.venv\Scripts\python.exe" "C:\path\to\nexus-ai\main.py"
```

Skip the intro with `--no-anim` when you want to get straight to the prompt.

## Using it

Type a message and press Enter. End a line with `\` to continue on the next line. Code in replies is rendered as Markdown with syntax highlighting. Answers stream as they arrive. Ctrl+C stops the current reply and keeps you in the chat.

```
nexus gpt-4o-mini ❯ Explain list comprehensions with a short example
```

```
nexus gpt-4o-mini ❯ remember that I prefer concise Python answers
```

NEXUS asks before it saves a memory.

## Commands

| Command | Action |
| --- | --- |
| `/help` | Show every command |
| `/clear` | Clear the terminal |
| `/history` | List conversations |
| `/history open <id>` | Resume a conversation |
| `/history delete <id>` | Delete a conversation after confirmation |
| `/new` | Start a new conversation |
| `/save` | Export the current conversation to `saved/` as Markdown |
| `/model` | Show the current model |
| `/model <name>` | Switch model |
| `/memory` | Show approved memories |
| `/memory add key \| value` | Save a memory |
| `/memory forget <id>` | Delete a memory |
| `/settings` | Provider, model, style, temperature, memory, base URL |
| `/exit` | Leave NEXUS. `/quit` does the same |

Styles are `concise`, `balanced`, `detailed`, and `tutor`. Temperature accepts a number from 0 to 2.

## Memory and history

Every message is stored in `data/nexus.db`. The next launch reopens the last session, so follow-up questions still work. `/new` starts a fresh session. `/history` lists older ones.

When memory is on, you can say `remember that …` or let NEXUS offer to store a preference. Nothing is stored until you confirm. Those memories are included in later conversations. Relevant lines from older sessions can be added as brief context. `/memory` shows them, and `/memory forget <id>` deletes one. Turning memory off in `/settings` stops new memories and stops older sessions from being added to the prompt.

`/history delete <id>` removes that session from the database. If you exported it with `/save`, the matching Markdown file in `saved/` is removed too, after the same confirmation.

## Files and commands

Ask NEXUS to read a file, explain it, create a project, or edit code. It can:

- read a text file you asked about
- create a folder
- create or overwrite a file after you approve
- edit a file by replacing one unique excerpt, after you approve
- delete a file or an empty folder after you approve

New files can be approved one at a time, or you can approve the rest of the new files in that reply with `a`. Overwrites and deletes always ask on their own. A folder that still contains files is not deleted.

NEXUS will not read or write `.env`, private keys, or its own database. It also refuses paths in Windows, Program Files, and ProgramData, and files placed directly on a drive root.

Shell commands are shown in full, including the working directory, and run only after you answer `y`. Each command starts from a clean shell. Formatting disks, recursive deletes, encoded PowerShell, commands aimed at system folders, and commands that mention API keys are refused even if you would have approved them. Output is captured and shown in the terminal. Commands that wait for interactive input are stopped when they time out.

## Project layout

```
nexus-ai/
  main.py                 Launch the assistant
  config.py               Settings, provider registry, secret redaction
  requirements.txt
  .env.example
  core/
    assistant.py          Prompting, streaming, and tool confirmation
    ai_provider.py        OpenAI-compatible provider client
    conversation.py       Sessions and context window
    memory.py             Approved long-term memory
  terminal/
    interface.py          Chat layout, streaming, and prompts
    commands.py           Slash commands
    animations.py         Startup logo
  tools/
    file_manager.py       Safe file operations
    command_executor.py   Approved shell commands
  database/
    database.py           SQLite storage
```

`data/` and `saved/` are created when you run NEXUS. Both are local and ignored by git.

## Add another provider

OpenAI-compatible hosts only need a provider spec:

```python
from config import ProviderSpec, register_provider

register_provider(ProviderSpec(
    id="mycloud",
    label="My Cloud",
    base_url="https://example.com/v1",
    default_model="my-model",
    key_env="MYCLOUD_API_KEY",
    requires_key=True,
))
```

A provider that does not speak the OpenAI chat format can subclass `AIProvider` in `core/ai_provider.py` and register a factory with `register_factory`. The chat loop stays the same.

## Tests

With the virtual environment active:

```powershell
python -m unittest discover -s tests -t . -v
```

The tests cover storage, memory, file safety, command blocking, streaming response parsing, secret redaction, and a full startup through `/exit`. They do not call a live AI API.

## Troubleshooting

**No API key is configured.** This appears only for a cloud provider. Switch back to Nexus in `/settings`, or set `NEXUS_API_KEY` in `.env`. Ollama does not need a key.

**The API key was rejected.** Create a new key in the provider’s dashboard and update it with `/settings`. NEXUS will not echo the old one.

**Could not connect.** Check your network and the base URL. For Ollama, confirm the app is running and the model is pulled.

**The provider returned HTTP 404.** The model name does not match that host. Set it with `/model`.

**The provider is rate-limiting requests.** Wait and try again, or switch model or provider.

**The logo looks wrong.** Use Windows Terminal, PowerShell, or the VS Code terminal. `python main.py --no-anim` still starts the assistant if the animation is in the way.

**A command did nothing after you declined.** That is intentional. Answer `y` only when the command shown in the panel is the one you want.
