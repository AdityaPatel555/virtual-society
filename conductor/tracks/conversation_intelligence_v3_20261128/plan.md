# Implementation Plan — Conversation Intelligence V3

## Track Ownership & Swarm Roles

- **Conductor & Integrator:** Coordinator
- **Agent 1 (`graph-arch`) — Conversation Graph Architect:** Schema contracts (`cognition/schemas.py`, `cognition/graph.py`), SQLite persistence + idempotent migration (`persistence/repository.py`), API response compatibility (`api/routes/discussions.py`).
- **Agent 2 (`routing-cognition`) — Mention Routing & Cognitive Orchestration Specialist:** Persistent `PersonalProfile` data (`cognition/population.py`), `casual_preference` & relevance gating (`cognition/intent.py`, `cognition/memory.py`), 5-layer branch-isolated context & prompt engine (`gateway/prompts.py`), exact mention parser + targeted scheduler (`orchestration/discussion.py`).
- **Agent 3 (`context-privacy-qa`) — Context & Privacy Verifier:** Part 13 12 critical integration tests, legacy migration/privacy tests, Part 14 compact 15-scenario V3 evaluation suite (`evaluation/v3_*`), live Ollama verification, and Ponytail audit (`tests/`, `evaluation/`).

## Ordered Phases & Tasks

### Phase 1 — Repository Audit & Track Setup (Coordinator)
- [x] Task 1.1: Inspect codebase, `discussion.py`, `prompts.py`, `intent.py`, `memory.py`, `population.py`, `repository.py`, `discussions.py`, SQLite live rows (`8f82c494`, `eb8cf467`), git state, and 190 baseline tests.
- [x] Task 1.2: Initialize Conductor track `conversation_intelligence_v3_20261128` (`index.md`, `spec.md`, `plan.md`, `tracks.md`) and launch V3 swarm roster.

### Phase 2 — Conversation Graph & Persistence Migration (`graph-arch`)
- [x] Task 2.1: Define `PersonalProfile`, `ConversationScope`, and message-relationship helpers (`cognition/schemas.py`, `cognition/graph.py`) with strict UUID/backend-owned IDs and deterministic branch resolution.
- [x] Task 2.2: Extend `DiscussionMessageRecord` and implement idempotent SQLite schema migration + legacy backfill + safe API serialization (`persistence/repository.py`, `api/routes/discussions.py`), preserving existing discussions and frontend TypeScript contract compatibility.

### Phase 3 — Deterministic Mention Routing & Social Scheduler (`routing-cognition`)
- [x] Task 3.1: Build strict boundary `parse_mention_routing` separating direct `@handle` addresses from passing mentions/substrings/emails (`orchestration/discussion.py`).
- [x] Task 3.2: Eliminate unsolicited peer fan-out on direct `@mentions`, ensure simultaneous multi-mention isolation, and separate immediate direct waves from organic public turns (`orchestration/discussion.py`).

### Phase 4 — Layered Context, Casual Intent & Persistent Personal Context (`routing-cognition`)
- [x] Task 4.1: Populate grounded `PersonalProfile` entries for all 10 inhabitants (`cognition/population.py`), add `casual_preference` intent + expertise/memory relevance filtering (`cognition/intent.py`, `cognition/memory.py`).
- [x] Task 4.2: Implement 5-layer branch-isolated `build_social_context` and expertise-gated prompts (`gateway/prompts.py`), supporting candid uncertainty / natural non-forced replies on direct mentions and emitting `"routing"` SSE metadata cleanly.

### Phase 5 — Verification, Evaluation, Live Browser Check & Ponytail Review (`context-privacy-qa` + Coordinator)
- [x] Task 5.1: Implement Part 13 Tests 1–12 + migration/branch/casual unit tests (`tests/`) verifying mention exclusivity, branch isolation, passing-mention behavior, legacy SQLite preservation, private isolation, and zero-cost routing.
- [x] Task 5.2: Implement & run compact 15-scenario V3 evaluation suite against live Ollama `gemma3:4b` capturing parent/thread/recipient/context provenance (`evaluation/`).
- [x] Task 5.3: Run live browser verification against `http://localhost:5173/` testing `@maya_builds` exclusive direct mention, `"cat person or dog person?"` casual preference, two branches, and untouched minimal UI.
- [x] Task 5.4: Conduct Ponytail simplification/review across all V3 changes, run full `pytest -v`, `ruff check .`, `ruff format --check .`, `pyright`, and `apps/web` checks, and reconcile Conductor track completion.
