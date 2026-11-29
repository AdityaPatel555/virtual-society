# Implementation Plan — Conversation Naturalness V2

## Track Ownership & Workflow

- **Conductor & Integration:** Coordinator
- **Agent 1 (`cognitive-arch`):** Cognitive profiles, social intent classification, conversation context, participation gating, prompts & Ollama sampling optimization (`apps/backend/src/virtual_society/`)
- **Agent 2 (`eval-specialist`):** 15-scenario naturalness dataset, deterministic + qualitative evaluation rubric, live Ollama `gemma3:4b` before/after comparison (`apps/backend/evaluation/`)
- **Agent 3 (`privacy-qa`):** Independent code review, Day 1–6 & new unit/integration tests, public/private memory isolation verification, Phase 1 independence audit, ₹0 cost compliance (`apps/backend/tests/`)

## Phases & Ordered Tasks

### Phase 1 — Setup, Diagnosis & Baseline Capture
- [x] Task 1.1: Inspect repository, existing prompts, router, orchestration, cognition, git status, tests, live Ollama (`gemma3:4b`), and Figma visual baseline.
- [x] Task 1.2: Initialize Conductor track (`index.md`, `spec.md`, `plan.md`) with root-cause diagnosis.
- [x] Task 1.3: Build 15-scenario naturalness evaluation harness (`apps/backend/evaluation/`) and capture live `gemma3:4b` BEFORE baseline transcripts (`results_before.json`).

### Phase 2 — Cognitive Architecture & Natural Prompt Engine (`cognitive-arch`)
- [x] Task 2.1: Add `CommunicationProfile` contract (`cognition/schemas.py`) and distinct profiles for all 10 inhabitants (`cognition/population.py`), preserving existing fixtures and tests.
- [x] Task 2.2: Implement social intent classifier (`cognition/intent.py`) and bounded context / relationship / related-belief helpers (`cognition/memory.py`).
- [x] Task 2.3: Redesign isolated Phase 1 and structured single-call Phase 2 prompts & parsers (`gateway/prompts.py`) eliminating assistant-isms, incorporating voice examples cleanly across all topics, and supporting `PASS` vs grounded conversational actions.
- [x] Task 2.4: Tune per-intent/per-profile token budgets and Ollama Gemma 3 4B sampling parameters (`gateway/router.py`, `orchestration/discussion.py`) plus deterministic non-repetition & natural participation gating (`orchestration/discussion.py`).

### Phase 3 — Evaluation & Qualitative Comparison (`eval-specialist`)
- [x] Task 3.1: Run the identical 15 scenarios against V2 prompts & settings on live `gemma3:4b` (`results_after.json`) with deterministic cliché/length/PASS metrics and 1–5 scoring.
- [x] Task 3.2: Produce inspectable before-and-after comparison transcripts (including New Member Introduction, Genuine Disagreement, Direct `@mention`, Outside Expertise, and Silence/`PASS`), candidly documenting any remaining 4B limitations.

### Phase 4 — Independent Verification, Ponytail Review & Live Browser Check (`privacy-qa` + Coordinator)
- [x] Task 4.1: Add unit/integration tests (`apps/backend/tests/`) covering communication profiles, intent classification, PASS decisions, non-repetition, Phase 1 isolation, public/private memory boundaries, Day 6 math compatibility, and Gemma 3 / router parameters.
- [x] Task 4.2: Run Ponytail simplification/review across all backend changes to eliminate duplicate helpers, excessive prompt tokens, or over-engineering.
- [x] Task 4.3: Run full backend verification (`pytest -v`, `ruff check .`, `ruff format --check .`, `pyright`), frontend verification (`typecheck`, `build` with zero frontend code modified), live browser end-to-end verification, and Conductor review reconciliation.
