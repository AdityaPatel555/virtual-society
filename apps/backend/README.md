# Virtual Society — Backend (`apps/backend`)

Python 3.12+ modular monolith backend built with FastAPI, Uvicorn, Pydantic, `httpx`, `python-dotenv`, and SQLite. Serves REST endpoints, real-time Server-Sent Events (SSE), cognitive simulation orchestration, and (when built) the production frontend SPA from `apps/web/dist`.

## Dependencies & Setup

Requires **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**:

```powershell
uv --directory apps/backend sync --frozen
```

Runtime dependencies are declared in [pyproject.toml](pyproject.toml): `fastapi`, `httpx`, `python-dotenv`, `uvicorn[standard]`, plus `pytest`, `ruff`, and `pyright` in the dev group.

## Development Startup

Run FastAPI separately during frontend development (with Vite on `:5173`):

```powershell
uv --directory apps/backend run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload
```

## Unified Production Startup

On Windows, prefer the root one-command launcher `.\scripts\start.ps1` (which builds `apps/web/dist` if needed and starts FastAPI on `http://127.0.0.1:8000`).

To start unified FastAPI directly after building `apps/web/dist`:

```powershell
pnpm --dir apps/web build
uv --directory apps/backend run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000
```

Startup lifespan behavior in [main.py](src/virtual_society/api/main.py):
- Loads `<repo-root>/.env` (and any CWD `.env`) via `python-dotenv` without overriding existing environment variables.
- Validates SQLite database directory/file writability non-destructively via [config.py](src/virtual_society/core/config.py) (`DatabaseConfigError` on invalid directory or unwritable path).
- Reconciles any interrupted `"running"` rows left over from an unexpected restart.
- Probes local Ollama (`/api/tags` only; no inference calls and no external cloud calls) and logs whether Ollama is ready, missing the configured model, or unreachable.
- Mounts `apps/web/dist` when present and `VIRTUAL_SOCIETY_SERVE_FRONTEND` is enabled, keeping `/health`, `/api/v1/*`, and unknown `/api/*` JSON `404` routes taking precedence over SPA fallback.

## Environment Variables & SQLite Configuration

See the repository-root [.env.example](../../.env.example) for all active variables:

- **SQLite:** `VIRTUAL_SOCIETY_DB_PATH` (defaults to `apps/backend/data/virtual_society.db` via `DEFAULT_DB_PATH`).
- **Ollama:** `OLLAMA_BASE_URL` (`http://127.0.0.1:11434`), `OLLAMA_MODEL` (`qwen3.5:9b`).
- **Privacy & CORS:** `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE` (`false`), `VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA` (`false`), `VIRTUAL_SOCIETY_CORS_ORIGINS` (`http://localhost:5173,http://127.0.0.1:5173`), `VIRTUAL_SOCIETY_SERVE_FRONTEND` (`true`), `VIRTUAL_SOCIETY_FRONTEND_DIST`.
- **Optional free cloud tiers:** `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` (`:free`), `GROQ_API_KEY` / `GROQ_MODEL`, `GEMINI_API_KEY` / `GEMINI_FREE_MODEL` / `VIRTUAL_SOCIETY_ENABLE_GEMINI_FREE`.

## Testing & Quality Checks

Run from repository root:

```powershell
uv --directory apps/backend run pytest
uv --directory apps/backend run ruff check .
uv --directory apps/backend run ruff format --check .
uv --directory apps/backend run pyright
```
