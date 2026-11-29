# Specification — Conversation Naturalness V2

## 1. Root-Cause Diagnosis of Existing Behaviour

Direct inspection of `gateway/prompts.py`, `gateway/router.py`, `cognition/schemas.py`, `cognition/memory.py`, `cognition/population.py`, and `orchestration/discussion.py` established ten concrete root causes:

1. **Every message treated as a Q&A essay prompt:** `build_initial_opinion_prompt` unconditionally frames every user message as *"A user opened a new discussion question... Give your independent opening comment... strictly from your own perspective"*. Greetings, casual remarks, humor, and personal concerns receive multi-sentence essays instead of natural social reactions.
2. **Heavy, prescriptive uniform system prompt (`_format_identity_block`):** Every call receives the same ~350-token 12-item instruction block (`Core values`, `Strengths you know deeply`, `Natural blind spots`, `Reasoning style`, `Voice & length: aim for roughly N words`, `Strict output rules`) regardless of message intent or conversational rhythm, priming `gemma3:4b` toward polite RLHF assistant prose.
3. **Missing communication dimensions:** Personality traits map to boilerplate prose sentences (`"Balances prior judgment with selective openness..."`) and lack conversational tendencies (directness, humour tendency, conversational initiative, questioning tendency, emotional expressiveness, analytical depth, disagreement comfort, communication rhythm).
4. **Voice examples gated to one hardcoded topic:** `prompts.py:134` skips `voice.voice_examples` unless `topic_key == DEFAULT_TOPIC_KEY`, depriving every other topic of vocal rhythm anchors.
5. **Over-participation & forced Phase 1 volume:** `select_participants` picks 4–5 inhabitants even for a casual greeting or niche unfamiliar query; Phase 2 runs up to `_MAX_SOCIAL_TURNS = 6` turns without checking semantic/lexical argument duplication before calling the LLM, causing near-duplicate replies (`hannah_qa_lead` and `priya_recruits` echoing identical critiques).
6. **Weak social PASS & structured decision:** Asking `gemma3:4b` in plain prose `"Output ONLY your plain forum comment text (or the single word PASS)"` rarely triggers `PASS`, whereas unparsed conversational turns lack structured distinction between reacting, asking, challenging, or silently passing.
7. **Flat context injection:** `build_social_turn_prompt` passes raw `thread_messages[-10:]` with identical system scaffolding on every turn instead of highlighting what peers already covered, separating the inhabitant's own earlier comment, and surfacing relevant public social relationships (`trust`, `respect`, `affinity`, prior disagreements).
8. **Exact-slug belief lookup & gratuitous research:** Prior beliefs only match exact `topic_key`, and public Wikipedia lookup fires on casual/personal posts whenever enabled.
9. **Uniform high token caps & untuned Gemma 3 sampling:** `max_tokens=320`/`280` applies identically to terse responders (`tessa_k_ops`, 28w) and casual greetings; Ollama `num_ctx`, `top_p`, `top_k`, and `min_p` are left unset/default (`temperature=0.68-0.72` only).
10. **Small-model ceiling (`gemma3:4b`):** A quantized 4.3B model (`Q4_K_M`) naturally defaults toward assistant politeness and repetitive sentence openers under complex multi-rule system prompts; prompt brevity, intent classification, dynamic output caps, and explicit silence gating must work *with* a 4B model rather than overloading it, while remaining honest about any remaining 4B limitations.

---

## 2. Behavioural & Technical Requirements

### 2.1 Social Intent Classification
- Deterministic zero-LLM classifier (`cognition/intent.py`) categorizing incoming prompts/contexts into:
  - `social_introduction`
  - `casual_greeting`
  - `humorous_remark`
  - `personal_concern`
  - `everyday_question`
  - `technical_question`
  - `controversial_opinion`
  - `outside_expertise`
- Intent informs participant count (e.g. 2–3 for greetings/intro vs 3–5 for substantive debates), Wikipedia eligibility (substantive factual/technical topics only), prompt structure, and `max_tokens`.

### 2.2 Individual Communication Profiles
- Add `CommunicationProfile` (`cognition/schemas.py` & `population.py`) preserving all existing `AgentProfile`, `VoiceProfile`, `AgentPersonality`, `KnowledgeProfile`, `EmotionalState`, beliefs, memories, and relationships intact.
- Dimensions (`directness`, `humor_tendency`, `initiative`, `questioning_tendency`, `emotional_expressiveness`, `analytical_depth`, `disagreement_comfort`, `typical_length_band`, `rhythm_note`) represent flexible tendencies that interact with intent and emotional state without reducing characters to catchphrases or slang.

### 2.3 Participation Gating & Combined Structured Social Turns
- Deterministic novelty/coverage pre-screen avoids wasteful LLM calls when peers have already expressed substantially similar arguments (unless the agent brings contrasting stance, specific correction, or was `@mentioned`).
- Phase 2 / follow-up uses a single structured JSON call (`action`: `"PASS" | "REACT" | "ASK" | "CHALLENGE" | "REPLY"`, internal `reason` never displayed, optional `message` shown in thread), avoiding double model calls per turn while ensuring reliable `PASS` and honest uncertainty admission.
- Even on direct `@mentions`, inhabitants may candidly admit lacking expertise or brevity-reply instead of inventing authoritative-sounding fluff.

### 2.4 Bounded Rich Thread Context
- Separate OP (`u/you`), concise covered-points summary, own earlier message (explicit anti-repetition cue), most recent 3–4 direct messages, and public social relationship affinity/disagreement context for co-participants.
- Support related-topic public belief lookup beyond exact `topic_key` equality while enforcing strict `visibility == 'public'` filtering.

### 2.5 Model-Specific Tuning & Zero-Cost Routing
- Keep `ModelRouter` strictly ₹0 (`validate_zero_cost_target`, OpenRouter `:free` + `allow_fallbacks: false`, Groq/Gemini allowlists, Gemini disabled for private by default, Ollama `gemma3:4b` automatic fallback + session notice).
- Tune per-intent and per-profile token limits & Ollama sampling parameters (`top_p`, `top_k`, `min_p`, `repeat_penalty`, `num_ctx`).

---

## 3. Acceptance Criteria

1. Social introductions & casual greetings yield natural short replies (no essay paragraphs or customer-service advice).
2. Generic assistant clichés (`"Great question!"`, `"I appreciate your perspective"`, restating the prompt, forced closing summaries, habitual follow-up questions) drop measurably vs baseline on real Ollama `gemma3:4b` runs.
3. Inhabitants demonstrate recognizable vocal differences (length, directness, humor, domain focus, disagreement comfort) while adapting naturally to context.
4. Inhabitants genuinely `PASS` when they have nothing new to add or when covered by peers; duplicate arguments drop.
5. `@mentions`, Phase 1 isolation, Day 6 opinion math consolidation, public/private memory boundaries, HTTP 403 privacy checks, and all existing backend + frontend tests pass.
6. Frontend visual layout and Figma baseline remain completely unchanged.
