# Track: Conversation V4 (`conversation_v4_20261129`)

## Objective

Upgrade Virtual Society's default local model to verified `qwen3.5:9b` (`num_ctx=4096`, `think=false`, `100% GPU`), introduce Reddit-style nested conversation threads with explicit `Reply` controls and multi-reply collapse in `DiscussionPage`, and fix multi-turn continuity, topic switching, immediate-context ordering, and mixed parent + `@mention` routing.

## Scope

- **Model Upgrade & Calibration:** Benchmark `qwen3.5:9b` vs `gemma3:4b`, switch `DEFAULT_OLLAMA_MODEL` to `qwen3.5:9b` with `think=False` and `num_ctx=4096`, preserving `gemma3:4b` via `OLLAMA_MODEL` env fallback, at strictly ₹0 inference cost.
- **Nested Thread API & Client Types:** Accept optional `reply_to_message_id` on `POST /api/v1/discussions/{id}/comments`, expose graph metadata (`reply_to_message_id`, `thread_id`, `addressed_agent_ids`, `recipient_agent_ids`, `conversation_scope`) in TypeScript types and API client.
- **Reddit-Style Nested Thread UI:** Build deterministic nested comment tree in `DiscussionPage`, add compact `Reply` action per comment driving `"Replying to u/<handle>"` composer mode with Cancel, subtle vertical connectors/indentation, and minimal collapse/expand only for multi-reply branches. Keep `HomePage` completely untouched.
- **Multi-Turn Continuity & Routing Precedence:** Enforce `reply_to_message_id > @mention > validated branch > broad discussion`, ancestor-chain lookup across nested/mixed parent+`@mention` replies, topic-switch detection, immediate-context-first prompt ordering, and casual/ambiguous short follow-up continuity.
- **Verification & Live Evaluation:** Pass V4 automated unit/integration tests (`Tests A–H`), live `qwen3.5:9b` stateful evaluation, full backend/frontend verification suite, live browser check, and Ponytail quality review.

## Documents

- [Specification](./spec.md)
- [Implementation Plan](./plan.md)

## Status

- **State:** Completed (`[x]`)
- **Started:** 2026-11-29
- **Completed:** 2026-11-29
