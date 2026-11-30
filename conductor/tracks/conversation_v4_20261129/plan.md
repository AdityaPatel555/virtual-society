# V4 Implementation Plan

## Phases & Tasks

- [x] **Task 1 — Benchmark `qwen3.5:9b` vs `gemma3:4b` & create Conductor V4 track**
  - Verify Ollama daemon, `qwen3.5:9b` VRAM/latency/JSON (`think=False` vs `True`, `num_ctx=4096` vs `8192`), save `apps/backend/evaluation/v4_model_benchmark.{json,md}`, create V4 track.
- [x] **Task 2 — Backend V4 upgrade (`v4-backend`)**
  - Promote `qwen3.5:9b` default + `"think": False` for `qwen3*` in `gateway/router.py`; keep `gemma3:4b` fallback.
  - Add `reply_to_message_id` to `CreateCommentRequest` & `post_human_comment` in `api/routes/discussions.py`.
  - Fix ancestor-chain context walking, topic-switch detection, mixed parent+`@mention` routing, register inheritance on short ambiguous follow-ups, immediate-context-first prompt ordering, and anti-repetition in `cognition/{graph,intent}.py`, `gateway/prompts.py`, and `orchestration/discussion.py`.
- [x] **Task 3 — Frontend Reddit-style nested threads (`v4-frontend`)**
  - Extend `DiscussionMessage` types & `postComment(id, content, replyToMessageId?)` in `apps/web/src/lib/{types,api,discussionState}.ts`.
  - Add deterministic tree builder, subtle vertical connectors, per-comment `Reply` button, `"Replying to u/<handle>"` composer state with Cancel, and minimal collapse/expand for multi-reply branches in `DiscussionPage.tsx` (`HomePage.tsx` untouched).
- [x] **Task 4 — V4 multi-turn automated tests (`Tests A–H`) & live `qwen3.5:9b` evaluation**
  - Add V4 integration/unit tests covering `Tests A–H` and frontend tree/reply tests; run live `qwen3.5:9b` multi-turn stateful eval (`evaluation/v4_live_eval.{json,md}`).
- [x] **Task 5 — Full verification, browser QA, Ponytail review, Figma check & final push**
  - Run full pytest/ruff/pyright + web typecheck/build/tests; verify live desktop & mobile UI in browser subagent (`flash`); check Figma quota/update; apply Ponytail simplification pass; reconcile track & push to `origin/main`.
- [x] **Task 6 — Contextual Intelligence & Continuity Fix (Scenarios A & B)**
  - Added acknowledgment & contrast-pivot detection, gated `PersonalProfile` tastes on non-preference acknowledgments, stopped blind `main_msgs`/unrelated-ancestor injection into sub-branches, verified assembled prompts deterministically, and evaluated live on `qwen3.5:9b`.
