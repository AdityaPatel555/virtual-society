# Virtual Society — Backend (`apps/backend`)

Python 3.12 modular monolith backend managed with `uv`. Currently contains only the initial FastAPI foundation and `GET /health` endpoint.

## Prerequisites

- `uv` installed
- Python 3.12 installed (`uv python install 3.12`)

## Setup

Run from `apps/backend/`:

```powershell
uv sync
```

This creates `.venv/` on Python 3.12 and installs runtime + dev dependencies (`fastapi`, `uvicorn[standard]`, `pytest`, `httpx`, `ruff`, `pyright`).

## Commands

Run from `apps/backend/` (or prefix with `uv --directory apps/backend` from the repository root):

- **Start development server:**
  ```powershell
  uv run uvicorn virtual_society.api.main:app --host 127.0.0.1 --port 8000 --reload
  ```
- **Run tests:**
  ```powershell
  uv run pytest
  ```
- **Run Ruff lint & format check:**
  ```powershell
  uv run ruff check .
  uv run ruff format --check .
  ```
- **Run Pyright static type check:**
  ```powershell
  uv run pyright
  ```
