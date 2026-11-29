# Virtual Society

Virtual Society is a persistent, socially interconnected multi-agent simulation platform populated by clearly disclosed fictional AI inhabitants.

Rather than stateless chatbots answering questions in isolation, inhabitants hold distinct identities, values, languages, memories, opinions, and directed relationships that can evolve over time. Its flagship feature is **Ask the Society**: a user poses a question, selects an audience, collects independent initial opinions, runs a bounded sparse discussion, applies deterministic and auditable opinion updates (preserving disagreement and minority views), and inspects a structured report.

## World Concepts

- **Global Society:** The shared public simulated world with persistent inhabitants and history.
- **Custom Societies:** Independent worlds with their own members, rules, and histories.
- **Private Laboratory:** An isolated frozen snapshot used for *Ask the Society* and counterfactual experiments. Private experiments must never mutate their source world unless an explicit, moderated publish action is taken.

## Synthetic-AI Disclosure & Non-Goals

> **Important:** All AI inhabitants in Virtual Society are fictional and synthetic. Outputs describe the behavior of a simulation under its chosen assumptions and models — they are **not** polls, surveys, or representative estimates of real human opinion.

**What this project is NOT (v1 non-goals):**
- Not a replacement for human polling, interviews, or representative surveys.
- Not an always-on LLM loop where every agent calls a model on a fixed continuous timer.
- Not an unrestricted autonomous-agent framework with arbitrary shell, filesystem, or database tool access.
- Not a microservice fleet (no Kubernetes, Kafka, Neo4j, Qdrant, Redis, or Celery on day one).

> **Current Stage:** Repository foundation only (`GET /health` backend endpoint and placeholder frontend page). Domain schemas, agent fixtures, database tables, and simulation workflows are intentionally deferred to upcoming milestones.

---

## Repository Layout

```text
.
├── apps/
│   ├── backend/                 # Python 3.12 FastAPI modular monolith (uv)
│   │   ├── src/virtual_society/
│   │   ├── tests/
│   │   ├── pyproject.toml
│   │   └── README.md
│   └── web/                     # React + TypeScript + Vite SPA (pnpm)
│       ├── src/
│       ├── public/
│       ├── package.json
│       ├── tsconfig.json
│       ├── vite.config.ts
│       └── README.md
├── docs/
│   ├── system-design.md         # Authoritative system design baseline
│   ├── implementation-blueprint.md  # Staged 24-week build plan
│   └── decisions/
│       └── 0001-modular-monolith-and-postgres.md
├── infra/
│   └── compose.yaml             # Local PostgreSQL Docker Compose definition
├── scripts/                     # Future operational/evaluation scripts
├── .github/workflows/ci.yml     # GitHub Actions CI (backend + frontend checks)
├── .editorconfig
├── .env.example
└── .gitignore
```

---

## Technology Stack

| Area | Installed Now (Foundation) | Planned Later (Deferred by Design) |
|---|---|---|
| **Backend** | Python 3.12, FastAPI, Uvicorn | PydanticAI (`ModelGateway`), SQLAlchemy 2 async, psycopg 3, Alembic, DBOS |
| **Database** | Compose definition for PostgreSQL 17 (`infra/compose.yaml`) | Staged tables, Row-Level Security (RLS), `pgvector` (if recall tests require it) |
| **Frontend** | React, TypeScript (strict), Vite, Tailwind CSS v4, TanStack Router, TanStack Query | `shadcn/ui`, simulation workbench UI, SSE live progress |
| **Quality & Tooling** | `uv`, `pnpm`, Pytest, Ruff, Pyright, GitHub Actions CI | Security/RLS suites, prompt-injection & quality evaluation harness |

---

## Initial Setup (Windows 11)

1. **Install prerequisites** (if not already installed):
   - `uv` with Python 3.12 (`uv python install 3.12`)
   - Node.js and `pnpm` (`npm install -g pnpm`)
   - Git
   - Docker Desktop *(optional for this foundation stage; required later at the database persistence milestone)*

2. **Install backend dependencies** (run from `apps/backend/`):
   ```powershell
   uv sync
   ```

3. **Install frontend dependencies** (run from `apps/web/`):
   ```powershell
   pnpm install
   ```

4. **Optional environment file** (only when configuration loading is added later):
   Copy `.env.example` to `.env` at the repository root. Never commit `.env` or real secrets.

---

## Running & Verifying the Project

Always run each command from the directory indicated below (or use the root-directory variants).

### Start PostgreSQL (once Docker Desktop is installed)

Run from the **repository root** (`D:\Virtual Simulation`):

```powershell
docker compose -f infra/compose.yaml config
docker compose -f infra/compose.yaml up -d
```

To stop PostgreSQL later (from the **repository root**):

```powershell
docker compose -f infra/compose.yaml down
```

### Start the Backend

Run from `apps/backend/` (creates/uses the Python 3.12 `.venv`):

```powershell
uv run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Or from the **repository root**:

```powershell
uv --directory apps/backend run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Verify the health endpoint at `http://127.0.0.1:8000/health` (`{"status":"ok","service":"virtual-society-backend"}`).

### Start the Frontend

Run from `apps/web/`:

```powershell
pnpm dev
```

Or from the **repository root**:

```powershell
pnpm --dir apps/web dev
```

### Run Backend Tests, Ruff, and Pyright

Run from `apps/backend/` (or prefix with `uv --directory apps/backend` from the repository root):

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

### Typecheck and Build the Frontend

Run from `apps/web/` (or prefix with `pnpm --dir apps/web` from the repository root):

```powershell
pnpm typecheck
pnpm build
```

---

## Documentation & Architecture Decisions

- [System Design Document](docs/system-design.md)
- [Implementation Blueprint](docs/implementation-blueprint.md)
- [ADR 0001: Modular Monolith, PostgreSQL, Backend-First Simulation, and Selective LLM Inference](docs/decisions/0001-modular-monolith-and-postgres.md)
