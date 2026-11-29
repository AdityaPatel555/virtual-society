# Specification — Conversation Intelligence V3

## 1. Audited Root Causes (Verified Against Current Repository & SQLite DB)

1. **Problem A (Mention Hijacking — Verified in DB `eb8cf467` & `discussion.py:1095-1118`):** `_run_human_followup_wave` initializes `responders` with explicit `mentioned_handles` (`is_mentioned=True`) and then checks `if len(responders) < 3:`, unconditionally adding up to `_MAX_MENTION_WAVE_FOLLOWUPS = 2` unmentioned participants (`amara_a11y`, `carlos_mendez`) with `is_mentioned=False`. Direct `@maya_builds` greetings thus trigger immediate uninvited responses from other inhabitants. Additionally, `_MENTION_PATTERN` lacks non-email/non-passing boundaries and distinguishes neither direct address nor multi-mention target isolation.
2. **Problem B (Casual Questions Triggering Work Lectures — Verified in DB `8f82c494`, `intent.py`, `prompts.py`, `population.py`):** `"Are you guys a cat person or a dog person?"` falls into `everyday_question` (`is_light_social=False`, `allow_social_phase=True, max_social_turns=3`), injecting full work expertise (`Knows well: WCAG compliance...`) and speaking habits while `AgentProfile` and `InhabitantCognitiveState` lack persistent personal tastes (`PersonalProfile`). Meanwhile `retrieve_relevant_memories` returns unrelated technical episodes purely on importance/recency weights.
3. **Problem C & D (No Conversation Graph / Undifferentiated Context — `repository.py`, `prompts.py`):** `discussion_messages` lacks `thread_id`, `reply_to_message_id`, `addressed_agent_ids`, `recipient_agent_ids`, `conversation_scope`, `author_id`, `visibility`, and `event_type`. `build_social_context` passes `thread_messages[-4:]` + summary without parent/branch separation.
4. **Problem E (Loose Social Scheduling):** `MENTION_DECISION_JSON_SCHEMA` disallows `PASS` unconditionally, whereas directly mentioned agents must be able to answer, ask clarification, admit uncertainty, or decline without fabricating facts. Unsolicited follow-ups fire too broadly.

## 2. Conversation Graph Specification

- Every `DiscussionMessageRecord` carries backend-owned relationship metadata:
  - `id` (existing UUID `message_id`), `discussion_id`, `author_id`, `created_at`, `content`, `visibility` (`public | private`), `event_type`
  - `reply_to_message_id: str | None`
  - `thread_id: str | None` (equals `discussion_id` for general/root messages; equals branch initiating message `id` for sub-branches)
  - `addressed_agent_ids: list[str]` (inhabitant UUID strings from explicit direct `@username`)
  - `recipient_agent_ids: list[str]` (backend-scheduled target inhabitant UUID strings)
  - `conversation_scope: Literal["general_discussion", "direct_mention", "branch_reply"]`
- **Branch Lifecycle Rules:**
  1. Opening human question is root (`thread_id = discussion_id`, `reply_to_message_id = None`, `conversation_scope = "general_discussion"`).
  2. Phase 1 initial comments attach `reply_to_message_id = root_id`, `thread_id = discussion_id`, `conversation_scope = "general_discussion"`.
  3. An explicit human `@mention` starts a direct interaction branch (`thread_id = msg.id`, `scope = "direct_mention"`) OR continues an existing active branch associated with the addressed inhabitant(s) when following up directly on it.
  4. Multiple participants may join a shared branch later when scheduled organically (e.g., Kenji replies to Maya's initial post -> `thread_id = kenji_msg.id`; Maya later joins Kenji's exchange -> continues `thread_id = kenji_msg.id`, `reply_to_message_id = kenji_msg.id`), while unrelated branches remain isolated.
  5. Visible chronological UI remains flat; graph metadata is backend/persistence metadata only.

## 3. Deterministic Mention Routing Specification

- `parse_mention_routing(text)` uses strict boundaries (`(?<![A-Za-z0-9_./@])@(?:u/)?([A-Za-z0-9_]+)(?![A-Za-z0-9_])`), case-insensitively resolving exact `AVAILABLE_HANDLES` (`AVAILABLE_HANDLES` -> `agent_id`), ignoring unknown handles, substrings (`@maya`), and emails (`alice@maya_builds.com`).
- Distinguishes explicit direct `@mention` from bare-name/passing references (`"Maya thinks..."`, quoted `"@maya_builds"`, or `"about @maya_builds's point, what does everyone think?"`).
- When `direct_handles` is non-empty:
  - **Immediate wave includes ONLY `direct_handles`** — zero unmentioned peers are appended.
  - Multiple explicit mentions (`@maya_builds @kenji_oss`) prepare prompts from the same pre-reply snapshot so neither initial reply sees the other's unobserved output.
  - Scheduled target gets prioritized response opportunity with natural non-fabricated honesty (answer, clarify, admit `"I don't know"`, or graceful `PASS` only if truly nothing to add).

## 4. Layered Context & Casual Intent Specification

- **5 Context Layers:** (1) Discussion (`question`, `topic_key`, concise non-branch-leaking summary, `visibility`); (2) Branch (`thread_id`, `conversation_scope`, branch exchanges only, branch participants); (3) Immediate (`parent_message`, current addressed message, addressee list, interaction kind); (4) Inhabitant (`personality`, `communication`, `personal_profile` if casual/personal, `knowledge` & domain `belief` gated by topic relevance, filtered `public` memories, `emotional_state`, `relationships`); (5) Visibility enforcement (`public` never reads `private`).
- **Casual Preference & Personal Context:** `PersonalProfile` on `InhabitantCognitiveState` stores persistent non-work pet preference, hobbies, everyday tastes, and personal quirk per inhabitant; `casual_preference` intent triggers personal context while suppressing irrelevant professional expertise and non-matching technical memories.

## 5. Persistence, Migration & Acceptance Criteria

- Idempotent SQLite column migration adds new metadata columns to `discussion_messages`, backfilling existing rows safely (`visibility` from parent `discussions`, `thread_id = discussion_id`, `reply_to_message_id = NULL`, `conversation_scope = 'general_discussion'`, never fabricating fake history).
- All 17 Acceptance Criteria (Part 15) and 12 Critical Integration Tests (Part 13) + 15 V3 Evaluation Scenarios (Part 14) + live Ollama + live Playwright/browser verification + Ponytail review must pass with ₹0 inference cost and zero `apps/web/` visual diffs.
