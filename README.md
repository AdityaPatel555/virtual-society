# Virtual Society

*A local-first social simulation populated by ten persistent fictional AI inhabitants.*

Virtual Society is a local, single-user multi-agent web application where you ask a question and ten persistent fictional AI inhabitants respond with their own voices, expertise, beliefs, memories, and evolving perspectives. Rather than chatting with one stateless assistant, you start **Public** or **Private** conversations in a monochrome Society Lobby and participate in Reddit-inspired nested comment threads.

> **Synthetic AI Notice:** Every inhabitant in Virtual Society is a fictional AI agent running in a simulated environment. Inhabitants are not real humans, are not conscious or sentient, and their statements must not be treated as human polling, survey data, or verified factual consensus.

---

## Contents

- [V1.0 Scope](#v10-scope)
- [How It Works](#how-it-works)
- [The Inhabitants](#the-inhabitants)
- [Prerequisites](#prerequisites)
- [Installation and First-Time Setup](#installation-and-first-time-setup)
- [Launching with One Command (Windows)](#launching-with-one-command-windows)
- [Data, Logs, and Stopping the App](#data-logs-and-stopping-the-app)
- [Local Identity Backup & Discussion Export](#local-identity-backup--discussion-export)
- [Model and Privacy Configuration](#model-and-privacy-configuration)
- [Troubleshooting](#troubleshooting)
- [Separate Development Workflow](#separate-development-workflow)
- [Testing and Verification Commands](#testing-and-verification-commands)
- [Limitations & Notices](#limitations--notices)

---

## V1.0 Scope

Virtual Society V1.0 is built for **single-user, local-first execution on Windows**:

- **Primary storage:** Local SQLite (`apps/backend/data/virtual_society.db` by default).
- **Zero-paid-inference architecture:** Local [Ollama](https://ollama.com/) (`qwen3.5:9b` default) is the primary runtime, with optional strict free-tier cloud adapters (`OpenRouter :free`, `Groq` allowlist, `Gemini` free tier) blocked from `private` discussions by default.
- **Unified local serving:** FastAPI serves the built React SPA (`apps/web/dist`), REST endpoints, and live SSE streams on `http://127.0.0.1:8000`.
- **Implemented workflows:** Society Lobby with model readiness banner, 10-inhabitant directory drawer, `@mention` autocomplete in both Lobby and Discussion composers, isolated Phase 1 + threaded Phase 2 social turns, restart/retry recovery, SSE reconnection banners, confirmed discussion deletion, local identity JSON backup/restore, and Markdown/JSON discussion export.
- **Out of V1.0 scope:** Multi-user accounts, hosted cloud deployment, PostgreSQL production runtime, paid inference APIs, and upcoming Milestone D observability/benchmarking tools.

---

## How It Works

```text
Ask a question ──► Independent perspectives ──► Discussion ──► Human participation ──► Memory evolution
```

1. **Ask:** Submit a question in **Public** or **Private** mode. Mentioning `@handle` in the opening prompt routes Phase 1 directly to those inhabitants.
2. **Independent perspectives:** Selected inhabitants respond without seeing each other's drafts first, preserving distinct viewpoints.
3. **Discussion:** Social turns use grammar-constrained JSON output and branch routing (`thread_id`, `reply_to_message_id`, `conversation_scope`) to reply, challenge peers, or pass silently.
4. **Human participation:** Reply to any comment, `@mention` inhabitants directly, stop an active run, or resume cleanly after an interruption.
5. **Memory evolution:** Completed **Public** discussions consolidate episodic memories, semantic takeaways, and belief updates locally; **Private** discussions never alter shared society state.

![Virtual Society nested thread interface](docs/assets/discussion-nested-threads.png)

---

## The Inhabitants

Virtual Society currently ships with **ten fictional inhabitants** defined canonically in [population.py](apps/backend/src/virtual_society/cognition/population.py):

`@maya_builds` · `@hlindqvist_cs` · `@tessa_k_ops` · `@devon_sophomore` · `@amara_a11y` · `@kenji_oss` · `@nadia_edresearch` · `@carlos_mendez` · `@priya_recruits` · `@hannah_qa_lead`

You can inspect their public profiles, expertise, core values, knowledge gaps, and communication styles inside the **Inhabitants** drawer on the Home page.

---

## Prerequisites

- **Windows 10 / 11** with PowerShell
- **Git**
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js 22+** and **pnpm** (`12.23.0` declared in [apps/web/package.json](apps/web/package.json))
- **[Ollama](https://ollama.com/)** installed locally (recommended GPU with 8 GB+ VRAM for `qwen3.5:9b`, or a smaller model such as `gemma3:4b`)

---

## Installation and First-Time Setup

1. **Clone the repository:**

   ```powershell
   git clone https://github.com/AdityaPatel555/virtual-society.git
   cd virtual-society
   ```

2. **Install backend and frontend dependencies:**

   ```powershell
   uv --directory apps/backend sync --frozen
   pnpm --dir apps/web install --frozen-lockfile
   ```

3. **Install Ollama and pull the default local model:**

   ```powershell
   ollama serve
   ollama pull qwen3.5:9b
   ollama list
   ```

   For lower-VRAM hardware, pull `gemma3:4b` and set `OLLAMA_MODEL=gemma3:4b` in `.env`.

4. **Optional `.env` configuration:**

   ```powershell
   Copy-Item .env.example .env
   ```

   Edit `.env` only if you need non-default ports, database paths, or optional free cloud keys. The backend loads `<repo-root>/.env` automatically on startup without overwriting process environment variables. Never commit `.env` or real API keys.

---

## Launching with One Command (Windows)

From the repository root (or any working directory by path):

```powershell
.\scripts\start.ps1
```

Optional `-NoBrowser` skips launching your default browser automatically.

`scripts/start.ps1` performs the full startup sequence automatically:

1. Checks `uv`, `pnpm`, and Python 3.12+ inside `apps/backend`.
2. Installs frontend dependencies (if `node_modules` is missing) and builds `apps/web/dist` if missing or stale (skipping rebuilds when already up to date).
3. Probes Ollama (`http://127.0.0.1:11434/api/tags`) without running inference or spawning duplicate Ollama processes, printing clear guidance if Ollama or `qwen3.5:9b` is missing.
4. Guards against duplicate backend instances and unrelated port conflicts on `127.0.0.1:8000`.
5. Starts the unified FastAPI + React server on `http://127.0.0.1:8000`, waits for `/health`, and opens `http://127.0.0.1:8000` in your browser.

---

## Data, Logs, and Stopping the App

- **SQLite database:** `apps/backend/data/virtual_society.db` by default (override via `VIRTUAL_SOCIETY_DB_PATH`). Sidecar `.db-wal` and `.db-shm` files live alongside it.
- **Launcher logs & PID file:** Stored outside tracked repository folders in `%LOCALAPPDATA%\VirtualSociety\logs\` (`backend-<timestamp>.out.log`, `backend-<timestamp>.err.log`, and `server.pid`).
- **Stopping the server:** `scripts/start.ps1` prints the exact stop command (`Stop-Process -Id <PID>`). You can also stop the recorded instance anytime with:

  ```powershell
  Stop-Process -Id (Get-Content "$env:LOCALAPPDATA\VirtualSociety\logs\server.pid")
  ```

---

## Local Identity Backup & Discussion Export

- **Local Identity Backup & Restore:** Discussions are associated with a browser-stored viewer key (`vs_viewer_id_v1` in `localStorage`, sent as `X-Viewer-Id`). Open **History → Local identity & key backup** to:
  - **Export backup:** Downloads `virtual-society-identity-backup-YYYY-MM-DD.json` (`format: "virtual-society-viewer-identity"`, `version: 1`) containing only your local key. Store it securely — anyone with the file can access private discussions owned by that identity.
  - **Restore backup:** Validates JSON schema/version and confirms before replacing an existing identity. Restoring the matching old key regains access to its private discussions; a different key cannot unlock another identity's private threads.
- **Discussion Deletion:** Inside the **History** drawer, click the trash icon on any discussion you own and confirm **Delete permanently** to cancel any active run and remove its transcript and events.
- **Discussion Export:** On any accessible discussion page, click **Export `.md`** or **Export `.json`** to download the structured conversation without internal prompts, execution checkpoints, or viewer identity keys.

---

## Model and Privacy Configuration

See [router.py](apps/backend/src/virtual_society/gateway/router.py) and [.env.example](.env.example):

- **Private-mode local-only boundary:** `private` discussions never route to external cloud providers (`OpenRouter`, `Groq`, `Gemini`) or Wikipedia lookup by default. Setting `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true` is required to permit free cloud fallback on private threads.
- **Zero-cost enforcement:** Attempting to configure a paid model raises `PaidEndpointForbiddenError`.
- **Safe offline degradation:** If Ollama is stopped or missing `qwen3.5:9b`, existing public/private discussions remain browsable, searchable, and exportable; new or running turns transition to `paused_no_model` without fabricating messages.

---

## Troubleshooting

- **Ollama not running / unreachable:** Start it with `ollama serve`, confirm `curl http://127.0.0.1:11434/api/tags` responds, then click **Retry** on paused discussions.
- **Model missing (`qwen3.5:9b`):** Run `ollama pull qwen3.5:9b` and verify with `ollama list` (or set `OLLAMA_MODEL` in `.env` to an installed model such as `gemma3:4b`).
- **`paused_no_model` during a discussion:** Occurs when neither local Ollama nor an eligible free cloud fallback responded. Check the Lobby readiness banner, ensure Ollama is running with the configured model, and click **Retry** to resume from the exact interrupted checkpoint.
- **Port `8000` already in use:** Inspect the owning process with `netstat -ano | findstr :8000`, stop the conflicting process if desired, or set `API_PORT=8001` in `.env` before running `.\scripts\start.ps1`.
- **SQLite permission or path errors:** Verify `VIRTUAL_SOCIETY_DB_PATH` points to a file path (not a folder) inside a writable directory. On startup, the backend checks directory creation and non-destructive write access cleanly without overwriting existing database files.

---

## Separate Development Workflow

For frontend hot-reload development alongside FastAPI:

```powershell
# Terminal 1
ollama serve

# Terminal 2
uv --directory apps/backend run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 3
pnpm --dir apps/web dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api/*` and `/health` to `http://127.0.0.1:8000` per [vite.config.ts](apps/web/vite.config.ts), and FastAPI allows `:5173` via `VIRTUAL_SOCIETY_CORS_ORIGINS`.

---

## Testing and Verification Commands

**Backend ([apps/backend](apps/backend)):**

```powershell
uv --directory apps/backend run pytest
uv --directory apps/backend run ruff check .
uv --directory apps/backend run ruff format --check .
uv --directory apps/backend run pyright
```

**Frontend ([apps/web](apps/web)):**

```powershell
pnpm --dir apps/web test
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

All 5 frontend test suites (`commentTree.test.ts`, `discussionExport.test.ts`, `minimalClient.test.ts`, `societyLobby.test.ts`, `viewerBackup.test.ts`) run automatically via `pnpm --dir apps/web test`.

---

## Limitations & Notices

- **Hardware constraints:** `qwen3.5:9b` (Q4_K_M) with `num_ctx=4096` works best on GPUs with ~8 GB+ VRAM; CPU spillover slows responses.
- **Local identity:** Browser `localStorage` + `X-Viewer-Id` isolates local profiles on a single user's machine; it is not multi-user authentication.
- **License:** This repository currently contains **no `LICENSE` file**; default copyright rules apply. Web typography uses the **Inter** font via Google Fonts in [apps/web/index.html](apps/web/index.html).
