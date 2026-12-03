# Specification — Virtual Society V1.0 Productization

## 1. Verified Audit Findings & Requirements

All findings below were verified directly against the current repository (`main` at `33f5e84`).

### Milestone A: Reliability & Privacy

#### A1. Private-mode cloud routing asymmetry
- **Confirmed:** Yes. In `apps/backend/src/virtual_society/gateway/router.py` (`ModelRouter._configured_cloud_candidates`, L238–253), `gemini` refuses `private` discussions unless `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true`, whereas `openrouter` and `groq` are appended unconditionally if `OPENROUTER_API_KEY` or `GROQ_API_KEY` is set—and `ModelRouter.generate()` tries cloud candidates before local Ollama.
- **Affected files:** `apps/backend/src/virtual_society/gateway/router.py`, `apps/backend/tests/unit/gateway/test_router_and_prompts.py`.
- **Severity / Priority:** Critical / P0 (Privacy).
- **Acceptance Criterion:** When `visibility == "private"` and `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE` is not `true`, `_configured_cloud_candidates("private")` returns `[]` and `ModelRouter.generate()` routes strictly to local Ollama (or raises `PaidEndpointForbiddenError` if an explicit cloud provider is requested).
- **Required Tests:** Unit tests verifying `openrouter`, `groq`, and `gemini` are excluded for `visibility="private"` by default, allowed when `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true`, and still work for `visibility="public"`.
- **Risks:** Users with cloud keys set and Ollama stopped will see `paused_no_model` on private discussions; this is the intended truthful behavior.

#### A2. Stale `"running"` discussions across backend restarts
- **Confirmed:** Yes. `DiscussionService` (`apps/backend/src/virtual_society/orchestration/discussion.py`, L527–531) stores `_tasks` in memory only. On restart, SQLite rows with `status = "running"` have no corresponding task, causing `subscribe_events()` (L949–966) to loop indefinitely on `__ping__` and the UI to stay stuck with a `Stop` button.
- **Affected files:** `apps/backend/src/virtual_society/orchestration/discussion.py`, `apps/backend/src/virtual_society/persistence/repository.py`, `apps/backend/src/virtual_society/api/main.py`.
- **Severity / Priority:** Critical / P0 (Reliability).
- **Acceptance Criterion:** On `DiscussionService` startup (or lifespan init), any persisted `running` discussion without an active task is reconciled to `paused_no_model` (or `stopped`) with a clear recovery notice and persisted `status`/`paused` SSE event so `Retry` can resume it cleanly.
- **Required Tests:** Integration test simulating a `running` DB row at `DiscussionService` initialization, verifying status reconciliation, `subscribe_events()` termination, and successful `resume_discussion()`.
- **Risks:** None; idempotent startup sweep on a small local SQLite table.

#### A3. Broken `Retry` on paused human follow-up waves
- **Confirmed:** Yes. `DiscussionService.resume_discussion()` (`discussion.py`, L921–926) selects `mode="full"` whenever `record.status in {"paused_no_model", "stopped", "failed"}`. If a discussion paused during a `human_followup` wave, clicking **Retry** re-runs `"full"` instead of answering the human's latest message.
- **Affected files:** `apps/backend/src/virtual_society/orchestration/discussion.py`, `apps/backend/tests/integration/test_discussion_api_sse.py`.
- **Severity / Priority:** High / P0 (Correctness).
- **Acceptance Criterion:** `resume_discussion()` inspects the latest message/phase in the discussion: if the latest human message has not yet received its follow-up wave (e.g., `last_msg.phase == "human"` or no inhabitant reply after the latest human comment), it resumes in `"human_followup"` mode targeting that message's route/mentions; otherwise it resumes `"full"` for unfinished Phase 1/2.
- **Required Tests:** Integration test where `ModelRouter` fails during `add_human_comment` (`paused_no_model`), then recovers and `POST /resume` triggers replies to that human comment in the correct branch.
- **Risks:** Must preserve existing `resume_discussion()` behavior when Phase 1/2 paused before completion.

#### A4. Masked `failed` status & silent SSE disconnection
- **Confirmed:** Yes.
  1. `_fail_discussion()` (`discussion.py`, L1119–1140) emits `"status": "failed"` then `"paused"`, and `applyDiscussionSseEvent()` (`apps/web/src/lib/discussionState.ts`, L294–306) unconditionally sets `status: "paused_no_model"` on `"paused"`.
  2. `DiscussionPage.tsx` (L222–234) passes no `onError` callback to `subscribeToDiscussionStream()`.
