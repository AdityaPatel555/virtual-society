# Track: Conversation Intelligence V3 (`conversation_intelligence_v3_20261128`)

## Objective

Upgrade Virtual Society's backend conversation architecture into a context-aware, branch-structured multi-participant system where inhabitants track internal conversation graphs, obey deterministic `@username` recipient routing without unsolicited dogpiling, separate casual/personal conversation from professional lectures, and preserve strict public/private isolation and ₹0 AI inference cost—with `apps/web/` kept visually unchanged.

## Scope

- **Typed Conversation Graph & Message Metadata:** `discussion_id`, `thread_id`, `reply_to_message_id`, `author_id`, `visibility`, `event_type`, `addressed_agent_ids`, `recipient_agent_ids`, `conversation_scope` (`general_discussion | direct_mention | branch_reply`).
- **Deterministic Mention Routing:** Exact `@handle` / `@u/handle` parsing anchored to the ten authoritative inhabitants, distinguishing direct address from incidental/passing mentions, preventing unsolicited society-wide replies on direct `@mentions`, and honoring multi-mention isolation.
- **Layered Context Builder:** 5-layer bounded context (discussion, branch, immediate parent/message, inhabitant cognition/personal context, visibility policy) isolating branches and preventing cross-branch or private contamination.
- **Social Participation Scheduler:** Separate immediate direct-mention queue (`addressed_agent_ids` only) from general public participation, branch continuations, non-repetition gates, and `PASS` silence.
- **Casual Intent & Persistent Personal Context:** Typed `PersonalProfile` data across all ten inhabitants, `casual_preference` intent classification, relevance-gated expertise injection, and zero-relevance memory filtering.
- **Persistence & Idempotent Migration:** SQLite schema upgrade on existing `discussion_messages` table preserving all existing discussions, legacy defaults without fabricated parents, and backward-compatible API/SSE streaming.
- **Verification & Simplification:** 12 critical integration tests, 15-scenario V3 evaluation suite, live local Ollama verification, browser end-to-end check on `http://localhost:5173/`, Ponytail review, and Conductor reconciliation.

## Important Architectural Constraints

1. **Frontend Freeze:** Zero visual, layout, styling, UI component, or Figma (`https://www.figma.com/design/yDMQkIziizlNlTEF5i4EMb`) edits. Chronological stream rendering only; graph metadata stays internal.
2. **Preserve V1/V2 & Day 1–6 Contracts:** Zero changes to Day 6 opinion-update math, `AGENT_FIXTURES`, or existing 10 identities; preserve Naturalness V2 `PASS` gating, grammar-constrained JSON, and fallback notices.
3. **Public/Private Boundaries:** Private discussions and branches must never leak into public prompts, public episodic/semantic memories, beliefs, social relationships, or shared discussion summaries.
4. **Budget & Stack Guardrails:** Strictly ₹0 (`gemma3:4b` local Ollama + free cloud tiers); modular-monolith SQLite only (no Redis, Kafka, vector DB, microservices, or unnecessary dependencies); no automated git commits or pushes.

## Documents

- [Specification](./spec.md)
- [Implementation Plan](./plan.md)

## Status

- **State:** Completed (`[x]`)
- **Started:** 2026-11-28
- **Completed:** 2026-11-28
