# Plan — Virtual Society V1.0 Productization

Follows TDD and verification gates from [workflow.md](../../workflow.md): write/update tests before or alongside implementation, run targeted tests, then run full backend (`pytest -v`, `ruff check .`, `ruff format --check .`, `pyright`) and frontend (`pnpm typecheck`, `pnpm build`, `pnpm test`) checks before committing and pushing each milestone.

---

## Milestone A: Reliability and Privacy (+ CI Frontend Tests)

- [x] Task: Enforce private-mode local-only routing in `ModelRouter`
  - [x] Add unit tests in `apps/backend/tests/unit/gateway/test_router_and_prompts.py` verifying `openrouter`, `groq`, and `gemini` are skipped for `visibility="private"` unless `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true`.
  - [x] Update `_configured_cloud_candidates` and `_validate_explicit_preference` in `apps/backend/src/virtual_society/gateway/router.py` to enforce the private-mode boundary uniformly across all cloud providers.
- [x] Task: Reconcile stale `running` discussions on backend startup
  - [x] Add integration test verifying `DiscussionService` startup reconciles orphaned `running` SQLite rows to recoverable `stopped` state with a clear restart reason and non-hanging `subscribe_events()`.
  - [x] Implement startup reconciliation in `SQLiteSocietyRepository` / `DiscussionService` (`repository.py`, `discussion.py`, `api/main.py` lifespan).
- [x] Task: Fix `resume_discussion` mode selection for interrupted human follow-ups
  - [x] Add integration test where `add_human_comment` pauses with `paused_no_model` and `POST /resume` resumes `"human_followup"` for that comment's route/mentions.
  - [x] Update `resume_discussion()` in `discussion.py` to detect pending human follow-up vs. incomplete initial/social phases.
- [x] Task: Fix `failed` status masking and SSE disconnect handling in frontend
  - [x] Add unit tests in `apps/web/tests/minimalClient.test.ts` for `"status": "failed"` followed by `"paused"` and SSE error state handling.
  - [x] Update `applyDiscussionSseEvent` in `apps/web/src/lib/discussionState.ts` and pass `onError` + reconnect/refresh UI in `apps/web/src/pages/DiscussionPage.tsx`.
- [x] Task: Surface model/Ollama readiness in `HomePage.tsx`
  - [x] Add frontend unit tests for provider readiness status formatting/states.
  - [x] Query `getProvidersStatus()` in `HomePage.tsx` and render an unobtrusive warning/setup banner when no local or free cloud model is available.
- [x] Task: Wire frontend unit tests into `package.json` and GitHub Actions CI
  - [x] Add `"test"` script in `apps/web/package.json` running all `apps/web/tests/*.test.ts`.
  - [x] Add `pnpm test` step to `.github/workflows/ci.yml`.
- [x] Task: Milestone A Verification & Checkpoint
  - [x] Run full backend and frontend verification gates, commit, and push Milestone A.

---

## Milestone B: Essential User Workflows

- [x] Task: Expose inhabitant roster & profiles API and UI
  - [x] Add backend test for `GET /api/v1/inhabitants` returning the 10 public inhabitant profiles (no internal prompt leakage).
  - [x] Implement `GET /api/v1/inhabitants` in `discussions.py` and a restrained roster drawer/modal accessible from `HomePage.tsx`.
- [x] Task: Add `@mention` autocomplete to `HomePage.tsx`
  - [x] Extract shared mention-autocomplete helper/hook from `DiscussionPage.tsx` and add unit tests.
  - [x] Integrate `@mention` autocomplete into `HomePage.tsx` composer.
- [x] Task: Implement discussion deletion and history management
  - [x] Add backend integration tests for `DELETE /api/v1/discussions/{id}` (owner success, 403 non-owner, 404 missing, active task cancellation).
  - [x] Implement `delete_discussion` in `repository.py`, `discussion.py`, `discussions.py`, `api.ts`, and confirmed delete action in `HistoryDrawer.tsx`.
- [x] Task: Improve local identity stability & key backup/restore
  - [x] Verify existing viewer-isolation tests in `test_discussion_api_sse.py` and `test_society_lobby` before designing single-user local viewer recovery (local viewer key export/import in UI + clear public vs. private semantics).
  - [x] Implement viewer key export/restore in `apps/web/src/lib/viewer.ts` and UI, with tests.
- [x] Task: Add discussion export (Markdown / JSON)
  - [x] Add tests for `GET /api/v1/discussions/{id}/export` (Markdown & JSON formatting, private `403` check).
  - [x] Implement export endpoint and download button in `DiscussionPage.tsx`.
- [x] Task: Milestone B Verification & Checkpoint
  - [x] Run full backend and frontend verification gates, commit, and push Milestone B.

---

## Milestone C: Production-Ready Local Runtime (Windows-First)

- [x] Task: Serve built frontend SPA from FastAPI and configure production CORS/env
  - [x] Add FastAPI test verifying SPA fallback serving from `apps/web/dist` without shadowing `/api/*` or `/health`.
  - [x] Update `apps/backend/src/virtual_society/api/main.py` to optionally mount `apps/web/dist` and support configurable CORS origins via env.
- [x] Task: Create single-command Windows startup script (`scripts/start.ps1`)
  - [x] Write `scripts/start.ps1` to check `uv`, `pnpm`/built `dist`, and Ollama (`127.0.0.1:11434` + `qwen3.5:9b`), start the unified FastAPI server, and open `http://127.0.0.1:8000`.
  - [x] Smoke-test `scripts/start.ps1` end-to-end on Windows PowerShell.
- [x] Task: Clean up `.env.example`, startup config validation, and documentation
  - [x] Align `.env.example` with actual V1.0 SQLite/Ollama/free-cloud/CORS env vars and add startup DB path writability validation.
  - [x] Update `README.md`, `apps/backend/README.md`, and `apps/web/README.md` with V1.0 single-command setup, troubleshooting, and accurate test commands.
- [x] Task: Milestone C Verification & Checkpoint
  - [x] Run full backend and frontend verification gates, commit, and push Milestone C.

---

## Milestone D: Performance and Transparency

- [x] Task: Benchmark end-to-end discussion latency on local `qwen3.5:9b`
  - [x] Measure cold and warm Phase 1 + Phase 2 wall-clock timings and document empirical results in `apps/backend/evaluation/`.
  - [x] Evaluate bounded Phase 1 concurrency vs. sequential execution; implement optimization only if benchmarks prove net improvement without VRAM/timeout regression.
- [x] Task: Expose read-only inhabitant memory & belief evolution inspector
  - [x] Add backend integration tests confirming `GET /api/v1/inhabitants/{handle}/state` exposes public beliefs/memories/relationships while strictly excluding private discussions.
  - [x] Implement endpoint and restrained UI view in the inhabitant roster modal/drawer.
- [x] Task: Add lightweight diagnostics endpoint and structured provider/latency logging
  - [x] Add unit/integration tests for `/api/v1/diagnostics` (recent usage stats, redacted config summary, zero secret leakage).
  - [x] Implement diagnostics endpoint and clean structured logging.
- [x] Task: Milestone D Verification & Checkpoint
  - [x] Run full backend and frontend verification gates, mark track `[x]`, commit, and push Milestone D.