- **Affected files:** `apps/web/src/lib/discussionState.ts`, `apps/web/src/pages/DiscussionPage.tsx`, `apps/web/tests/minimalClient.test.ts`.
- **Severity / Priority:** High / P0 (UX / Truthfulness).
- **Acceptance Criterion:** `"paused"` SSE events preserve `"failed"` if status is already `"failed"` (or payload carries `status: "failed"`), and `DiscussionPage.tsx` surfaces a visible connection/stream error banner with a manual **Reconnect / Refresh** action when SSE errors occur while `isRunning`.
- **Required Tests:** Frontend unit tests in `minimalClient.test.ts` for `"failed"` + `"paused"` SSE sequence and connection error state handling.
- **Risks:** `EventSource` fires `onerror` transiently during normal reconnects; UI should distinguish transient reconnecting vs. persistent failure or clear the banner on next received event.

#### A5. Model/Ollama readiness check in the UI
- **Confirmed:** Yes. `/api/v1/providers/status` (`discussions.py`, L207–220) and `getProvidersStatus()` (`api.ts`, L91–93) exist, but `apps/web/src` never calls them.
- **Affected files:** `apps/web/src/pages/HomePage.tsx`, `apps/web/src/lib/api.ts`, `apps/web/tests/societyLobby.test.ts`.
- **Severity / Priority:** High / P0 (First-run UX).
- **Acceptance Criterion:** `HomePage.tsx` queries `getProvidersStatus()` on load and displays a restrained status indicator/banner when neither local Ollama nor a free cloud provider is available (explaining how to start Ollama / pull `qwen3.5:9b`, while still allowing browsing history).
- **Required Tests:** Frontend unit/state tests for provider status banner formatting and backend `/api/v1/providers/status` contract coverage.
- **Risks:** Must not clutter the minimalist Society Lobby when providers are healthy; keep healthy state unobtrusive (e.g., subtle model badge or silent).

#### A6. CI gap for frontend unit tests
- **Confirmed:** Yes. `.github/workflows/ci.yml` (L39–68) runs `pnpm typecheck` and `pnpm build` but does not run `node --experimental-strip-types --test apps/web/tests/*.test.ts`.
- **Affected files:** `.github/workflows/ci.yml`, `apps/web/package.json`, `README.md`.
- **Severity / Priority:** Medium / P0 (Quality Gate).
- **Acceptance Criterion:** `apps/web/package.json` defines `"test"` running all `apps/web/tests/*.test.ts`, and `.github/workflows/ci.yml` executes `pnpm test` on every push/PR.
- **Required Tests:** CI workflow passes with `pnpm test` executing all 3+ frontend test files.
- **Risks:** Node 22 is already configured in `ci.yml`, which supports `--experimental-strip-types`.

---

### Milestone B: Essential User Workflows

#### B1. Inhabitant roster and profiles
- **Confirmed:** Yes. Only `available_handles: list[str]` is returned in `DiscussionOut`; there is no API or UI to inspect the 10 inhabitants' names, roles, expertise, or communication styles.
- **Affected files:** `apps/backend/src/virtual_society/api/routes/discussions.py` (or `inhabitants.py`), `apps/web/src/lib/api.ts`, `apps/web/src/lib/types.ts`, `apps/web/src/pages/HomePage.tsx` (modal/drawer or lightweight roster section).
- **Severity / Priority:** Medium / P1.
- **Acceptance Criterion:** `GET /api/v1/inhabitants` returns the 10 public inhabitant summaries (handle, display name, role/occupation, expertise tags, communication style summary—excluding internal prompt internals), and users can browse them from the lobby/composer without leaving the minimalist aesthetic.
- **Required Tests:** Backend API test for `/api/v1/inhabitants` schema/count and frontend unit test for roster formatting.
- **Risks:** Keep UI restrained (drawer/modal or compact expandable strip) per `product-guidelines.md`.

#### B2. `@mention` autocomplete on `HomePage`
- **Confirmed:** Yes. `DiscussionPage.tsx` (L257–304) has `@mention` autocomplete, while `HomePage.tsx` has none despite `create_discussion()` supporting `@handle` routing.
- **Affected files:** `apps/web/src/pages/HomePage.tsx`, `apps/web/src/lib/format.ts`, `apps/web/tests/minimalClient.test.ts`.
- **Severity / Priority:** Medium / P1.
- **Acceptance Criterion:** Typing `@` in the `HomePage` composer opens the same keyboard-navigable `@mention` suggestion list used on `DiscussionPage`, inserting `@handle ` on Enter/Tab/Click.
- **Required Tests:** Unit tests for shared mention-matching helpers + component/DOM interaction verification.
- **Risks:** Extract shared mention-autocomplete hook/helper so logic is not duplicated between `HomePage.tsx` and `DiscussionPage.tsx`.

