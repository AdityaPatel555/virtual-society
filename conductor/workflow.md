# Project Workflow — Virtual Society (Local Non-Commit Mode)

## Guiding Principles

1. **Plan as Source of Truth:** Track active tasks in `conductor/tracks/<track_id>/plan.md` (`[ ]` pending, `[~]` in progress, `[x]` completed).
2. **Test-Driven Verification:** Write/update deterministic unit and integration tests for new contracts before or alongside implementation, keeping live Ollama evaluations cleanly separated from deterministic fake-router unit tests.
3. **Zero Unrequested Commits:** Do NOT commit or push Conductor artifacts or source edits automatically; leave clean verified working-tree diffs for user inspection.
4. **Preserve Existing Work & Frontend Freeze:** Keep all Day 1–6 domain contracts/math intact and keep `apps/web/` visually unchanged.

## Task Lifecycle

1. Mark the active task `[~]` in `plan.md`.
2. Implement focused, minimal changes respecting `code_styleguides/`.
3. Verify immediately via targeted tests + full backend/frontend verification gates (`pytest -v`, `ruff check .`, `ruff format --check .`, `pyright`, `pnpm typecheck`, `pnpm build`).
4. Mark completed tasks `[x]` in `plan.md` and note key findings or empirical trade-offs directly in the track notes.
