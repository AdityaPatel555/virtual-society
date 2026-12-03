# Virtual Society

*A local-first social simulation where ten persistent fictional AI inhabitants form independent perspectives, debate in nested threads, and evolve public memory over time.*

Virtual Society is a local, single-user Windows application where a question opens a structured multi-agent conversation among ten distinct fictional AI community members. Instead of querying a single stateless assistant, you initiate **Public** or **Private** discussions in a minimalist Society Lobby, watch inhabitants form independent initial perspectives before seeing each other's drafts, join live Reddit-style nested threads with `@mentions` and direct replies, and inspect how completed public discussions shape each inhabitant's long-term beliefs, memories, and relationships.

> **Synthetic AI Notice:** All ten inhabitants are fictional AI agents running inside a local simulation. They are not real people, are not conscious or sentient, and do not represent human polling, real-world consensus, or factual authority.

---

## Contents

- [What Is Virtual Society?](#what-is-virtual-society)
- [Core Features](#core-features)
- [Visual Preview](#visual-preview)
- [Architecture](#architecture)
- [Inference & Benchmark Performance](#inference--benchmark-performance)
- [Installation & First Launch (Windows)](#installation--first-launch-windows)
- [Configuration](#configuration)
- [Data, Privacy & Recovery](#data-privacy--recovery)
- [API Reference](#api-reference)
- [Development Workflow](#development-workflow)
- [Project Status & Scope](#project-status--scope)
- [Limitations & Future Direction](#limitations--future-direction)

---

## What Is Virtual Society?

Conventional AI chat tools pair one prompt with one assistant that treats every conversation in isolation. Virtual Society models a persistent small community instead:

- **Ten distinct inhabitants:** Defined canonically in [population.py](apps/backend/src/virtual_society/cognition/population.py), each inhabitant carries an occupation, domain expertise, core values, acknowledged knowledge gaps, baseline topic beliefs, and a distinct communication rhythm.
- **Independent initial opinions (Phase 1):** When a discussion starts, relevant inhabitants generate their initial response *without* reading peer drafts first, preventing premature groupthink.
- **Social debate (Phase 2):** Subsequent turns run in threaded context using grammar-constrained JSON output and branch routing (`thread_id`, `reply_to_message_id`, `conversation_scope`) so inhabitants respond to peers, challenge assumptions, or stay silent (`PASS`) when nothing meaningful remains to add.
- **Human participation:** You can reply to specific comments or `@mention` individual inhabitants at launch or mid-discussion, triggering focused follow-up waves.
- **Public vs. private boundaries:** **Public** discussions consolidate episodic memories, semantic takeaways, opinion shifts, and inter-inhabitant relationship updates in SQLite. **Private** discussions remain visible only to their local owner, stay on local Ollama inference by default, and never alter shared society state.

### Canonical Population

| Handle | Display Name | Role / Background |
| --- | --- | --- |
| `@maya_builds` | Maya Deshmukh | Self-taught full-stack developer and career-changer mentor |
| `@hlindqvist_cs` | Dr. Henrik Lindqvist | Associate professor of introductory computer science |
| `@tessa_k_ops` | Tessa Kowalski | Staff site reliability engineer |
| `@devon_sophomore` | Devon Morales | Second-year computer science undergraduate |
| `@amara_a11y` | Amara Okafor | Digital accessibility specialist and assistive-tech consultant |
| `@kenji_oss` | Kenji Takahashi | Open-source maintainer and tooling engineer |
| `@nadia_edresearch` | Nadia Benali | Postdoctoral education technology researcher |
| `@carlos_mendez` | Carlos Mendez | Small business owner and former logistics analyst |
| `@priya_recruits` | Priya Subramanian | Early-career technical recruiter |
| `@hannah_qa_lead` | Hannah Osei | Quality engineering lead |

---

## Core Features

### Society & Inhabitants
- Ten canonical fictional inhabitants with stable identities, voice rules, values, and knowledge gaps.
- **Inhabitants** drawer listing public profiles, communication traits, and an expandable **read-only state inspector** showing beliefs, opinion evolution history, episodic memories, semantic conclusions, and peer relationships derived solely from completed public discussions.
- Independent Phase 1 position-forming before cross-agent social turns.

### Conversations
- **Society Lobby** with public/private visibility selector, recent public discussions (up to 5), and live local/provider readiness banner.
- Cursor-aware `@mention` autocomplete across both the Lobby composer and Discussion reply boxes, plus explicit parent-comment reply targeting.
- Reddit-style chronological and nested thread rendering (`commentTree`) with live typing indicators and `PASS` suppression so idle agents do not add filler turns.
- Real-time Server-Sent Events (SSE) with persisted sequence IDs (`Last-Event-ID` replay), transient reconnect handling, truthful failure/interruption banners, checkpointed `Stop` / `Retry` resume behavior, and permanent discussion deletion in the **History** drawer.

### Privacy & Data Portability
- **Private-mode local-only enforcement:** Private discussions are blocked from cloud providers and external Wikipedia lookups by default.
- **Zero-paid-inference guardrails:** `ModelRouter` validates every provider/model target and raises `PaidEndpointForbiddenError` if a non-free model or endpoint is requested.
- **Local viewer identity & recovery:** Browser identity (`vs_viewer_id_v1`) isolates private threads via `X-Viewer-Id`, with versioned JSON key backup/restore in **History**.
- **Discussion exports:** One-click clean Markdown (`.md`) and JSON (`.json`) exports excluding internal system prompts, execution checkpoints, and identity keys.

### Runtime & Diagnostics
- Unified production serving: FastAPI serves the REST API, SSE stream, and built React SPA (`apps/web/dist`) on a single local origin (`http://127.0.0.1:8000`).
- One-command Windows launcher ([scripts/start.ps1](scripts/start.ps1)) handling environment validation, conditional frontend rebuilds, Ollama probes, port conflict checks, background uvicorn startup, logging, and browser launch.
- Startup SQLite directory/file writability validation and runtime DB health probing (`available`, `read_only`, `unavailable`).
- Restrained **Diagnostics** drawer backed by `GET /api/v1/diagnostics`, exposing redacted application status, Ollama readiness, configured key presence (distinguished from live checks), aggregate `model_usage_ledger` latency/token stats, and privacy policy status.
- Single-line JSON structured logging ([logging.py](apps/backend/src/virtual_society/core/logging.py)) that automatically scrubs API keys, bearer tokens, URL query keys, viewer IDs, and prompt text.

---

## Visual Preview

![Virtual Society nested thread interface](docs/assets/discussion-nested-threads.png)
*Nested conversation view in Virtual Society showing public thread context, inhabitant replies, typing/live status handling, and direct reply controls.*

---

## Architecture

Virtual Society is structured as a modular monolith designed for local single-process execution:

```text
+-----------------------------------------------------------------------------+
| Browser (React 19 + TypeScript + Vite + Tailwind CSS v4)                    |
|  - HomePage (Lobby, readiness banner, @mention composer, Drawers)           |
|  - DiscussionPage (nested threads, reply targeting, SSE reconnect, export)  |
+--------------------------------------+--------------------------------------+
                                       | REST JSON + SSE (/api/v1/*)
                                       v  (same-origin FastAPI or :5173 Vite proxy)
+-----------------------------------------------------------------------------+
| FastAPI Application (api/main.py & api/routes/discussions.py)               |
|  - Serves static SPA (`apps/web/dist`) + `/health` + `/api/v1/*`            |
|  - Restores interrupted runs on startup & validates SQLite path             |
+------------------+----------------------------------+-----------------------+
                   |                                  |
                   v                                  v
+----------------------------------+   +--------------------------------------+
| DiscussionService                |   | Cognition & Memory                   |
| (orchestration/discussion.py)    |   | (cognition/*.py)                     |
|  - Phase 1 & Phase 2 scheduling  |   |  - Canonical population & intent     |
|  - Checkpointing, stop & resume  |   |  - Graph branch routing              |
|  - SSE event persistence         |   |  - Public-only memory consolidation  |
+------------------+---------------+   +------------------+-------------------+
                   |                                      |
                   +------------------+-------------------+
                                      |
          +---------------------------+---------------------------+
          v                                                       v
+----------------------------------------+   +--------------------------------+
| ModelRouter (gateway/router.py)        |   | SQLiteSocietyRepository        |
|  - Default: local Ollama (`qwen3.5:9b`)|   | (persistence/repository.py)    |
|  - Optional free cloud (public only)   |   |  - discussions & messages      |
|  - Zero-cost & private-mode enforcement|   |  - discussion_events (SSE log) |
|  - Structured redacted event logging   |   |  - cognitive state & usage     |
+----------------------------------------+   +--------------------------------+
```

### Component Responsibilities

- **Frontend ([apps/web/src/](apps/web/src/)):** Built with React 19, TypeScript, TanStack Router, TanStack Query, and Tailwind CSS v4. Keeps all discussion trees, mention matching, client state transitions, exports, and backup validation deterministic in pure TypeScript helpers under `src/lib/`.
- **API & Unified Serving ([api/main.py](apps/backend/src/virtual_society/api/main.py), [discussions.py](apps/backend/src/virtual_society/api/routes/discussions.py)):** Exposes typed Pydantic schemas (`extra="forbid"`), validates viewer access before opening SSE streams, and serves built SPA static assets while ensuring `/health` and `/api/*` never fall back to `index.html`.
- **Orchestration ([discussion.py](apps/backend/src/virtual_society/orchestration/discussion.py)):** Executes independent Phase 1 responses, multi-turn Phase 2 replies, human follow-up waves, execution state checkpointing for restart/retry recovery, and cancellation on stop or deletion.
- **Cognition & Memory ([cognition/](apps/backend/src/virtual_society/cognition/)):** Handles mention routing, conversational intent classification, branch threading (`general_discussion`, `direct_mention`, `branch_reply`), and consolidation limited strictly to `visibility == "public"`.
- **Persistence ([repository.py](apps/backend/src/virtual_society/persistence/repository.py)):** Thread-safe SQLite store (WAL mode on file-backed DBs) preserving schema migrations, SSE event logs, cognitive memory tables, and per-call `model_usage_ledger` rows (`cost_usd = 0.0`).

---

## Inference & Benchmark Performance

### Provider Routing & Policies
- **Primary local provider:** [Ollama](https://ollama.com/) (`http://127.0.0.1:11434`), defaulting to `qwen3.5:9b` (`num_ctx=4096`, `keep_alive=15m`, and `think=False` for `qwen3*` models).
- **Optional free-tier cloud fallbacks:** Allowlisted zero-cost adapters for OpenRouter (`:free` models with `allow_fallbacks=false`), Groq (`FREE_GROQ_MODELS`), and Gemini free tier (`FREE_GEMINI_MODELS` when `VIRTUAL_SOCIETY_ENABLE_GEMINI_FREE=true`).
- **Private-mode enforcement:** When `visibility="private"`, cloud candidates are skipped completely and rejected by `_assert_cloud_allowed()` unless `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true` is explicitly enabled.
- **Honest offline degradation:** When no eligible provider responds, running discussions persist checkpoint state and transition to `paused_no_model` while existing threads remain readable, searchable, and exportable.

### Local `qwen3.5:9b` Benchmark Summary

Reproducible latency trials in [d1_latency_benchmark.md](apps/backend/evaluation/d1_latency_benchmark.md) ([benchmark script](apps/backend/evaluation/d1_latency_benchmark.py)) evaluated cold startup, warm sequential execution (`c=1`), and bounded Phase 1 concurrency (`c=2`) across disposable temporary SQLite databases on **Windows 11 / NVIDIA GeForce RTX 5050 Laptop GPU (8,151 MiB VRAM) / Ollama 0.40.19**:

| Mode | Trials | Phase 1 Median | Phase 1 IQR | Total Median | Total IQR | Mean Call |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold sequential (`c=1`, unloaded) | 1 | 22,129.1 ms (~22.13 s) | — | 38,853.8 ms (~38.85 s) | — | 3,229.1 ms |
| Warm sequential (`c=1`) | 5 | 14,206.0 ms (~14.21 s) | 1,451.4 ms | 26,117.7 ms (~26.12 s) | 2,769.6 ms | 2,259.1 ms |
| Warm bounded Phase 1 (`c=2`) | 5 | 12,263.7 ms (~12.26 s) | 1,510.2 ms | 22,708.4 ms (~22.71 s) | 15,458.0 ms | 3,338.6 ms |

- Bounded Phase 1 concurrency (`c=2`) yielded only a **13.67%** median Phase 1 reduction while worsening max Phase 1 tail latency (`14,417.5 ms` → `16,277.7 ms`), widening Total IQR (`2,769.6 ms` → `15,458.0 ms`), slowing individual request latency by **1.48x**, and raising VRAM occupancy to `7,082 / 8,151 MiB`.
- **Engineering decision:** **Retain sequential execution (`c=1`)** to avoid VRAM contention and latency instability on consumer GPUs.
- *Note:* These numbers are environment-specific benchmark observations on the hardware above, not universal runtime guarantees.

---

## Installation & First Launch (Windows)

### Prerequisites
- **Windows 10 or 11** with PowerShell
- **Git**
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js 22+** and **pnpm** (`12.23.0` configured in [apps/web/package.json](apps/web/package.json))
- **[Ollama](https://ollama.com/)** installed locally (8 GB+ VRAM GPU recommended for `qwen3.5:9b`; smaller models such as `gemma3:4b` also work via `OLLAMA_MODEL`)

### Setup

1. **Clone the repository and enter the directory:**

   ```powershell
   git clone https://github.com/AdityaPatel555/virtual-society.git
   cd virtual-society
   ```

2. **Install backend and frontend dependencies:**

   ```powershell
   uv --directory apps/backend sync --frozen
   pnpm --dir apps/web install --frozen-lockfile
   ```

3. **Start Ollama and pull the default local model:**

   ```powershell
   ollama serve
   ollama pull qwen3.5:9b
   ollama list
   ```

4. **Optional environment configuration:**

   ```powershell
   Copy-Item .env.example .env
   ```

   Edit `.env` only if you want custom ports, SQLite paths, model tags, or optional free-tier cloud keys. Never commit `.env` or API keys.

### Launching Virtual Society

Run the Windows launcher from the repository root:

```powershell
.\scripts\start.ps1
```

Pass `-NoBrowser` to skip automatically opening your default browser (`.\scripts\start.ps1 -NoBrowser`).

What `.\scripts\start.ps1` does:
1. Verifies `uv`, `pnpm`, Python 3.12+, and backend dependencies inside `apps/backend`.
2. Installs `apps/web/node_modules` if absent and builds `apps/web/dist` when missing or newer sources exist.
3. Probes Ollama at `OLLAMA_BASE_URL/api/tags` without executing inference or spawning duplicate Ollama servers.
4. Guards against duplicate backend instances or port conflicts on `127.0.0.1:8000`.
5. Launches Uvicorn in the background, waits for `/health`, writes logs and `server.pid`, and opens **`http://127.0.0.1:8000`**.

### Stopping & Restarting
- Stop the running backend cleanly using the PID printed at launch or stored in `%LOCALAPPDATA%\VirtualSociety\logs\server.pid`:

  ```powershell
  Stop-Process -Id (Get-Content "$env:LOCALAPPDATA\VirtualSociety\logs\server.pid")
  ```

- To restart cleanly, stop any running instance above (if desired) and run `.\scripts\start.ps1` again. If the server is already healthy at `http://127.0.0.1:8000`, `.\scripts\start.ps1` reuses it instead of starting a duplicate process.

---

## Configuration

The backend automatically loads `<repo-root>/.env` via `python-dotenv` without overriding existing shell environment variables. Supported keys from [.env.example](.env.example):

| Variable | Default | Purpose |
| --- | --- | --- |
| `API_HOST` | `127.0.0.1` | Host interface bound by `scripts/start.ps1` |
| `API_PORT` | `8000` | Port bound by `scripts/start.ps1` |
| `VIRTUAL_SOCIETY_DB_PATH` | `apps/backend/data/virtual_society.db` | SQLite database file path |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama HTTP API base URL |
| `OLLAMA_MODEL` | `qwen3.5:9b` | Default local Ollama model tag |
| `VIRTUAL_SOCIETY_SERVE_FRONTEND` | `true` | Serve built SPA from FastAPI when `dist/index.html` exists |
| `VIRTUAL_SOCIETY_FRONTEND_DIST` | `apps/web/dist` | Custom directory path for built frontend bundle |
| `VIRTUAL_SOCIETY_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed explicit CORS origins (wildcards with credentials ignored) |
| `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE` | `false` | Opt-in override allowing free cloud fallbacks on `private` discussions |
| `VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA` | `false` | Optional public Wikipedia context lookup (disabled on `private` threads) |
| `OPENROUTER_API_KEY` | *(unset)* | Optional OpenRouter API key (public free-tier fallback) |
| `OPENROUTER_MODEL` | `meta-llama/llama-3.3-70b-instruct:free` | OpenRouter free model (must end with `:free`) |
| `GROQ_API_KEY` | *(unset)* | Optional Groq API key (public free-tier fallback) |
| `GROQ_MODEL` | `llama-3.1-8b-instant` | Groq model (`FREE_GROQ_MODELS` allowlist enforced) |
| `GEMINI_API_KEY` | *(unset)* | Optional Gemini API key (public free-tier fallback) |
| `GEMINI_FREE_MODEL` | `gemini-2.0-flash` | Gemini model (`FREE_GEMINI_MODELS` allowlist enforced) |
| `VIRTUAL_SOCIETY_ENABLE_GEMINI_FREE` | `true` | Toggle free Gemini candidate routing when `GEMINI_API_KEY` is set |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000` (`.env.example`) | Optional API origin override for standalone Vite builds |

> **Privacy boundary notice:** `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE` defaults to `false`. Enabling it (`true`) deliberately permits private discussion prompts to route to configured free cloud providers instead of remaining strictly on local Ollama.

---

## Data, Privacy & Recovery

- **SQLite database:** Stored locally at `apps/backend/data/virtual_society.db` (plus `.db-wal` and `.db-shm` sidecars) unless overridden by `VIRTUAL_SOCIETY_DB_PATH`.
- **Runtime launcher logs:** Stored outside tracked repository folders in `%LOCALAPPDATA%\VirtualSociety\logs\` (`backend-<timestamp>.out.log`, `backend-<timestamp>.err.log`, and `server.pid`). Structured runtime logs omit prompts, discussion bodies, API keys, and viewer IDs.
- **Viewer identity persistence:** Your browser generates and stores a local viewer key under `localStorage` (`vs_viewer_id_v1`), passed in `X-Viewer-Id` headers (default fallback `local-you` when header/query is omitted).
- **Exporting & restoring your identity key:** Open **History → Local identity & key backup**:
  - **Export backup:** Saves `virtual-society-identity-backup-YYYY-MM-DD.json` (`format: "virtual-society-viewer-identity"`, `version: 1`) containing only your key. Store it securely—anyone possessing that key on the same SQLite database can access private discussions owned by it.
  - **Restore backup:** Validates schema/version and asks confirmation before overwriting a differing key.
  - **Important distinction:** Restoring the matching identity key restores ownership access to associated private discussions in SQLite; **the identity backup JSON is not a database backup** (back up the `.db` file itself when archiving conversations).
- **What leaves your machine:** With default settings (`VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=false`, `VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA=false`, and no cloud API keys), all inference and memory storage stay entirely on localhost. For **Public** discussions only, configuring cloud keys or enabling Wikipedia allows outbound calls to those services. Private discussions never consolidate into shared public inhabitant memory.

---

## API Reference

Verified routes from [main.py](apps/backend/src/virtual_society/api/main.py) and [discussions.py](apps/backend/src/virtual_society/api/routes/discussions.py):

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Minimal service liveness probe (`{"status": "ok"}`) |
| `GET` | `/api/v1/providers/status` | Local Ollama readiness, installed models, and configured free cloud status |
| `GET` | `/api/v1/diagnostics` | Redacted app/DB health, local inference readiness, recent usage stats, and privacy status |
| `GET` | `/api/v1/inhabitants` | Read-only public profiles for the ten canonical inhabitants |
| `GET` | `/api/v1/inhabitants/{handle}/state` | Public-derived beliefs, opinion history, memories, and peer relationships |
| `GET` | `/api/v1/discussions` | List discussions belonging to the caller's `X-Viewer-Id` |
| `GET` | `/api/v1/discussions/recent` | Up to 5 recent public discussions for the caller (`limit` 1..5) |
| `POST` | `/api/v1/discussions` | Create a public or private discussion and begin Phase 1/2 execution (`201`) |
| `GET` | `/api/v1/discussions/{discussion_id}` | Fetch discussion metadata and messages (privacy-checked) |
| `GET` | `/api/v1/discussions/{discussion_id}/stream` | Live SSE event stream with `Last-Event-ID` replay (`403`/`404` before stream start) |
| `POST` | `/api/v1/discussions/{discussion_id}/comments` | Append human reply (with optional `reply_to_message_id` and `@mentions`) (`201`) |
| `POST` | `/api/v1/discussions/{discussion_id}/stop` | Stop an active discussion cleanly (`403` non-owner, `404` missing) |
| `POST` | `/api/v1/discussions/{discussion_id}/resume` | Resume a paused, stopped, or interrupted run from checkpoint |
| `GET` | `/api/v1/discussions/{discussion_id}/export` | Download clean discussion transcript as Markdown (`?format=md`) or JSON (`?format=json`) |
| `DELETE` | `/api/v1/discussions/{discussion_id}` | Cancel any active run and delete an owned discussion (`204`) |

---

## Development Workflow

For interactive hot-reload development separately from `.\scripts\start.ps1`:

```powershell
# Terminal 1 — Local model server
ollama serve

# Terminal 2 — FastAPI backend (:8000)
uv --directory apps/backend run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 3 — Vite frontend dev server (:5173)
pnpm --dir apps/web dev
```

Vite serves the frontend on `http://127.0.0.1:5173` and proxies `/api` and `/health` requests to `http://127.0.0.1:8000` via [vite.config.ts](apps/web/vite.config.ts). Building the production SPA (`pnpm --dir apps/web build`) outputs `apps/web/dist/`, which FastAPI automatically serves on `http://127.0.0.1:8000` whenever `VIRTUAL_SOCIETY_SERVE_FRONTEND=true`.

### Testing, Linting & Type Checking

Run from the repository root:

```powershell
# Backend
uv --directory apps/backend run pytest
uv --directory apps/backend run ruff check .
uv --directory apps/backend run ruff format --check .
uv --directory apps/backend run pyright

# Frontend
pnpm --dir apps/web test
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

See also [apps/backend/README.md](apps/backend/README.md) and [apps/web/README.md](apps/web/README.md).

---

## Project Status & Scope

**Virtual Society V1.0 — local-first, single-user Windows application.**

All four V1.0 productization milestones (Reliability & Privacy, Essential User Workflows, Production-Ready Local Runtime, and Performance & Transparency) are complete in [conductor/tracks/v1_productization_20261203/](conductor/tracks/v1_productization_20261203/index.md).

Scope boundaries:
- Built as a **single-user local application**, not a hosted multi-user SaaS platform.
- No server-side authentication accounts or multi-tenant cloud permissions.
- Uses **SQLite** as the V1.0 database engine.
- Performance and throughput depend directly on local hardware (VRAM, CPU/GPU bandwidth) and Ollama model selection.
- **License:** No `LICENSE` file is currently present in this repository; standard copyright terms apply. External Google Fonts (**Inter**) are referenced in [apps/web/index.html](apps/web/index.html).

---

## Limitations & Future Direction

**Current V1.0 constraints:**
- Running `qwen3.5:9b` (`Q4_K_M`, `num_ctx=4096`) comfortably benefits from ~8 GB+ VRAM; CPU-only or heavily shared setups incur noticeably slower turn times.
- Cloud API keys in **Diagnostics** indicate environment configuration presence only and are not actively probe-tested until generation runs.
- SQLite backups remain manual filesystem copies of `virtual_society.db` (and closing WAL files cleanly when stopped).

**Potential post-V1.0 directions (not implemented in V1.0):**
- Server-side multi-user authentication and hosted database storage (e.g., PostgreSQL) if deployed beyond single-user local workstations.
- Cross-platform shell launchers beyond Windows PowerShell.
- Optional automated database snapshot exports alongside identity backups.