#### B3. Discussion deletion and history management
- **Confirmed:** Yes. Neither backend nor frontend supports deleting a discussion.
- **Affected files:** `apps/backend/src/virtual_society/persistence/repository.py`, `apps/backend/src/virtual_society/orchestration/discussion.py`, `apps/backend/src/virtual_society/api/routes/discussions.py`, `apps/web/src/lib/api.ts`, `apps/web/src/components/HistoryDrawer.tsx`.
- **Severity / Priority:** High / P1.
- **Acceptance Criterion:** `DELETE /api/v1/discussions/{id}` cancels any active task, deletes the discussion and its messages/SSE events from SQLite (enforcing `creator_id` authorization), and `HistoryDrawer.tsx` provides a confirmed delete action that updates both History and Recent Conversations.
- **Required Tests:** Backend integration tests (owner delete -> 204/200 + 404 thereafter, non-owner -> 403, active task cancellation) and frontend state/cache invalidation check.
- **Risks:** Public memory consolidation already occurred on completion; deleting a discussion removes its transcript without corrupting cognitive tables.

#### B4. Stable local identity and data recovery
- **Confirmed:** Yes. Identity is a random browser `localStorage` UUID (`vs_viewer_id_v1`). Clearing browser storage or switching browsers hides all discussions (including `public` ones, since `list_discussions` and `list_recent_public_discussions` filter `WHERE creator_id = ?`).
- **Affected files:** `apps/backend/src/virtual_society/persistence/repository.py`, `apps/backend/src/virtual_society/api/routes/discussions.py`, `apps/web/src/lib/viewer.ts`.
- **Severity / Priority:** Medium / P1.
- **Acceptance Criterion:** In single-user local mode, `public` discussions are discoverable in Recent/History regardless of browser storage reset (or a stable local workspace/viewer profile key can be exported/restored), while `private` discussions remain scoped to the active viewer ID with an option to copy/restore the local viewer key.
- **Required Tests:** Backend tests for public visibility across viewer IDs vs. private isolation, plus `viewer.ts` key import/export tests.
- **Risks:** Carefully preserve existing `test_discussion_api_sse.py` viewer isolation assertions—check exact existing tests before changing `list_discussions` / `list_recent_public_discussions` semantics.

#### B5. Discussion export and backup
- **Confirmed:** Yes. No export/backup endpoint or UI action exists.
- **Affected files:** `apps/backend/src/virtual_society/api/routes/discussions.py`, `apps/web/src/pages/DiscussionPage.tsx`, `apps/web/src/lib/api.ts`.
- **Severity / Priority:** Medium / P1.
- **Acceptance Criterion:** Users can export any accessible discussion as clean Markdown or JSON (`GET /api/v1/discussions/{id}/export?format=md|json` or client-side download) directly from `DiscussionPage.tsx`.
- **Required Tests:** Backend/frontend tests verifying exported Markdown/JSON structure and `403` enforcement on unauthorized private discussions.
- **Risks:** Low.

---

### Milestone C: Production-Ready Local Runtime (Windows-First)

#### C1. Production frontend/backend integration & single-command Windows startup
- **Confirmed:** Yes. Currently requires 3 terminals (`ollama serve`, `uvicorn`, `pnpm dev`); `main.py` has no static serving of `apps/web/dist` and hardcodes CORS to `:5173`.
- **Affected files:** `apps/backend/src/virtual_society/api/main.py`, `scripts/` (new PowerShell launcher `start.ps1` / CLI entry), `apps/web/vite.config.ts`.
- **Severity / Priority:** High / P1.
- **Acceptance Criterion:** When `apps/web/dist` exists (or via a single `scripts/start.ps1` command), FastAPI serves the built SPA + `/api` + `/health` on one origin (`http://127.0.0.1:8000`), and `scripts/start.ps1` validates prerequisites (uv, pnpm/dist, Ollama), starts the app, and opens the browser cleanly.
- **Required Tests:** FastAPI `TestClient` test verifying SPA fallback routing and `/api` precedence when static dist is mounted; manual Windows PowerShell smoke run.
- **Risks:** Must not interfere with `pnpm dev` + Vite proxy during development.

