# Technology Stack — Virtual Society

## Backend (`apps/backend/`)

- **Language & Runtime:** Python 3.12 (`uv` package manager)
- **Web & Streaming:** FastAPI `0.165.0` with native `fastapi.sse.EventSourceResponse`, Uvicorn, Pydantic v2
- **HTTP Client:** `httpx>=0.28.0` (async router + OpenRouter/Groq/Gemini/Ollama REST calls)
- **Persistence:** SQLite (`sqlite3`) via `SQLiteSocietyRepository` behind a PostgreSQL-compatible `SocietyRepository` protocol (local development adapter per `docs/decisions/0001-modular-monolith-and-postgres.md`; Docker/PostgreSQL not installed locally)
- **Local LLM Runtime:** Ollama `0.40.5` at `http://127.0.0.1:11434` serving `gemma3:4b` (`4.3B`, `Q4_K_M`, CUDA `NVIDIA GeForce RTX 5050 Laptop GPU`)
- **Quality Tooling:** `pytest`, `ruff`, `pyright`

## Frontend (`apps/web/`, visually frozen for this milestone)

- **Framework:** React 19, TypeScript (strict), Vite 6, Tailwind CSS v4, TanStack Router, TanStack Query
- **Package Manager:** `pnpm`
- **Verification:** `pnpm typecheck`, `pnpm build`, Node native TS tests (`node --experimental-strip-types --test`)
