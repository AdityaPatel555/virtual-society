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

## 4. Contextual Intelligence & Continuity Diagnosis + Plan (Addendum)

### Verified Root Causes
1. **Scenario A (Stale `"oat latte"` revival after `"oh lol, i didn't know about that"`):**
   - `intent.py` mapped `"oh lol..."` via `_HUMOR_PATTERN` (`lol`) to `humorous_remark` (`activate_personal_context=True`), while `_format_identity_block` (`prompts.py`) injected `Everyday tastes: oat latte with cinnamon` into Maya's system prompt even when the user merely acknowledged a factual tree-bark explanation.
   - `build_social_context` used a flat `[-4:]` window without distinguishing short conversational acknowledgments (`is_acknowledgment_message`), leaving earlier superseded `"oat latte"` messages in `recent_exchanges` and `covered_points`.
2. **Scenario B (Cross-conversation contamination: Carlos's hatchback tuning leaking into Maya's Python project):**
   - `build_social_context` (`prompts.py`) blindly executed `covered_pool.extend(main_msgs)` on non-casual sub-branches (`technical_question` for `"python project"`), dumping Carlos's main-thread hatchback/dinner messages into `Points already made in thread`.
   - `partition_conversation_context` (`graph.py`) walked `reply_to_message_id` ancestors unconditionally even on contrast/subject-shift turns (`"no i am working on a python project with @maya_builds"`), and `"work"`/`"working"` were missing from `_CONVERSATIONAL_FILLER_TOKENS`, causing false topic overlap with broad OPs.

### Planned Fixes
- Add `is_acknowledgment_message` & contrast-pivot detection in `cognition/intent.py` & `cognition/graph.py`.
- Gate `PersonalProfile.everyday_tastes` strictly to `casual_preference` and opening greetings (never acknowledgments/follow-up humor).
- Tighten `build_social_context` & `partition_conversation_context` so acknowledgments keep only the immediate exchange and sub-branches/divergent turns exclude unrelated sibling/main/ancestor noise.
- Keep memory retrieval strictly topic-overlap-gated (`min_relevance >= 0.25` on light turns/acks), author-attributed, and private/public isolated, and allow brief acknowledgments or `PASS` without forcing trailing questions.