#### C2. Configuration, environment validation & first-run diagnostics
- **Confirmed:** Yes. `.env.example` lists unused `POSTGRES_*` vars while omitting `OLLAMA_MODEL`, `OLLAMA_BASE_URL`, `VIRTUAL_SOCIETY_DB_PATH`, `VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE`, and `VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA`.
- **Affected files:** `.env.example`, `apps/backend/src/virtual_society/gateway/router.py`, `apps/backend/src/virtual_society/api/main.py`.
- **Severity / Priority:** Medium / P1.
- **Acceptance Criterion:** `.env.example` accurately documents all active V1.0 runtime variables; startup validates `VIRTUAL_SOCIETY_DB_PATH` writability and logs clear, actionable diagnostics if Ollama is unreachable or configured model is missing.
- **Required Tests:** Unit tests for config validation and helpful error messages.
- **Risks:** Low.

#### C3. Installation and troubleshooting documentation
- **Confirmed:** Yes. `README.md` currently omits `societyLobby.test.ts` from the frontend test command and documents 3-terminal dev startup only.
- **Affected files:** `README.md`, `apps/backend/README.md`, `apps/web/README.md`.
- **Severity / Priority:** Low / P1.
- **Acceptance Criterion:** `README.md` documents single-command V1.0 startup, Windows troubleshooting (Ollama port/VRAM, `paused_no_model`, SQLite path), and exact test commands.
- **Required Tests:** Doc links and commands verified against actual repo paths.
- **Risks:** Low.

---

### Milestone D: Performance & Transparency

#### D1. Measure actual discussion latency & evaluate safe concurrency
- **Confirmed:** Sequential Phase 1 + Phase 2 calls (`discussion.py`, L1447–1496) can take 20–40s+ on GPU.
- **Affected files:** `apps/backend/evaluation/`, `apps/backend/src/virtual_society/orchestration/discussion.py`.
- **Severity / Priority:** Medium / P2.
- **Acceptance Criterion:** Benchmark end-to-end discussion latency (cold + warm) on `qwen3.5:9b`; only parallelize or stream Phase 1 if benchmarks show net wall-clock improvement without degrading Ollama VRAM/KV-cache or Phase 1 isolation invariants.
- **Required Tests:** Benchmark report + Phase 1 isolation invariant tests preserved.
- **Risks:** Local Ollama (`OLLAMA_NUM_PARALLEL` default=1) serializes requests by default; parallelizing client calls without checking Ollama concurrency could cause timeouts rather than speedups.

#### D2. Inspect memory and belief evolution
- **Confirmed:** Yes. Cognitive state changes in SQLite (`inhabitant_beliefs`, `episodic_memories`, `semantic_memories`, `relationships`) have no read-only inspection endpoint or UI.
- **Affected files:** `apps/backend/src/virtual_society/persistence/repository.py`, `apps/backend/src/virtual_society/api/routes/discussions.py`, `apps/web/src/`.
- **Severity / Priority:** Low / P2.
- **Acceptance Criterion:** Read-only endpoint `GET /api/v1/inhabitants/{handle}/state` (and restrained UI drawer/panel) displays current beliefs, recent public memories, and relationship summaries—strictly excluding any private-discussion data.
- **Required Tests:** Backend integration test confirming private discussions never appear in inhabitant state inspection.
- **Risks:** Keep UI minimal and optional so it never clutters the core discussion flow.

#### D3. Observability and diagnostics
- **Confirmed:** Yes. `model_usage` records tokens/latency/provider in SQLite, but there is no diagnostics endpoint or structured summary for troubleshooting slow/failed turns.
- **Affected files:** `apps/backend/src/virtual_society/api/routes/discussions.py`, `apps/backend/src/virtual_society/persistence/repository.py`.
- **Severity / Priority:** Low / P2.
- **Acceptance Criterion:** `/api/v1/providers/status` (or `/api/v1/diagnostics`) and structured backend logging report recent model latency/errors without leaking prompts or secrets.
- **Required Tests:** Unit/integration test for diagnostics payload redaction and accuracy.
- **Risks:** Low.

---

## 2. Realistic Definition of V1.0 Completion

Virtual Society V1.0 is complete when a Windows user can:
1. Launch the app with **one command** (`scripts/start.ps1`), immediately see whether local Ollama (`qwen3.5:9b`) is ready, and get clear guidance if not.
2. Browse the 10 inhabitants, `@mention` them from either the Lobby or Discussion composer, and hold reliable multi-turn public or private discussions with strict private-mode local-only guarantees.
3. Recover cleanly from Ollama stops, SSE drops, or backend restarts (`Retry` resumes the exact interrupted phase, including human follow-ups), and manage their history (delete discussions, export transcripts, inspect public society memory/belief evolution).
4. Pass all backend (`pytest`, `ruff`, `pyright`) and frontend (`typecheck`, `build`, `pnpm test`) checks in CI.
