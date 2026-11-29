# V4 Specification

## 1. Local Model (`qwen3.5:9b`)
- Verified on RTX 5050 Laptop GPU (8 GB VRAM): `qwen3.5:9b` Q4_K_M at `num_ctx=4096` with `think=False` loads `100% GPU` (`5.6 GB`, ~1.89s warm latency, `45.5 tok/s`, `7/7` schema JSON vs `6/7` for `gemma3:4b` and `json=False`/8.4s when `think=True`).
- `DEFAULT_OLLAMA_MODEL = "qwen3.5:9b"`, `OLLAMA_MODEL` env var overrides cleanly (`gemma3:4b` rollback preserved).
- Structured JSON and social calls disable Ollama `think` mode for `qwen3.5` unless explicitly requested so `num_predict` is never exhausted by `<think>` tokens.

## 2. Nested Threading & Composer UX (`apps/web`)
- `CreateCommentRequest` accepts `reply_to_message_id: str | None = None`.
- `DiscussionPage` builds a tree from `reply_to_message_id` (root question and missing/orphaned targets remain top-level; siblings sorted by `sequence_number`, `created_at`, `id`; indentation capped visually for deep mobile/desktop nesting).
- Every comment row exposes a compact `Reply` control; clicking it activates `"Replying to u/<handle>"` bar above the composer with `Cancel`, sends `reply_to_message_id` on submit, and resets composer target afterwards.
- Collapse/expand toggle appears only on parent nodes with `>= 2` descendant replies, showing `"Show X replies"` / `"Hide replies"`.
- Zero changes to `HomePage`; no avatars, votes, reactions, badges, or profiles.

## 3. Multi-Turn Continuity, Topic Switching & Mixed Routing (`apps/backend`)
- Precedence: `explicit reply_to_message_id` > `explicit @mention` > `validated active branch` > `general discussion`.
- Mixed case (Reply to A while `@mention`ing B): new human comment stays visually attached under `A` (`reply_to_message_id = A.id`), routes exclusively to `B`, and context walks the ancestor chain so `B` sees `A` and the human's reply.
- Topic-switch detection: unrelated new topic directed at an inhabitant creates a clean branch/topic focus and stops prior work/sleeping/project episodes from overriding the new topic.
- Immediate-context priority: prompt presents immediate parent/ancestor exchange -> active branch turns -> OP -> curated relevant memories; short ambiguous follow-ups (*"What about you?"*, *"Why?"*, *"Tell me more."*) inherit the active branch's conversational register (`casual_greeting` / `casual_preference`) without dragging professional occupation rules in.
