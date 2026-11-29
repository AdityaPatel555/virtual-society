# Track: Conversation Naturalness V2 (`natural_conversation_v2_20261128`)

## Objective

Upgrade Virtual Society's backend conversational intelligence so its ten persistent synthetic inhabitants (`u/maya_builds` through `u/hannah_qa_lead`) interact as believable, distinct online community participants rather than helpful Q&A assistants, while keeping the minimal frontend (`apps/web/`) visually unchanged and staying strictly within ₹0 AI inference.

## Scope

- Backend prompt architecture (`apps/backend/src/virtual_society/gateway/prompts.py`)
- Social intent recognition & context shaping (`apps/backend/src/virtual_society/cognition/`, `orchestration/`)
- Typed individual communication profiles (`apps/backend/src/virtual_society/cognition/schemas.py`, `population.py`)
- Single-call participation decision (`PASS` vs grounded social action) & non-repetition filtering (`orchestration/discussion.py`)
- Gemma 3 4B / zero-cost provider sampling & token-budget optimization (`apps/backend/src/virtual_society/gateway/router.py`)
- Inspectable 15-scenario before-and-after evaluation suite (`apps/backend/evaluation/`) & comprehensive unit/integration tests (`apps/backend/tests/`)

## Important Architectural Constraints

1. **Frontend Freeze:** Zero visual, layout, component, or design modifications to `apps/web/` or Figma reference (`https://www.figma.com/design/yDMQkIziizlNlTEF5i4EMb`).
2. **Isolation & Privacy Invariants:** Phase 1 initial responses must never see peer opinions; private discussions must never leak into public memory, beliefs, emotions, or social relationships, nor return data to unauthorized viewers.
3. **Preserve Existing Contracts:** Day 1–6 schemas, fixtures (`tests/fixtures/`), `opinion_math.py`, and all 177 existing tests must continue passing without degrading belief/opinion evolution math.
4. **Zero-Cost Policy:** ₹0 budget (`gemma3:4b` via local Ollama primary fallback + strictly free cloud tiers with `PaidEndpointForbiddenError` guardrails).

## Documents

- [Specification & Diagnosis](./spec.md)
- [Implementation Plan](./plan.md)

## Status

- **State:** Completed (`[x]`)
- **Started:** 2026-11-28
- **Completed:** 2026-11-28
