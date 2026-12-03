"""Multi-phase discussion orchestration, participant selection, and SSE broadcasting."""

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import AsyncGenerator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from virtual_society.cognition.graph import (
    BranchRouteDecision,
    author_id_for_handle,
    handle_for_author_id,
    is_branch_topic_continuation,
    is_topic_switched_from_op,
    partition_conversation_context,
    resolve_human_comment_route,
    resolve_inhabitant_reply_route,
)
from virtual_society.cognition.intent import (
    SocialIntentProfile,
    assess_domain_familiarity,
    classify_social_intent,
    generation_params_for,
    has_technical_or_outside_markers,
    is_acknowledgment_message,
    resolve_communication_profile,
)
from virtual_society.cognition.memory import (
    ConsolidationMessage,
    RetrievedMemory,
    consolidate_public_discussion,
    derive_topic_key,
    retrieve_relevant_belief,
    retrieve_relevant_memories,
    tokenize_keywords,
)
from virtual_society.cognition.population import (
    AVAILABLE_HANDLES,
    INHABITANTS,
    INHABITANTS_BY_HANDLE,
)
from virtual_society.cognition.schemas import ConversationScope, InhabitantCognitiveState
from virtual_society.core.logging import (
    classify_error_category,
    log_runtime_event,
    redact_sensitive_text,
)
from virtual_society.gateway.prompts import (
    V2_STRUCTURED_SOCIAL_JSON,
    ThreadContextMessage,
    build_initial_opinion_prompt,
    build_social_context,
    build_social_turn_prompt,
    clean_comment_text,
    parse_social_decision,
    social_decision_schema_for,
)
from virtual_society.gateway.research import ResearchSnippet, fetch_public_wikipedia_context
from virtual_society.gateway.router import (
    ChatMessage,
    ModelCallRequest,
    ModelRouter,
    ModelUnavailableError,
    PaidEndpointForbiddenError,
    ProviderStatusSnapshot,
    TextModelGateway,
)
from virtual_society.persistence.repository import (
    CheckpointResponder,
    DatabaseHealthStatus,
    DiscussionExecutionState,
    DiscussionMessageRecord,
    DiscussionNotFoundError,
    DiscussionRecord,
    DiscussionSummary,
    ModelUsageRecord,
    SocietyRepository,
    SQLiteSocietyRepository,
    UsageDiagnosticsSummary,
    Visibility,
)

_MENTION_PATTERN = re.compile(r"(?<![A-Za-z0-9_./@])@(?:u/)?([A-Za-z0-9_]+)(?![A-Za-z0-9_])")
_STRICT_THIRD_PERSON_PREP_PATTERN = re.compile(
    r"(?:^|\b)(?:about|regarding|concerning|speaking\s+of|talking\s+about|unlike|"
    r"versus|vs\.?|citing|referencing|per)\s*$",
    re.IGNORECASE,
)
_SOFT_THIRD_PERSON_PREP_PATTERN = re.compile(
    r"(?:^|\b)(?:like|with|from|to|than|on|for)\s*$",
    re.IGNORECASE,
)
_GROUP_BROADCAST_PATTERN = re.compile(
    r"\b(?:everyone|everybody|anyone|anybody|all\s+of\s+you|you\s+all|y'all|"
    r"folks|the\s+rest\s+of\s+you|others)\b",
    re.IGNORECASE,
)
_TERMINAL_STATUSES = frozenset({"completed", "stopped", "paused_no_model", "failed"})
_MAX_SOCIAL_TURNS = 6
_MAX_MENTION_WAVE_FOLLOWUPS = 2
RESTART_RECOVERY_REASON = (
    "The application restarted while this discussion was running. You can resume it."
)
_CONTRAST_MARKERS = frozenset(
    {
        "disagree",
        "however",
        "actually",
        "wrong",
        "missing",
        "incomplete",
        "insufficient",
        "though",
        "instead",
        "counter",
        "pushback",
        "ban",
        "bans",
        "prohibit",
        "locks",
        "not",
    }
)

compute_generation_budget = generation_params_for


def should_skip_redundant_turn(
    *,
    state: InhabitantCognitiveState,
    handle: str,
    question: str,
    topic_key: str,
    thread_messages: Sequence[ThreadContextMessage],
    intent: SocialIntentProfile | None = None,
    explicitly_mentioned: bool = False,
) -> bool:
    """Level 0 deterministic pre-screen skipping redundant or out-of-scope turns."""
    if explicitly_mentioned:
        return False

    resolved_intent = intent or classify_social_intent(question)
    if resolved_intent.intent in {"social_introduction", "casual_greeting"}:
        if any(m.author_handle == handle for m in thread_messages) or len(thread_messages) >= 3:
            return True

    own_indices = [i for i, m in enumerate(thread_messages) if m.author_handle == handle]
    if own_indices:
        last_own_idx = own_indices[-1]
        own_text = thread_messages[last_own_idx].content
        subsequent = thread_messages[last_own_idx + 1 :]
        if not subsequent:
            return True

        own_tokens = set(tokenize_keywords(own_text))
        q_tokens = set(tokenize_keywords(f"{question} {topic_key.replace('-', ' ')}"))
        handle_mention = f"@{handle.lower()}"
        all_echo = True
        for sub in subsequent:
            sub_lower = sub.content.lower()
            if handle_mention in sub_lower or "?" in sub.content:
                return False
            sub_words = set(re.findall(r"[a-z]+", sub_lower))
            if sub_words & _CONTRAST_MARKERS:
                all_echo = False
                continue
            sub_tokens = set(tokenize_keywords(sub.content))
            shared = own_tokens & sub_tokens
            jaccard = len(shared) / max(1, len(own_tokens | sub_tokens))
            topic_grounded_echo = (len(shared & q_tokens) >= 1 and jaccard >= 0.25) or len(
                shared
            ) >= 5
            if not topic_grounded_echo:
                all_echo = False
        if all_echo:
            return True

    if not own_indices and len(thread_messages) >= 2:
        fam_score, is_outside = assess_domain_familiarity(state, question, topic_key=topic_key)
        has_belief = (
            retrieve_relevant_belief(state.beliefs, topic_key=topic_key, query_text=question)
            is not None
        )
        mems = retrieve_relevant_memories(
            episodic_memories=state.episodic_memories,
            semantic_memories=state.semantic_memories,
            query_text=question,
            topic_key=topic_key,
            top_k=1,
        )
        has_mem = bool(mems and mems[0].score >= 0.45)
        if (
            is_outside or (resolved_intent.intent == "technical_question" and fam_score == 0.0)
        ) and (not has_belief and not has_mem):
            return True

    return False


def _is_near_duplicate_reply(
    reply: str,
    existing_messages: Sequence[DiscussionMessageRecord | ThreadContextMessage],
    *,
    author_handle: str | None = None,
    jaccard_threshold: float = 0.85,
    min_jaccard_words: int = 6,
) -> bool:
    """Skip organic or repeated replies that echo an existing message almost verbatim."""
    cand_words = re.findall(r"[a-z0-9]+", reply.lower())
    if not cand_words:
        return True
    cand_norm = " ".join(cand_words)
    cand_set = set(cand_words)
    for msg in existing_messages:
        if getattr(msg, "phase", None) == "question":
            continue
        if author_handle is not None and msg.author_handle != author_handle:
            continue
        msg_words = re.findall(r"[a-z0-9]+", msg.content.lower())
        if not msg_words:
            continue
        if cand_norm == " ".join(msg_words):
            return True
        if len(cand_set) >= min_jaccard_words:
            msg_set = set(msg_words)
            if len(cand_set & msg_set) / len(cand_set | msg_set) >= jaccard_threshold:
                return True
    return False


@dataclass(frozen=True, slots=True)
class StreamEnvelope:
    """Single live or replayed SSE frame emitted by ``DiscussionService``."""

    event: str
    data: dict[str, Any]
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class _ResumePlan:
    """Resolved target execution plan for ``resume_discussion``."""

    mode: Literal["full", "human_followup"] | None
    execution_state: DiscussionExecutionState | None = None
    mentioned_handles: tuple[str, ...] = ()
    trigger_text: str = ""
    responders: tuple[tuple[str, bool], ...] = ()
    human_message_id: str | None = None
    target_thread_id: str | None = None
    conversation_scope: ConversationScope = "general_discussion"
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class MentionRoutingResult:
    """Zero-LLM mention routing separation of direct addresses vs incidental references."""

    direct_handles: tuple[str, ...]
    incidental_handles: tuple[str, ...]

    @property
    def has_direct_mentions(self) -> bool:
        return bool(self.direct_handles)

    @property
    def all_handles(self) -> tuple[str, ...]:
        ordered = list(self.direct_handles)
        for handle in self.incidental_handles:
            if handle not in ordered:
                ordered.append(handle)
        return tuple(ordered)


def _is_incidental_mention(text: str, start: int, end: int) -> bool:
    before = text[:start]
    after = text[end:]

    # Possessive reference ("@maya_builds's point") talks about the handle in third person.
    if re.match(r"^(?:'s|’s)\b", after):
        return True

    # Quoted mention ('"@maya_builds"' or '`@maya_builds`') references text rather than addressing.
    before_trimmed = before.rstrip()
    after_trimmed = after.lstrip()
    if (
        (
            before_trimmed.endswith(("'", "‘", '"', "“", "`"))
            and after_trimmed.startswith(("'", "’", '"', "”", "`"))
        )
        or before.count('"') % 2 == 1
        or before.count("`") % 2 == 1
        or before.count("“") > before.count("”")
    ):
        return True

    if _STRICT_THIRD_PERSON_PREP_PATTERN.search(before_trimmed):
        return True

    if _SOFT_THIRD_PERSON_PREP_PATTERN.search(before_trimmed) and _GROUP_BROADCAST_PATTERN.search(
        text
    ):
        return True

    return False


def parse_mention_routing(text: str) -> MentionRoutingResult:
    """Parse strict-boundary ``@handle`` addresses vs quoted/possessive/passing references."""
    by_lower = {handle.lower(): handle for handle in AVAILABLE_HANDLES}
    direct: list[str] = []
    incidental: list[str] = []

    for match in _MENTION_PATTERN.finditer(text):
        canonical = by_lower.get(match.group(1).lower())
        if canonical is None:
            continue
        if _is_incidental_mention(text, match.start(), match.end()):
            if canonical not in direct and canonical not in incidental:
                incidental.append(canonical)
        else:
            if canonical not in direct:
                direct.append(canonical)
            if canonical in incidental:
                incidental.remove(canonical)

    return MentionRoutingResult(
        direct_handles=tuple(direct),
        incidental_handles=tuple(incidental),
    )


def parse_mentions(text: str) -> list[str]:
    """Extract ordered unique directly addressed inhabitant handles via ``@handle``."""
    return list(parse_mention_routing(text).direct_handles)


def select_participants(
    question: str,
    states: dict[UUID, InhabitantCognitiveState],
    *,
    topic_key: str,
    visibility: Visibility,
    min_count: int | None = None,
    max_count: int | None = None,
    intent: SocialIntentProfile | None = None,
) -> list[str]:
    """Select intent-appropriate relevant inhabitants plus a contrasting perspective."""
    resolved_intent = intent or classify_social_intent(question)
    raw_min = min_count if min_count is not None else resolved_intent.participant_min
    raw_max = max_count if max_count is not None else resolved_intent.participant_max
    min_bound = max(1, min(raw_min, len(INHABITANTS)))
    max_bound = max(min_bound, min(raw_max, len(INHABITANTS)))

    query_tokens = set(tokenize_keywords(question))
    if resolved_intent.is_light_social or resolved_intent.intent == "outside_expertise":
        target_count = min_bound if len(query_tokens) <= 6 else min(max_bound, min_bound + 1)
    else:
        target_count = 4 if len(query_tokens) <= 5 else 5
    target_count = max(min_bound, min(max_bound, target_count))

    scored: list[tuple[float, str, InhabitantCognitiveState]] = []
    for defn in INHABITANTS:
        agent_id = defn.profile.agent_id
        state = states[agent_id]
        comm = resolve_communication_profile(state)
        mem_bonus = 0.0
        if visibility == "public":
            mems = retrieve_relevant_memories(
                episodic_memories=state.episodic_memories,
                semantic_memories=state.semantic_memories,
                query_text=question,
                topic_key=topic_key,
                top_k=2,
                require_lexical_or_topic_match=True,
            )
            if mems:
                mem_bonus = mems[0].score

        if resolved_intent.is_light_social:
            social_tone = (
                comm.humor_tendency
                if resolved_intent.intent == "humorous_remark"
                else state.personality.agreeableness
            )
            total_score = (
                0.35 * comm.initiative
                + 0.30 * comm.emotional_expressiveness
                + 0.20 * social_tone
                + 0.15 * mem_bonus
            )
        elif resolved_intent.intent == "outside_expertise":
            total_score = (
                0.35 * comm.initiative
                + 0.25 * (1.0 - state.personality.stubbornness)
                + 0.25 * state.personality.openness
                + 0.15 * comm.emotional_expressiveness
            )
        else:
            profile_text = " ".join(
                [
                    state.profile.occupation,
                    *state.profile.expertise,
                    *state.profile.interests,
                    *state.profile.core_values,
                ]
            )
            profile_tokens = set(tokenize_keywords(profile_text))
            overlap = len(query_tokens & profile_tokens) / max(1, len(query_tokens))

            fam_bonus = 0.0
            for fam_key, fam_score in state.knowledge.familiarity.items():
                fam_tokens = set(tokenize_keywords(fam_key.replace("_", " ")))
                if query_tokens & fam_tokens:
                    fam_bonus = max(fam_bonus, fam_score)

            total_score = (
                0.45 * overlap + 0.30 * fam_bonus + 0.15 * mem_bonus + 0.10 * comm.initiative
            )

        tie_key = hashlib.sha256(f"{question}:{state.profile.handle}".encode()).hexdigest()
        scored.append((round(total_score, 6), tie_key, state))

    ranked = sorted(scored, key=lambda item: (-item[0], item[1]))
    selected_states: list[InhabitantCognitiveState] = []
    selected_handles: set[str] = set()

    primary_slots = target_count if resolved_intent.is_light_social else max(1, target_count - 1)
    for _, _, state in ranked:
        if len(selected_states) >= primary_slots:
            break
        selected_states.append(state)
        selected_handles.add(state.profile.handle)

    # Reserve at least one slot for an unexpected/contrasting perspective on substantive topics.
    used_styles = {st.personality.epistemic_style for st in selected_states}
    selected_stances = [
        st.beliefs[topic_key].stance for st in selected_states if topic_key in st.beliefs
    ]
    mean_stance = sum(selected_stances) / len(selected_stances) if selected_stances else 0.0

    unexpected_candidates: list[tuple[float, str, InhabitantCognitiveState]] = []
    for base_score, tie_key, state in ranked:
        if state.profile.handle in selected_handles:
            continue
        comm = resolve_communication_profile(state)
        style_novelty = 1.0 if state.personality.epistemic_style not in used_styles else 0.0
        stance_val = state.beliefs[topic_key].stance if topic_key in state.beliefs else 0.0
        stance_contrast = min(1.0, abs(stance_val - mean_stance))
        openness_bonus = (
            0.25 * state.personality.openness
            + 0.20 * state.personality.reactance
            + 0.15 * comm.disagreement_comfort
        )
        diversity_score = (
            0.40 * style_novelty + 0.35 * stance_contrast + 0.10 * base_score + openness_bonus
        )
        unexpected_candidates.append((round(diversity_score, 6), tie_key, state))

    unexpected_candidates.sort(key=lambda item: (-item[0], item[1]))
    for _, _, state in unexpected_candidates:
        if len(selected_states) >= target_count:
            break
        selected_states.append(state)
        selected_handles.add(state.profile.handle)

    return [st.profile.handle for st in selected_states]


def _to_context_messages(messages: Sequence[DiscussionMessageRecord]) -> list[ThreadContextMessage]:
    return [
        ThreadContextMessage(
            author_handle=m.author_handle,
            author_type=m.author_type,
            content=m.content,
            message_id=m.id,
            thread_id=m.thread_id,
            reply_to_message_id=m.reply_to_message_id,
            conversation_scope=m.conversation_scope,
            addressed_handles=tuple(
                h for aid in m.addressed_agent_ids if (h := handle_for_author_id(aid)) is not None
            ),
            visibility=m.visibility,
        )
        for m in messages
    ]


def _select_followup_peers(
    *,
    question: str,
    participants: Sequence[str],
    states: dict[UUID, InhabitantCognitiveState],
    exclude: AbstractSet[str] = frozenset(),
    limit: int = _MAX_MENTION_WAVE_FOLLOWUPS,
) -> list[str]:
    if limit <= 0:
        return []
    query_tokens = set(tokenize_keywords(question))
    peer_scores: list[tuple[float, str]] = []
    for handle in participants:
        if handle in exclude or handle not in INHABITANTS_BY_HANDLE:
            continue
        defn = INHABITANTS_BY_HANDLE[handle]
        state = states[defn.profile.agent_id]
        comm = resolve_communication_profile(state)
        overlap_tokens = set(
            tokenize_keywords(" ".join([*state.profile.expertise, *state.profile.interests]))
        )
        overlap = len(query_tokens & overlap_tokens) / max(1, len(query_tokens))
        score = overlap + 0.2 * comm.initiative
        peer_scores.append((score, handle))
    peer_scores.sort(key=lambda item: (-item[0], item[1]))
    return [peer_handle for _, peer_handle in peer_scores[:limit]]


def _message_to_sse_payload(message: DiscussionMessageRecord) -> dict[str, Any]:
    return {
        "id": message.id,
        "discussion_id": message.discussion_id,
        "sequence_number": message.sequence_number,
        "author_handle": message.author_handle,
        "author_type": message.author_type,
        "content": message.content,
        "phase": message.phase,
        "created_at": message.created_at.isoformat(),
        "author_id": message.author_id,
        "visibility": message.visibility,
        "event_type": message.event_type,
        "reply_to_message_id": message.reply_to_message_id,
        "thread_id": message.thread_id,
        "addressed_agent_ids": list(message.addressed_agent_ids),
        "recipient_agent_ids": list(message.recipient_agent_ids),
        "conversation_scope": message.conversation_scope,
    }


class DiscussionService:
    """Coordinates discussion persistence, cognitive state, LLM routing, and live SSE streams."""

    def __init__(
        self,
        *,
        repository: SocietyRepository | None = None,
        model_router: TextModelGateway | None = None,
        research_enabled: bool = True,
    ) -> None:
        self._repo: SocietyRepository = repository or SQLiteSocietyRepository()
        self._router: TextModelGateway = model_router or ModelRouter()
        self._research_enabled = research_enabled
        self._subscribers: dict[str, set[asyncio.Queue[StreamEnvelope]]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_events: dict[str, asyncio.Event] = {}
        self._active_typing: dict[str, set[str]] = {}
        self._discussion_locks: dict[str, asyncio.Lock] = {}
        self._deleted_discussions: set[str] = set()
        self._state_lock = asyncio.Lock()
        self.recover_interrupted_discussions()

    def _is_deleted(self, discussion_id: str) -> bool:
        return discussion_id in self._deleted_discussions

    def _lock_for(self, discussion_id: str) -> asyncio.Lock:
        return self._discussion_locks.setdefault(discussion_id, asyncio.Lock())

    def recover_interrupted_discussions(self) -> list[str]:
        """Reconcile any persisted ``running`` rows lacking a live worker idempotently."""
        active_ids = [
            discussion_id for discussion_id, task in self._tasks.items() if not task.done()
        ]
        return self._repo.recover_interrupted_discussions(
            active_discussion_ids=active_ids,
            recovery_reason=RESTART_RECOVERY_REASON,
            now=datetime.now(UTC),
        )

    @property
    def repository(self) -> SocietyRepository:
        return self._repo

    @property
    def model_router(self) -> TextModelGateway:
        return self._router

    async def shutdown(self) -> None:
        """Cancel all running background discussion tasks cleanly during app shutdown."""
        for stop_ev in self._stop_events.values():
            stop_ev.set()
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._stop_events.clear()
        self._active_typing.clear()

    async def get_provider_status(self) -> ProviderStatusSnapshot:
        """Return safe zero-cost provider availability metadata."""
        return await self._router.get_status()

    def list_discussions(self, *, viewer_id: str) -> list[DiscussionSummary]:
        """Return discussions created by ``viewer_id`` only."""
        return self._repo.list_discussions(viewer_id=viewer_id)

    def list_recent_public_discussions(
        self, *, viewer_id: str, limit: int = 5
    ) -> list[DiscussionSummary]:
        """Return up to five recent public discussions for ``viewer_id`` sorted by activity."""
        return self._repo.list_recent_public_discussions(
            viewer_id=viewer_id,
            limit=max(1, min(int(limit), 5)),
        )

    def get_discussion(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord:
        """Return a discussion enforcing strict private-discussion isolation."""
        return self._repo.get_discussion(discussion_id, viewer_id=viewer_id)

    def get_public_inhabitant_state(self, handle: str) -> Any:
        """Return strictly public-derived beliefs, memories, and relationships for an inhabitant."""
        return self._repo.get_public_inhabitant_state(handle)

    def check_database_health(self) -> DatabaseHealthStatus:
        """Probe repository database readiness without exposing local paths."""
        return self._repo.check_database_health()

    def get_usage_diagnostics_summary(
        self,
        *,
        recent_limit: int = 100,
    ) -> UsageDiagnosticsSummary:
        """Return aggregate recent model usage telemetry."""
        return self._repo.get_usage_diagnostics_summary(recent_limit=recent_limit)

    def get_last_event_seq(self, discussion_id: str) -> int:
        """Return the highest persisted SSE event sequence number for a discussion."""
        events = self._repo.list_sse_events(discussion_id, after_seq=0)
        return events[-1].seq if events else 0

    async def create_discussion(
        self,
        *,
        creator_id: str,
        question: str,
        visibility: Visibility,
    ) -> DiscussionRecord:
        """Create a new discussion and launch Phase 1 + Phase 2 orchestration asynchronously."""
        cleaned_question = question.strip()
        discussion_id = str(uuid4())
        topic_key = derive_topic_key(cleaned_question)
        now = datetime.now(UTC)
        states = self._repo.load_cognitive_states()
        routing = parse_mention_routing(cleaned_question)
        direct_handles = list(routing.direct_handles)
        if direct_handles:
            participants = direct_handles
            addressed_ids = [
                author_id_for_handle(handle, author_type="inhabitant") for handle in direct_handles
            ]
            opening_scope: ConversationScope = "direct_mention"
            opening_event = "direct_mention"
        else:
            participants = select_participants(
                cleaned_question,
                states,
                topic_key=topic_key,
                visibility=visibility,
            )
            addressed_ids = []
            opening_scope = "general_discussion"
            opening_event = "question"

        opening_message = DiscussionMessageRecord(
            id=str(uuid4()),
            discussion_id=discussion_id,
            sequence_number=1,
            author_handle="you",
            author_type="human",
            content=cleaned_question,
            phase="question",
            created_at=now,
            author_id=author_id_for_handle("you", author_type="human"),
            visibility=visibility,
            event_type=opening_event,
            reply_to_message_id=None,
            thread_id=discussion_id,
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=[
                author_id_for_handle(handle, author_type="inhabitant") for handle in participants
            ],
            conversation_scope=opening_scope,
        )
        initial_checkpoint = DiscussionExecutionState(mode="full", phase="initial")
        record = self._repo.create_discussion(
            discussion_id=discussion_id,
            creator_id=creator_id,
            question=cleaned_question,
            topic_key=topic_key,
            visibility=visibility,
            participants=participants,
            created_at=now,
            opening_message=opening_message,
            execution_state=initial_checkpoint,
        )
        self._emit_persisted_event(
            discussion_id,
            "routing",
            {
                "message_id": opening_message.id,
                "thread_id": opening_message.thread_id,
                "reply_to_message_id": opening_message.reply_to_message_id,
                "conversation_scope": opening_message.conversation_scope,
                "addressed_agent_ids": list(opening_message.addressed_agent_ids),
                "recipient_agent_ids": list(opening_message.recipient_agent_ids),
                "direct_handles": direct_handles,
                "incidental_handles": list(routing.incidental_handles),
            },
            created_at=now,
        )
        self._emit_persisted_event(
            discussion_id,
            "status",
            {"status": "running"},
            created_at=now,
        )
        self._launch_background_run(discussion_id, mode="full")
        return record

    async def add_human_comment(
        self,
        discussion_id: str,
        *,
        viewer_id: str,
        content: str,
        reply_to_message_id: str | None = None,
    ) -> DiscussionMessageRecord:
        """Persist a creator's follow-up comment and wake targeted or relevant inhabitants."""
        async with self._lock_for(discussion_id):
            record = self._repo.authorize_write(discussion_id, viewer_id=viewer_id)
            cleaned = content.strip()
            routing = parse_mention_routing(cleaned)
            direct_handles = list(routing.direct_handles)
            now = datetime.now(UTC)

            await self._cancel_active_task(discussion_id)
            record = self._repo.get_discussion_internal(discussion_id)

            human_msg_id = str(uuid4())
            force_new = False
            if direct_handles and reply_to_message_id is None:
                addressed_set = {
                    author_id_for_handle(handle, author_type="inhabitant")
                    for handle in direct_handles
                }
                sub_branch_msgs: dict[str, list[DiscussionMessageRecord]] = {}
                for msg in record.messages:
                    tid = msg.thread_id or discussion_id
                    if tid != discussion_id:
                        sub_branch_msgs.setdefault(tid, []).append(msg)

                has_matching_direct_branch = any(
                    any(
                        msg.conversation_scope == "direct_mention"
                        and bool(msg.addressed_agent_ids)
                        and set(msg.addressed_agent_ids) == addressed_set
                        for msg in branch_msgs
                    )
                    and is_branch_topic_continuation(cleaned, branch_msgs)
                    for branch_msgs in sub_branch_msgs.values()
                )
                if not has_matching_direct_branch and record.messages:
                    latest_tid = record.messages[-1].thread_id or discussion_id
                    if latest_tid != discussion_id:
                        latest_branch_msgs = sub_branch_msgs.get(latest_tid, [])
                        latest_branch_inhabitants = {
                            msg.author_id
                            or author_id_for_handle(msg.author_handle, author_type=msg.author_type)
                            for msg in latest_branch_msgs
                            if msg.author_type == "inhabitant"
                        }
                        if not (
                            latest_branch_inhabitants <= addressed_set
                        ) or not is_branch_topic_continuation(cleaned, latest_branch_msgs):
                            force_new = True

            route = resolve_human_comment_route(
                discussion_id=discussion_id,
                new_message_id=human_msg_id,
                existing_messages=record.messages,
                direct_handles=direct_handles,
                reply_to_message_id=reply_to_message_id,
                content=cleaned,
                force_new_branch=force_new,
            )

            responders: list[tuple[str, bool]]
            if direct_handles:
                responders = [(handle, True) for handle in direct_handles]
                recipient_ids = list(route.recipient_agent_ids)
            elif route.conversation_scope == "branch_reply":
                msg_by_id = {msg.id: msg for msg in record.messages}
                prioritized_handles: list[str] = []
                if route.reply_to_message_id and route.reply_to_message_id in msg_by_id:
                    parent_msg = msg_by_id[route.reply_to_message_id]
                    if (
                        parent_msg.author_type == "inhabitant"
                        and parent_msg.author_handle in INHABITANTS_BY_HANDLE
                    ):
                        prioritized_handles.append(parent_msg.author_handle)
                for msg in reversed(record.messages):
                    if (msg.thread_id or discussion_id) != route.thread_id:
                        continue
                    if (
                        msg.author_type == "inhabitant"
                        and msg.author_handle in INHABITANTS_BY_HANDLE
                    ):
                        if msg.author_handle not in prioritized_handles:
                            prioritized_handles.append(msg.author_handle)
                    for aid in msg.addressed_agent_ids:
                        if (
                            (h := handle_for_author_id(aid)) is not None
                            and h in INHABITANTS_BY_HANDLE
                            and h not in prioritized_handles
                        ):
                            prioritized_handles.append(h)
                for agent_id in route.recipient_agent_ids:
                    if (
                        (h := handle_for_author_id(agent_id)) is not None
                        and h in INHABITANTS_BY_HANDLE
                        and h not in prioritized_handles
                    ):
                        prioritized_handles.append(h)

                if prioritized_handles:
                    chosen_branch = prioritized_handles[:_MAX_MENTION_WAVE_FOLLOWUPS]
                else:
                    states = self._repo.load_cognitive_states()
                    chosen_branch = _select_followup_peers(
                        question=cleaned or record.question,
                        participants=record.participants,
                        states=states,
                        limit=_MAX_MENTION_WAVE_FOLLOWUPS,
                    )
                explicit_reply_parent_handle = (
                    msg_by_id[reply_to_message_id].author_handle
                    if reply_to_message_id is not None
                    and reply_to_message_id in msg_by_id
                    and msg_by_id[reply_to_message_id].author_type == "inhabitant"
                    and msg_by_id[reply_to_message_id].author_handle in INHABITANTS_BY_HANDLE
                    else None
                )
                if explicit_reply_parent_handle is not None:
                    responders = [(explicit_reply_parent_handle, True)]
                    recipient_ids = [
                        author_id_for_handle(explicit_reply_parent_handle, author_type="inhabitant")
                    ]
                else:
                    responders = [(handle, False) for handle in chosen_branch]
                    recipient_ids = [
                        author_id_for_handle(handle, author_type="inhabitant")
                        for handle in chosen_branch
                    ]
            else:
                states = self._repo.load_cognitive_states()
                chosen_peers = _select_followup_peers(
                    question=cleaned or record.question,
                    participants=record.participants,
                    states=states,
                    limit=_MAX_MENTION_WAVE_FOLLOWUPS,
                )
                responders = [(handle, False) for handle in chosen_peers]
                recipient_ids = [
                    author_id_for_handle(handle, author_type="inhabitant")
                    for handle in chosen_peers
                ]

            updated_participants = list(record.participants)
            for mentioned in direct_handles:
                if mentioned not in updated_participants:
                    updated_participants.append(mentioned)

            followup_checkpoint = DiscussionExecutionState(
                mode="human_followup",
                phase="followup",
                human_message_id=human_msg_id,
                target_thread_id=route.thread_id,
                reply_to_message_id=route.reply_to_message_id,
                conversation_scope=route.conversation_scope,
                mentioned_handles=list(direct_handles),
                responders=[
                    CheckpointResponder(handle=handle, is_mentioned=is_mentioned)
                    for handle, is_mentioned in responders
                ],
                completed_followup_handles=[],
            )
            msg = self._repo.record_human_comment(
                discussion_id=discussion_id,
                message_id=human_msg_id,
                content=cleaned,
                created_at=now,
                author_id=author_id_for_handle("you", author_type="human"),
                visibility=record.visibility,
                event_type=route.event_type,
                reply_to_message_id=route.reply_to_message_id,
                thread_id=route.thread_id,
                addressed_agent_ids=list(route.addressed_agent_ids),
                recipient_agent_ids=recipient_ids,
                conversation_scope=route.conversation_scope,
                participants=updated_participants,
                execution_state=followup_checkpoint,
            )
            self._emit_persisted_event(
                discussion_id,
                "message",
                _message_to_sse_payload(msg),
                created_at=now,
            )
            self._emit_persisted_event(
                discussion_id,
                "routing",
                {
                    "message_id": msg.id,
                    "thread_id": msg.thread_id,
                    "reply_to_message_id": msg.reply_to_message_id,
                    "conversation_scope": msg.conversation_scope,
                    "addressed_agent_ids": list(msg.addressed_agent_ids),
                    "recipient_agent_ids": list(msg.recipient_agent_ids),
                    "direct_handles": direct_handles,
                    "incidental_handles": list(routing.incidental_handles),
                },
                created_at=now,
            )
            self._emit_persisted_event(
                discussion_id,
                "status",
                {"status": "running"},
                created_at=now,
            )
            self._launch_background_run(
                discussion_id,
                mode="human_followup",
                mentioned_handles=direct_handles,
                trigger_text=cleaned,
                responders=responders,
                human_message_id=msg.id,
                target_thread_id=route.thread_id,
                conversation_scope=route.conversation_scope,
            )
            return msg

    async def stop_discussion(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord:
        """Cancel any active generation task cleanly and mark the discussion stopped."""
        async with self._lock_for(discussion_id):
            self._repo.authorize_write(discussion_id, viewer_id=viewer_id)
            await self._cancel_active_task(discussion_id)
            await self._clear_typing_indicators(discussion_id)
            now = datetime.now(UTC)
            self._repo.update_discussion_state(
                discussion_id,
                status="stopped",
                error=None,
                update_error=True,
                updated_at=now,
            )
            self._emit_persisted_event(
                discussion_id,
                "status",
                {"status": "stopped"},
                created_at=now,
            )
            self._emit_persisted_event(
                discussion_id,
                "completed",
                {"status": "stopped"},
                created_at=now,
            )
            return self._repo.get_discussion_internal(discussion_id)

    async def delete_discussion(self, discussion_id: str, *, viewer_id: str) -> None:
        """Authorize owner, cancel any running task, close live streams, and delete data."""
        async with self._lock_for(discussion_id):
            self._repo.authorize_write(discussion_id, viewer_id=viewer_id)
            self._deleted_discussions.add(discussion_id)
            await self._cancel_active_task(discussion_id)
            await self._clear_typing_indicators(discussion_id)
            subs = self._subscribers.pop(discussion_id, None)
            if subs:
                close_envelope = StreamEnvelope(event="__close__", data={})
                for queue in list(subs):
                    queue.put_nowait(close_envelope)
            self._active_typing.pop(discussion_id, None)
            self._repo.delete_discussion(discussion_id, viewer_id=viewer_id)

    def _resolve_resume_plan(self, record: DiscussionRecord) -> _ResumePlan:
        """Determine the exact interrupted operation from checkpoint or unambiguous legacy rows."""
        if record.execution_state is not None:
            exec_state = record.execution_state
            if exec_state.mode == "full":
                return _ResumePlan(mode="full", execution_state=exec_state)

            human_msg = next(
                (m for m in record.messages if m.id == exec_state.human_message_id),
                None,
            )
            if human_msg is None:
                return _ResumePlan(
                    mode=None,
                    error_message=(
                        "Cannot resume interrupted follow-up because the pending human "
                        "comment is missing."
                    ),
                )
            responders = tuple(
                (item.handle, item.is_mentioned)
                for item in exec_state.responders
                if item.handle in INHABITANTS_BY_HANDLE
            )
            return _ResumePlan(
                mode="human_followup",
                execution_state=exec_state,
                mentioned_handles=tuple(exec_state.mentioned_handles),
                trigger_text=human_msg.content,
                responders=responders,
                human_message_id=human_msg.id,
                target_thread_id=exec_state.target_thread_id or human_msg.thread_id or record.id,
                conversation_scope=exec_state.conversation_scope,
            )

        # Case E: Legacy records without persisted execution_state_json.
        if not record.messages:
            return _ResumePlan(
                mode=None,
                error_message="Cannot safely resume legacy discussion without persisted messages.",
            )

        last_human = next(
            (
                m
                for m in reversed(record.messages)
                if m.author_type == "human" and m.phase == "human"
            ),
            None,
        )
        if last_human is not None:
            msgs_after = [
                m
                for m in record.messages
                if m.sequence_number > last_human.sequence_number and m.author_type == "inhabitant"
            ]
            addressed = [
                h
                for aid in last_human.addressed_agent_ids
                if (h := handle_for_author_id(aid)) is not None and h in INHABITANTS_BY_HANDLE
            ]
            recipients = [
                h
                for aid in last_human.recipient_agent_ids
                if (h := handle_for_author_id(aid)) is not None and h in INHABITANTS_BY_HANDLE
            ]
            direct_handles = list(parse_mention_routing(last_human.content).direct_handles)

            if addressed:
                responders_list = [(h, True) for h in addressed]
            elif direct_handles:
                responders_list = [(h, True) for h in direct_handles]
            elif recipients:
                msg_by_id = {m.id: m for m in record.messages}
                parent_msg = (
                    msg_by_id.get(last_human.reply_to_message_id)
                    if last_human.reply_to_message_id
                    else None
                )
                explicit_parent_is_mention = bool(
                    parent_msg is not None
                    and parent_msg.author_type == "inhabitant"
                    and len(recipients) == 1
                    and recipients[0] == parent_msg.author_handle
                )
                responders_list = [(h, explicit_parent_is_mention) for h in recipients]
            else:
                return _ResumePlan(
                    mode=None,
                    error_message=(
                        "Cannot safely determine the remaining follow-up recipients for this "
                        "legacy discussion. Post a new comment or @mention to continue."
                    ),
                )

            target_handles = {h for h, _ in responders_list}
            completed_handles: list[str] = []
            for msg in msgs_after:
                if (
                    msg.author_handle in target_handles
                    and msg.author_handle not in completed_handles
                ):
                    completed_handles.append(msg.author_handle)

            synthesized = DiscussionExecutionState(
                mode="human_followup",
                phase="followup",
                human_message_id=last_human.id,
                target_thread_id=last_human.thread_id or record.id,
                reply_to_message_id=last_human.reply_to_message_id,
                conversation_scope=last_human.conversation_scope,
                mentioned_handles=list(addressed or direct_handles),
                responders=[
                    CheckpointResponder(handle=h, is_mentioned=m) for h, m in responders_list
                ],
                completed_followup_handles=completed_handles,
            )
            return _ResumePlan(
                mode="human_followup",
                execution_state=synthesized,
                mentioned_handles=tuple(addressed or direct_handles),
                trigger_text=last_human.content,
                responders=tuple(responders_list),
                human_message_id=last_human.id,
                target_thread_id=last_human.thread_id or record.id,
                conversation_scope=last_human.conversation_scope,
            )

        if not record.participants:
            return _ResumePlan(
                mode=None,
                error_message="Cannot safely resume legacy discussion without participants.",
            )

        already_initial = {m.author_handle for m in record.messages if m.phase == "initial"}
        pending_initial = [h for h in record.participants if h not in already_initial]
        synthesized_full = DiscussionExecutionState(
            mode="full",
            phase="initial" if pending_initial else "social",
            completed_initial_handles=[h for h in record.participants if h in already_initial],
        )
        return _ResumePlan(mode="full", execution_state=synthesized_full)

    async def resume_discussion(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord:
        """Reset transient pause errors and resume the exact interrupted operation cleanly."""
        async with self._lock_for(discussion_id):
            record = self._repo.authorize_write(discussion_id, viewer_id=viewer_id)
            active_task = self._tasks.get(discussion_id)
            if active_task is not None and not active_task.done():
                return self._repo.get_discussion_internal(discussion_id)

            if record.status == "completed" and record.execution_state is None:
                return record

            plan = self._resolve_resume_plan(record)
            if plan.mode is None:
                now = datetime.now(UTC)
                err = plan.error_message or "Cannot safely determine how to resume this discussion."
                self._repo.update_discussion_state(
                    discussion_id,
                    status="failed",
                    error=err,
                    update_error=True,
                    updated_at=now,
                )
                self._emit_persisted_event(
                    discussion_id,
                    "status",
                    {"status": "failed"},
                    created_at=now,
                )
                return self._repo.get_discussion_internal(discussion_id)

            now = datetime.now(UTC)
            self._repo.update_discussion_state(
                discussion_id,
                status="running",
                error=None,
                update_error=True,
                execution_state=plan.execution_state,
                update_execution_state=True,
                updated_at=now,
            )
            self._emit_persisted_event(
                discussion_id,
                "status",
                {"status": "running"},
                created_at=now,
            )
            self._launch_background_run(
                discussion_id,
                mode=plan.mode,
                mentioned_handles=plan.mentioned_handles,
                trigger_text=plan.trigger_text,
                responders=plan.responders,
                human_message_id=plan.human_message_id,
                target_thread_id=plan.target_thread_id,
                conversation_scope=plan.conversation_scope,
            )
            return self._repo.get_discussion_internal(discussion_id)

    async def subscribe_events(
        self,
        discussion_id: str,
        *,
        viewer_id: str,
        last_event_id: int = 0,
        keepalive_seconds: float = 15.0,
    ) -> AsyncGenerator[StreamEnvelope, None]:
        """Replay persisted events after ``last_event_id`` and stream live SSE frames."""
        self._repo.get_discussion(discussion_id, viewer_id=viewer_id)
        queue: asyncio.Queue[StreamEnvelope] = asyncio.Queue()
        self._subscribers.setdefault(discussion_id, set()).add(queue)
        highest_seq = max(0, last_event_id)

        try:
            persisted = self._repo.list_sse_events(discussion_id, after_seq=highest_seq)
            for ev in persisted:
                highest_seq = max(highest_seq, ev.seq)
                yield StreamEnvelope(event=ev.event_type, data=ev.data, seq=ev.seq)

            current = self._repo.get_discussion_internal(discussion_id)
            active_task = self._tasks.get(discussion_id)
            is_running = active_task is not None and not active_task.done()

            if current.status == "running" and not is_running:
                self.recover_interrupted_discussions()
                recovered_events = self._repo.list_sse_events(discussion_id, after_seq=highest_seq)
                for ev in recovered_events:
                    highest_seq = max(highest_seq, ev.seq)
                    yield StreamEnvelope(event=ev.event_type, data=ev.data, seq=ev.seq)
                current = self._repo.get_discussion_internal(discussion_id)

            if current.status in _TERMINAL_STATUSES and not is_running and queue.empty():
                return

            while True:
                try:
                    envelope = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                except TimeoutError:
                    if self._is_deleted(discussion_id):
                        return
                    try:
                        current = self._repo.get_discussion_internal(discussion_id)
                    except DiscussionNotFoundError:
                        return
                    active_task = self._tasks.get(discussion_id)
                    is_running = active_task is not None and not active_task.done()
                    if current.status == "running" and not is_running:
                        self.recover_interrupted_discussions()
                        for ev in self._repo.list_sse_events(discussion_id, after_seq=highest_seq):
                            highest_seq = max(highest_seq, ev.seq)
                            yield StreamEnvelope(event=ev.event_type, data=ev.data, seq=ev.seq)
                        return
                    if current.status in _TERMINAL_STATUSES and not is_running and queue.empty():
                        return
                    yield StreamEnvelope(event="__ping__", data={})
                    continue

                if envelope.event == "__close__":
                    return

                if envelope.seq is not None:
                    if envelope.seq <= highest_seq:
                        continue
                    highest_seq = envelope.seq

                yield envelope

                if envelope.event in {"completed", "paused"}:
                    active_task = self._tasks.get(discussion_id)
                    if active_task is None or active_task.done():
                        return
        finally:
            subs = self._subscribers.get(discussion_id)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(discussion_id, None)

    def _emit_live_event(self, discussion_id: str, envelope: StreamEnvelope) -> None:
        if self._is_deleted(discussion_id):
            return
        for queue in list(self._subscribers.get(discussion_id, ())):
            queue.put_nowait(envelope)

    def _emit_persisted_event(
        self,
        discussion_id: str,
        event_type: str,
        data: dict[str, Any],
        *,
        created_at: datetime,
    ) -> None:
        if self._is_deleted(discussion_id):
            return
        persisted = self._repo.append_sse_event(
            discussion_id=discussion_id,
            event_type=event_type,
            data=data,
            created_at=created_at,
        )
        self._emit_live_event(
            discussion_id,
            StreamEnvelope(event=event_type, data=data, seq=persisted.seq),
        )

    async def _set_typing(self, discussion_id: str, handle: str, is_typing: bool) -> None:
        if self._is_deleted(discussion_id):
            self._active_typing.pop(discussion_id, None)
            return
        active = self._active_typing.setdefault(discussion_id, set())
        if is_typing:
            active.add(handle)
        else:
            active.discard(handle)
        self._emit_live_event(
            discussion_id,
            StreamEnvelope(
                event="typing",
                data={"handle": handle, "is_typing": is_typing},
                seq=None,
            ),
        )

    async def _clear_typing_indicators(self, discussion_id: str) -> None:
        handles = list(self._active_typing.pop(discussion_id, set()))
        for handle in handles:
            self._emit_live_event(
                discussion_id,
                StreamEnvelope(
                    event="typing",
                    data={"handle": handle, "is_typing": False},
                    seq=None,
                ),
            )

    async def _cancel_active_task(self, discussion_id: str) -> None:
        stop_ev = self._stop_events.get(discussion_id)
        if stop_ev is not None:
            stop_ev.set()
        task = self._tasks.get(discussion_id)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._tasks.pop(discussion_id, None)
        self._stop_events.pop(discussion_id, None)

    def _launch_background_run(
        self,
        discussion_id: str,
        *,
        mode: str,
        mentioned_handles: Sequence[str] = (),
        trigger_text: str = "",
        responders: Sequence[tuple[str, bool]] = (),
        human_message_id: str | None = None,
        target_thread_id: str | None = None,
        conversation_scope: ConversationScope = "general_discussion",
    ) -> None:
        stop_event = asyncio.Event()
        self._stop_events[discussion_id] = stop_event

        async def _runner() -> None:
            try:
                if mode == "full":
                    await self._run_full_discussion(discussion_id, stop_event)
                else:
                    await self._run_human_followup_wave(
                        discussion_id,
                        stop_event,
                        mentioned_handles=list(mentioned_handles),
                        trigger_text=trigger_text,
                        responders=list(responders),
                        human_message_id=human_message_id,
                        target_thread_id=target_thread_id,
                        conversation_scope=conversation_scope,
                    )
            except asyncio.CancelledError:
                await self._clear_typing_indicators(discussion_id)
                raise
            except ModelUnavailableError as exc:
                if not self._is_deleted(discussion_id):
                    await self._pause_no_model(discussion_id, str(exc))
            except PaidEndpointForbiddenError as exc:
                if not self._is_deleted(discussion_id):
                    await self._fail_discussion(discussion_id, str(exc))
            except DiscussionNotFoundError:
                if not self._is_deleted(discussion_id):
                    raise
            except Exception as exc:
                if not self._is_deleted(discussion_id):
                    await self._fail_discussion(discussion_id, f"Discussion error: {exc}")
            finally:
                await self._clear_typing_indicators(discussion_id)
                current_task = asyncio.current_task()
                if self._tasks.get(discussion_id) is current_task:
                    self._tasks.pop(discussion_id, None)
                    self._stop_events.pop(discussion_id, None)

        task = asyncio.create_task(_runner(), name=f"discussion-{discussion_id}")
        self._tasks[discussion_id] = task

    async def _pause_no_model(self, discussion_id: str, error_msg: str) -> None:
        if self._is_deleted(discussion_id):
            return
        safe_error = redact_sensitive_text(error_msg)
        await self._clear_typing_indicators(discussion_id)
        now = datetime.now(UTC)
        self._repo.update_discussion_state(
            discussion_id,
            status="paused_no_model",
            error=safe_error,
            update_error=True,
            updated_at=now,
        )
        log_runtime_event(
            "virtual_society.orchestration",
            "discussion_paused_no_model",
            level=logging.WARNING,
            discussion_id=discussion_id,
            status="paused_no_model",
            error_category=classify_error_category(safe_error),
            message=safe_error,
        )
        self._emit_persisted_event(
            discussion_id,
            "status",
            {"status": "paused_no_model"},
            created_at=now,
        )
        self._emit_persisted_event(
            discussion_id,
            "paused",
            {"error": safe_error},
            created_at=now,
        )

    async def _fail_discussion(self, discussion_id: str, error_msg: str) -> None:
        if self._is_deleted(discussion_id):
            return
        safe_error = redact_sensitive_text(error_msg)
        await self._clear_typing_indicators(discussion_id)
        now = datetime.now(UTC)
        self._repo.update_discussion_state(
            discussion_id,
            status="failed",
            error=safe_error,
            update_error=True,
            updated_at=now,
        )
        log_runtime_event(
            "virtual_society.orchestration",
            "discussion_failed",
            level=logging.ERROR,
            discussion_id=discussion_id,
            status="failed",
            error_category=classify_error_category(safe_error),
            message=safe_error,
        )
        self._emit_persisted_event(
            discussion_id,
            "status",
            {"status": "failed"},
            created_at=now,
        )
        self._emit_persisted_event(
            discussion_id,
            "paused",
            {"error": safe_error},
            created_at=now,
        )

    def _retrieve_public_memories_for_agent(
        self,
        state: InhabitantCognitiveState,
        *,
        query_text: str,
        topic_key: str,
        intent: SocialIntentProfile | None = None,
        is_topic_switched: bool = False,
        exclude_discussion_id: str | None = None,
    ) -> tuple[RetrievedMemory, ...]:
        if intent and intent.intent == "casual_preference":
            return ()
        gate_casual = bool(intent and intent.gate_professional_expertise)
        episodic = (
            [ep for ep in state.episodic_memories if ep.discussion_id != exclude_discussion_id]
            if exclude_discussion_id
            else state.episodic_memories
        )
        retrieved = retrieve_relevant_memories(
            episodic_memories=episodic,
            semantic_memories=state.semantic_memories,
            query_text=query_text,
            topic_key=topic_key,
            top_k=4,
            min_relevance=0.20 if (gate_casual or is_topic_switched) else 0.0,
            require_lexical_or_topic_match=True,
        )
        if gate_casual:
            return tuple(
                mem
                for mem in retrieved
                if not has_technical_or_outside_markers(
                    f"{mem.topic_key.replace('-', ' ')} {mem.text}"
                )
            )
        return retrieved

    async def _invoke_and_record(
        self,
        *,
        discussion_id: str,
        agent_handle: str,
        task_type: str,
        request: ModelCallRequest,
    ) -> str:
        if self._is_deleted(discussion_id) or not self._repo.discussion_exists(discussion_id):
            raise asyncio.CancelledError
        started = time.perf_counter()
        try:
            result = await self._router.generate(request)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            err_status = "unavailable" if isinstance(exc, ModelUnavailableError) else "error"
            if not self._is_deleted(discussion_id) and self._repo.discussion_exists(discussion_id):
                try:
                    self._repo.record_model_usage(
                        ModelUsageRecord(
                            id=str(uuid4()),
                            discussion_id=discussion_id,
                            agent_handle=agent_handle,
                            task_type=task_type,
                            provider=request.preferred_provider or "router",
                            model=request.preferred_model or "auto",
                            input_tokens=0,
                            output_tokens=0,
                            latency_ms=elapsed_ms,
                            cost_usd=0.0,
                            fallback_used=False,
                            status=err_status,
                            created_at=datetime.now(UTC),
                        )
                    )
                except Exception:
                    pass
            log_runtime_event(
                "virtual_society.orchestration",
                "discussion_model_call",
                level=logging.WARNING,
                provider=request.preferred_provider or "router",
                model=request.preferred_model or "auto",
                discussion_id=discussion_id,
                task_type=task_type,
                duration_ms=elapsed_ms,
                status=err_status,
                error_category=classify_error_category(exc),
                visibility=request.visibility,
            )
            raise
        if self._is_deleted(discussion_id) or not self._repo.discussion_exists(discussion_id):
            raise asyncio.CancelledError
        now = datetime.now(UTC)
        self._repo.record_model_usage(
            ModelUsageRecord(
                id=str(uuid4()),
                discussion_id=discussion_id,
                agent_handle=agent_handle,
                task_type=task_type,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                latency_ms=result.latency_ms,
                cost_usd=0.0,
                fallback_used=result.fallback_used,
                status="ok",
                created_at=now,
            )
        )
        log_runtime_event(
            "virtual_society.orchestration",
            "discussion_model_call",
            provider=result.provider,
            model=result.model,
            discussion_id=discussion_id,
            task_type=task_type,
            duration_ms=result.latency_ms,
            status="ok",
            fallback_used=result.fallback_used,
            visibility=request.visibility,
        )
        if result.fallback_used and result.fallback_notice:
            record = self._repo.get_discussion_internal(discussion_id)
            if record.notice != result.fallback_notice:
                self._repo.update_discussion_state(
                    discussion_id,
                    notice=result.fallback_notice,
                    update_notice=True,
                    updated_at=now,
                )
                self._emit_persisted_event(
                    discussion_id,
                    "notice",
                    {"notice": result.fallback_notice},
                    created_at=now,
                )
        return result.text

    def _update_execution_checkpoint(
        self,
        discussion_id: str,
        exec_state: DiscussionExecutionState | None,
    ) -> None:
        if self._is_deleted(discussion_id):
            return
        self._repo.update_discussion_state(
            discussion_id,
            execution_state=exec_state,
            update_execution_state=True,
            updated_at=datetime.now(UTC),
        )

    def _append_and_broadcast_message(
        self,
        *,
        discussion_id: str,
        author_handle: str,
        content: str,
        phase: str,
        message_id: str | None = None,
        route: BranchRouteDecision | None = None,
        visibility: Visibility | None = None,
        execution_state: DiscussionExecutionState | None = None,
        update_execution_state: bool = False,
    ) -> DiscussionMessageRecord:
        if self._is_deleted(discussion_id) or not self._repo.discussion_exists(discussion_id):
            raise asyncio.CancelledError
        now = datetime.now(UTC)
        resolved_msg_id = message_id or str(uuid4())
        msg = self._repo.append_message(
            discussion_id=discussion_id,
            message_id=resolved_msg_id,
            author_handle=author_handle,
            author_type="inhabitant",
            content=content,
            phase=phase,
            created_at=now,
            author_id=author_id_for_handle(author_handle, author_type="inhabitant"),
            visibility=visibility,
            event_type=route.event_type if route is not None else None,
            reply_to_message_id=route.reply_to_message_id if route is not None else None,
            thread_id=route.thread_id if route is not None else None,
            addressed_agent_ids=list(route.addressed_agent_ids) if route is not None else (),
            recipient_agent_ids=list(route.recipient_agent_ids) if route is not None else (),
            conversation_scope=(
                route.conversation_scope if route is not None else "general_discussion"
            ),
            execution_state=execution_state,
            update_execution_state=update_execution_state,
        )
        self._emit_persisted_event(
            discussion_id,
            "message",
            _message_to_sse_payload(msg),
            created_at=now,
        )
        return msg

    def _build_social_request(
        self,
        *,
        record: DiscussionRecord,
        handle: str,
        state: InhabitantCognitiveState,
        states: dict[UUID, InhabitantCognitiveState],
        intent: SocialIntentProfile,
        explicitly_mentioned: bool,
        target_thread_id: str,
        reply_to_message_id: str | None,
        conversation_scope: ConversationScope,
        addressed_handles: Sequence[str],
        query_text: str,
        trigger_text: str | None = None,
    ) -> tuple[ModelCallRequest, list[ThreadContextMessage]]:
        partition = partition_conversation_context(
            record.messages,
            thread_id=target_thread_id,
            reply_to_message_id=reply_to_message_id,
            discussion_id=record.id,
            trigger_text=trigger_text,
        )
        scoped_records = list(
            partition.branch_messages if partition.is_sub_branch else partition.main_messages
        )
        if (
            partition.is_sub_branch
            and partition.parent_message is not None
            and partition.parent_message not in scoped_records
        ):
            scoped_records.insert(0, partition.parent_message)

        scoped_msgs = _to_context_messages(scoped_records)  # type: ignore[arg-type]
        effective_question = (
            trigger_text.strip() if trigger_text and trigger_text.strip() else record.question
        )
        has_trigger = bool(
            trigger_text
            and trigger_text.strip()
            and trigger_text.strip() != record.question.strip()
        )
        is_topic_switched = bool(
            has_trigger
            and is_topic_switched_from_op(
                effective_question,
                record.question,
                branch_messages=scoped_records,
            )
        )
        isolate_topic = bool(
            has_trigger and (intent.gate_professional_expertise or is_topic_switched)
        )
        memory_topic_key = (
            derive_topic_key(effective_question) if isolate_topic else record.topic_key
        )
        memory_query = effective_question if isolate_topic else query_text
        memories = self._retrieve_public_memories_for_agent(
            state,
            query_text=memory_query,
            topic_key=memory_topic_key,
            intent=intent,
            is_topic_switched=is_topic_switched,
            exclude_discussion_id=record.id,
        )
        _, is_outside = assess_domain_familiarity(
            state, effective_question, topic_key=memory_topic_key
        )
        is_ack = is_acknowledgment_message(effective_question)
        allow_mention_pass = bool(explicitly_mentioned and (is_outside or is_ack))
        social_context = build_social_context(
            question=effective_question,
            topic_key=record.topic_key,
            state=state,
            states=states,
            thread_messages=scoped_msgs,
            discussion_id=record.id,
            target_thread_id=target_thread_id,
            reply_to_message_id=reply_to_message_id,
            conversation_scope=conversation_scope,
            addressed_handles=addressed_handles,
            visibility=record.visibility,
            intent=intent,
            partition=partition,
        )
        prompt_messages = build_social_turn_prompt(
            question=record.question,
            topic_key=record.topic_key,
            state=state,
            memories=memories,
            thread_messages=scoped_msgs,
            explicitly_mentioned=explicitly_mentioned,
            intent=intent,
            social_context=social_context,
            allow_mention_pass=allow_mention_pass,
            trigger_text=trigger_text,
        )
        budget = compute_generation_budget(
            state,
            intent=intent,
            mode="social",
            explicitly_mentioned=explicitly_mentioned,
        )
        task_type = "mention_reply" if explicitly_mentioned else "social_turn"
        request = ModelCallRequest(
            messages=prompt_messages,
            visibility=record.visibility,
            task_type=task_type,
            agent_handle=handle,
            temperature=budget.temperature,
            max_tokens=budget.max_tokens,
            response_format_json=V2_STRUCTURED_SOCIAL_JSON,
            response_json_schema=(
                social_decision_schema_for(
                    explicitly_mentioned=explicitly_mentioned,
                    allow_mention_pass=allow_mention_pass,
                )
                if V2_STRUCTURED_SOCIAL_JSON
                else None
            ),
        )
        return request, scoped_msgs

    async def _run_full_discussion(
        self,
        discussion_id: str,
        stop_event: asyncio.Event,
    ) -> None:
        record = self._repo.get_discussion_internal(discussion_id)
        states = self._repo.load_cognitive_states()
        intent = classify_social_intent(record.question)

        research: ResearchSnippet | None = None
        if self._research_enabled and record.visibility == "public" and intent.allow_wikipedia:
            research = await fetch_public_wikipedia_context(
                record.question,
                visibility=record.visibility,
            )

        root_msg = record.messages[0] if record.messages else None
        root_is_direct_mention = (
            root_msg is not None and root_msg.conversation_scope == "direct_mention"
        )
        exec_state = record.execution_state or DiscussionExecutionState(
            mode="full", phase="initial"
        )

        if exec_state.phase == "initial":
            # Phase 1: strictly isolated independent initial opinions.
            already_initial = {
                msg.author_handle for msg in record.messages if msg.phase == "initial"
            } | set(exec_state.completed_initial_handles)
            pending_initial = [h for h in record.participants if h not in already_initial]

            # Build ALL Phase 1 prompts BEFORE executing any Phase 1 call (total Phase 1 isolation).
            isolated_prompts: list[tuple[str, ModelCallRequest]] = []
            for handle in pending_initial:
                defn = INHABITANTS_BY_HANDLE[handle]
                state = states[defn.profile.agent_id]
                memories = self._retrieve_public_memories_for_agent(
                    state,
                    query_text=record.question,
                    topic_key=record.topic_key,
                    intent=intent,
                    exclude_discussion_id=record.id,
                )
                prompt_messages = build_initial_opinion_prompt(
                    question=record.question,
                    topic_key=record.topic_key,
                    state=state,
                    memories=memories,
                    research=research,
                    intent=intent,
                )
                budget = compute_generation_budget(state, intent=intent, mode="initial")
                isolated_prompts.append(
                    (
                        handle,
                        ModelCallRequest(
                            messages=prompt_messages,
                            visibility=record.visibility,
                            task_type="initial_opinion",
                            agent_handle=handle,
                            temperature=budget.temperature,
                            max_tokens=budget.max_tokens,
                            response_format_json=False,
                        ),
                    )
                )

            for handle, request in isolated_prompts:
                if stop_event.is_set():
                    return
                await self._set_typing(discussion_id, handle, True)
                try:
                    raw_text = await self._invoke_and_record(
                        discussion_id=discussion_id,
                        agent_handle=handle,
                        task_type="initial_opinion",
                        request=request,
                    )
                finally:
                    await self._set_typing(discussion_id, handle, False)

                if stop_event.is_set():
                    return
                cleaned = clean_comment_text(raw_text, author_handle=handle)
                completed_initial = list(exec_state.completed_initial_handles)
                if handle not in completed_initial:
                    completed_initial.append(handle)
                exec_state = exec_state.model_copy(
                    update={"completed_initial_handles": completed_initial}
                )
                if cleaned:
                    latest_record = self._repo.get_discussion_internal(discussion_id)
                    reply_id = str(uuid4())
                    if root_is_direct_mention and root_msg is not None:
                        route = BranchRouteDecision(
                            thread_id=discussion_id,
                            reply_to_message_id=root_msg.id,
                            conversation_scope="direct_mention",
                            addressed_agent_ids=tuple(
                                author_id_for_handle(h, author_type="inhabitant")
                                for h in parse_mentions(cleaned)
                            ),
                            recipient_agent_ids=(author_id_for_handle("you", author_type="human"),),
                            event_type="direct_reply",
                        )
                    else:
                        route = resolve_inhabitant_reply_route(
                            discussion_id=discussion_id,
                            new_message_id=reply_id,
                            author_handle=handle,
                            phase="initial",
                            existing_messages=latest_record.messages,
                            content=cleaned,
                        )
                    self._append_and_broadcast_message(
                        discussion_id=discussion_id,
                        author_handle=handle,
                        content=cleaned,
                        phase="initial",
                        message_id=reply_id,
                        route=route,
                        visibility=latest_record.visibility,
                        execution_state=exec_state,
                        update_execution_state=True,
                    )
                else:
                    self._update_execution_checkpoint(discussion_id, exec_state)

            should_run_social = (
                not root_is_direct_mention
                and intent.allow_social_phase
                and intent.max_social_turns > 0
            )
            exec_state = exec_state.model_copy(
                update={"phase": "social" if should_run_social else "finalizing"}
            )
            self._update_execution_checkpoint(discussion_id, exec_state)

        # Phase 2: chronological bounded social rounds gated by intent and direct mentions.
        if (
            exec_state.phase == "social"
            and not root_is_direct_mention
            and intent.allow_social_phase
            and intent.max_social_turns > 0
        ):
            exec_state = await self._run_social_rounds(
                discussion_id=discussion_id,
                stop_event=stop_event,
                states=states,
                max_turns=min(_MAX_SOCIAL_TURNS, intent.max_social_turns),
                intent=intent,
                exec_state=exec_state,
            )
            if stop_event.is_set():
                return
            exec_state = exec_state.model_copy(update={"phase": "finalizing"})
            self._update_execution_checkpoint(discussion_id, exec_state)

        if stop_event.is_set() or self._is_deleted(discussion_id):
            return

        await self._finalize_completed(discussion_id, states)

    async def _run_social_rounds(
        self,
        *,
        discussion_id: str,
        stop_event: asyncio.Event,
        states: dict[UUID, InhabitantCognitiveState],
        max_turns: int,
        intent: SocialIntentProfile | None = None,
        exec_state: DiscussionExecutionState | None = None,
    ) -> DiscussionExecutionState:
        resolved_exec = exec_state or DiscussionExecutionState(mode="full", phase="social")
        record = self._repo.get_discussion_internal(discussion_id)
        if len(record.participants) < 2:
            return resolved_exec
        resolved_intent = intent or classify_social_intent(record.question)

        social_counts: dict[str, int] = {h: 0 for h in record.participants}
        for msg in record.messages:
            if msg.phase == "social" and msg.author_handle in social_counts:
                social_counts[msg.author_handle] += 1

        existing_social = sum(social_counts.values())
        turns_remaining = max(0, max_turns - existing_social)
        consecutive_silences = resolved_exec.consecutive_silences
        attempted_since_last_msg: set[str] = set(resolved_exec.attempted_social_handles)

        for _ in range(turns_remaining * 3):
            if stop_event.is_set() or turns_remaining <= 0:
                return resolved_exec

            record = self._repo.get_discussion_internal(discussion_id)
            latest_msg = record.messages[-1] if record.messages else None
            last_speaker = latest_msg.author_handle if latest_msg is not None else ""
            active_branch_recipients = (
                set(latest_msg.recipient_agent_ids)
                if latest_msg is not None
                and (latest_msg.thread_id or record.id) != record.id
                and latest_msg.author_type == "inhabitant"
                else set()
            )

            candidates: list[tuple[float, str]] = []
            for handle in record.participants:
                if handle == last_speaker or handle in attempted_since_last_msg:
                    continue
                if social_counts.get(handle, 0) >= 2:
                    continue
                defn = INHABITANTS_BY_HANDLE[handle]
                state = states[defn.profile.agent_id]
                comm = resolve_communication_profile(state)
                speak_count = social_counts.get(handle, 0)
                branch_bonus = (
                    0.50 if str(defn.profile.agent_id) in active_branch_recipients else 0.0
                )
                score = (
                    (1.0 if speak_count == 0 else 0.15)
                    + branch_bonus
                    + 0.25 * comm.initiative
                    + 0.20 * comm.disagreement_comfort
                    + 0.15 * state.personality.reactance
                    + 0.15 * state.personality.openness
                )
                candidates.append((score, handle))

            if not candidates:
                return resolved_exec

            candidates.sort(key=lambda item: (-item[0], item[1]))
            chosen_handle = candidates[0][1]
            attempted_since_last_msg.add(chosen_handle)

            defn = INHABITANTS_BY_HANDLE[chosen_handle]
            chosen_id_str = str(defn.profile.agent_id)
            state = states[defn.profile.agent_id]

            # Route chosen speaker either to an active sub-branch targeting them or main thread.
            target_branch_msg: DiscussionMessageRecord | None = None
            for msg in reversed(record.messages):
                eff_tid = msg.thread_id or record.id
                if (
                    eff_tid != record.id
                    and msg.author_handle != chosen_handle
                    and (
                        chosen_id_str in msg.recipient_agent_ids
                        or chosen_id_str in msg.addressed_agent_ids
                    )
                ):
                    target_branch_msg = msg
                    break

            if target_branch_msg is not None:
                target_thread_id = target_branch_msg.thread_id or record.id
                reply_to_id: str | None = target_branch_msg.id
                scope: ConversationScope = "branch_reply"
                target_for_route: DiscussionMessageRecord | None = target_branch_msg
            else:
                main_non_q = [
                    m
                    for m in record.messages
                    if (m.thread_id or record.id) == record.id and m.phase != "question"
                ]
                target_thread_id = record.id
                reply_to_id = main_non_q[-1].id if main_non_q else None
                scope = "general_discussion"
                target_for_route = None

            latest_content = (
                target_branch_msg.content
                if target_branch_msg
                else (latest_msg.content if latest_msg is not None else "")
            )
            request, scoped_msgs = self._build_social_request(
                record=record,
                handle=chosen_handle,
                state=state,
                states=states,
                intent=resolved_intent,
                explicitly_mentioned=False,
                target_thread_id=target_thread_id,
                reply_to_message_id=reply_to_id,
                conversation_scope=scope,
                addressed_handles=(),
                query_text=f"{record.question} {latest_content}",
            )
            if should_skip_redundant_turn(
                state=state,
                handle=chosen_handle,
                question=record.question,
                topic_key=record.topic_key,
                thread_messages=scoped_msgs,
                intent=resolved_intent,
                explicitly_mentioned=False,
            ):
                consecutive_silences += 1
                resolved_exec = resolved_exec.model_copy(
                    update={
                        "attempted_social_handles": sorted(attempted_since_last_msg),
                        "consecutive_silences": consecutive_silences,
                    }
                )
                self._update_execution_checkpoint(discussion_id, resolved_exec)
                if consecutive_silences >= 3:
                    return resolved_exec
                continue

            await self._set_typing(discussion_id, chosen_handle, True)
            try:
                raw_text = await self._invoke_and_record(
                    discussion_id=discussion_id,
                    agent_handle=chosen_handle,
                    task_type="social_turn",
                    request=request,
                )
            finally:
                await self._set_typing(discussion_id, chosen_handle, False)

            if stop_event.is_set():
                return resolved_exec

            decision = parse_social_decision(
                raw_text,
                author_handle=chosen_handle,
                force_respond_on_mention=False,
            )
            if (
                not decision.should_respond
                or not decision.reply
                or _is_near_duplicate_reply(decision.reply, record.messages)
            ):
                consecutive_silences += 1
                resolved_exec = resolved_exec.model_copy(
                    update={
                        "attempted_social_handles": sorted(attempted_since_last_msg),
                        "consecutive_silences": consecutive_silences,
                    }
                )
                self._update_execution_checkpoint(discussion_id, resolved_exec)
                if consecutive_silences >= 3:
                    return resolved_exec
                continue

            consecutive_silences = 0
            attempted_since_last_msg.clear()
            social_counts[chosen_handle] = social_counts.get(chosen_handle, 0) + 1
            turns_remaining -= 1
            resolved_exec = resolved_exec.model_copy(
                update={
                    "attempted_social_handles": [],
                    "consecutive_silences": 0,
                }
            )
            latest_record = self._repo.get_discussion_internal(discussion_id)
            reply_id = str(uuid4())
            route_messages = (
                latest_record.messages
                if target_for_route is not None
                else [
                    m
                    for m in latest_record.messages
                    if (m.thread_id or discussion_id) == discussion_id
                ]
            )
            reply_route = resolve_inhabitant_reply_route(
                discussion_id=discussion_id,
                new_message_id=reply_id,
                author_handle=chosen_handle,
                phase="social",
                existing_messages=route_messages,
                target_message=target_for_route,
                explicitly_mentioned=False,
                addressed_handles=parse_mentions(decision.reply),
                content=decision.reply,
            )
            self._append_and_broadcast_message(
                discussion_id=discussion_id,
                author_handle=chosen_handle,
                content=decision.reply,
                phase="social",
                message_id=reply_id,
                route=reply_route,
                visibility=latest_record.visibility,
                execution_state=resolved_exec,
                update_execution_state=True,
            )
        return resolved_exec

    async def _run_human_followup_wave(
        self,
        discussion_id: str,
        stop_event: asyncio.Event,
        *,
        mentioned_handles: list[str],
        trigger_text: str,
        responders: list[tuple[str, bool]] | None = None,
        human_message_id: str | None = None,
        target_thread_id: str | None = None,
        conversation_scope: ConversationScope = "general_discussion",
    ) -> None:
        record = self._repo.get_discussion_internal(discussion_id)
        states = self._repo.load_cognitive_states()

        human_msg = next(
            (m for m in record.messages if human_message_id and m.id == human_message_id),
            None,
        )
        if human_msg is None:
            for m in reversed(record.messages):
                if m.author_type == "human" and m.phase == "human":
                    human_msg = m
                    break

        effective_trigger = trigger_text or (human_msg.content if human_msg else "")
        resolved_thread_id = (
            target_thread_id
            or (human_msg.thread_id if human_msg and human_msg.thread_id else None)
            or discussion_id
        )
        resolved_scope: ConversationScope = (
            human_msg.conversation_scope if human_msg else conversation_scope
        )
        resolved_human_id = human_msg.id if human_msg else None

        if responders:
            scheduled = list(responders)
        elif mentioned_handles:
            # Direct @mentions: strictly exclusive, zero unmentioned peers appended.
            scheduled = [(handle, True) for handle in mentioned_handles]
        elif human_msg is not None and human_msg.addressed_agent_ids:
            recovered = [
                h
                for aid in human_msg.addressed_agent_ids
                if (h := handle_for_author_id(aid)) is not None and h in INHABITANTS_BY_HANDLE
            ]
            scheduled = [(handle, True) for handle in recovered]
        elif human_msg is not None and human_msg.recipient_agent_ids:
            recovered = [
                h
                for aid in human_msg.recipient_agent_ids
                if (h := handle_for_author_id(aid)) is not None and h in INHABITANTS_BY_HANDLE
            ]
            scheduled = [(handle, False) for handle in recovered[:_MAX_MENTION_WAVE_FOLLOWUPS]]
        else:
            peers = _select_followup_peers(
                question=effective_trigger or record.question,
                participants=record.participants,
                states=states,
                limit=_MAX_MENTION_WAVE_FOLLOWUPS,
            )
            scheduled = [(handle, False) for handle in peers]

        context_partition = partition_conversation_context(
            record.messages,
            thread_id=resolved_thread_id,
            reply_to_message_id=resolved_human_id,
            discussion_id=record.id,
            include_root=(resolved_thread_id == record.id),
        )
        branch_context_msgs = (
            *context_partition.ancestor_messages,
            *(
                m
                for m in context_partition.branch_messages
                if m not in context_partition.ancestor_messages
            ),
        )
        intent_context_msgs = (
            branch_context_msgs
            if (context_partition.is_sub_branch or branch_context_msgs)
            else context_partition.main_messages
        )
        intent = classify_social_intent(
            effective_trigger or record.question,
            thread_messages=intent_context_msgs,
        )
        thread_switched = bool(
            effective_trigger
            and is_topic_switched_from_op(
                effective_trigger,
                record.question,
                branch_messages=intent_context_msgs,
            )
        )

        is_ack_turn = is_acknowledgment_message(effective_trigger)

        exec_state = record.execution_state
        if (
            exec_state is None
            or exec_state.mode != "human_followup"
            or (resolved_human_id is not None and exec_state.human_message_id != resolved_human_id)
        ):
            exec_state = DiscussionExecutionState(
                mode="human_followup",
                phase="followup",
                human_message_id=resolved_human_id,
                target_thread_id=resolved_thread_id,
                reply_to_message_id=human_msg.reply_to_message_id if human_msg else None,
                conversation_scope=resolved_scope,
                mentioned_handles=list(mentioned_handles),
                responders=[
                    CheckpointResponder(handle=handle, is_mentioned=is_mentioned)
                    for handle, is_mentioned in scheduled
                ],
                completed_followup_handles=[],
            )

        if exec_state.phase != "finalizing":
            done_handles: set[str] = set(exec_state.completed_followup_handles)
            if human_msg is not None:
                for msg in record.messages:
                    if (
                        msg.sequence_number > human_msg.sequence_number
                        and msg.author_type == "inhabitant"
                        and (
                            msg.reply_to_message_id == human_msg.id
                            or (msg.thread_id or discussion_id) == resolved_thread_id
                        )
                    ):
                        done_handles.add(msg.author_handle)

            # Simultaneous multi-mention isolation: prepare all direct-mention prompts from the
            # exact same pre-reply snapshot before invoking the model for any recipient.
            direct_handles = [handle for handle, is_mentioned in scheduled if is_mentioned]
            if direct_handles:
                pending_direct = [handle for handle in direct_handles if handle not in done_handles]
                snapshot_record = record
                prepared_direct: list[tuple[str, ModelCallRequest, list[ThreadContextMessage]]] = []
                for handle in pending_direct:
                    defn = INHABITANTS_BY_HANDLE[handle]
                    state = states[defn.profile.agent_id]
                    request, scoped_msgs = self._build_social_request(
                        record=snapshot_record,
                        handle=handle,
                        state=state,
                        states=states,
                        intent=intent,
                        explicitly_mentioned=True,
                        target_thread_id=resolved_thread_id,
                        reply_to_message_id=resolved_human_id,
                        conversation_scope=resolved_scope,
                        addressed_handles=direct_handles,
                        query_text=(
                            effective_trigger
                            if (intent.gate_professional_expertise or thread_switched)
                            else f"{effective_trigger} {snapshot_record.question}".strip()
                        ),
                        trigger_text=effective_trigger,
                    )
                    prepared_direct.append((handle, request, scoped_msgs))

                for handle, request, scoped_msgs in prepared_direct:
                    if stop_event.is_set():
                        return
                    await self._set_typing(discussion_id, handle, True)
                    try:
                        raw_text = await self._invoke_and_record(
                            discussion_id=discussion_id,
                            agent_handle=handle,
                            task_type="mention_reply",
                            request=request,
                        )
                        if stop_event.is_set():
                            return
                        decision = parse_social_decision(
                            raw_text,
                            author_handle=handle,
                            force_respond_on_mention=not is_ack_turn,
                        )
                        is_empty = not decision.should_respond or not decision.reply
                        is_self_dup = bool(
                            decision.reply
                            and _is_near_duplicate_reply(
                                decision.reply,
                                scoped_msgs,
                                author_handle=handle,
                                jaccard_threshold=0.72,
                            )
                        )
                        if (is_empty and not is_ack_turn) or is_self_dup:
                            retry_note = (
                                "Your previous draft was empty. Write a brief, natural "
                                "1-2 sentence reply directly addressing u/you."
                                if is_empty
                                else "Your previous draft repeated your earlier comment verbatim. "
                                "Write a fresh, non-repetitive 1-2 sentence reply addressing "
                                "u/you's specific point without repeating earlier wording or "
                                "bouncing the same question back."
                            )
                            retry_messages = tuple(
                                ChatMessage(
                                    role=m.role,
                                    content=f"{m.content}\n\n{retry_note}",
                                )
                                if idx == len(request.messages) - 1
                                else m
                                for idx, m in enumerate(request.messages)
                            )
                            retry_request = ModelCallRequest(
                                messages=retry_messages,
                                visibility=request.visibility,
                                task_type=request.task_type,
                                agent_handle=request.agent_handle,
                                temperature=min(0.9, round(request.temperature + 0.12, 2)),
                                max_tokens=request.max_tokens,
                                response_format_json=request.response_format_json,
                                preferred_model=request.preferred_model,
                                preferred_provider=request.preferred_provider,
                                response_json_schema=request.response_json_schema,
                            )
                            retry_raw = await self._invoke_and_record(
                                discussion_id=discussion_id,
                                agent_handle=handle,
                                task_type="mention_reply",
                                request=retry_request,
                            )
                            if stop_event.is_set():
                                return
                            decision = parse_social_decision(
                                retry_raw,
                                author_handle=handle,
                                force_respond_on_mention=not is_ack_turn,
                            )
                    finally:
                        await self._set_typing(discussion_id, handle, False)

                    completed_followups = list(exec_state.completed_followup_handles)
                    if handle not in completed_followups:
                        completed_followups.append(handle)
                    exec_state = exec_state.model_copy(
                        update={"completed_followup_handles": completed_followups}
                    )
                    if decision.should_respond and decision.reply:
                        latest_record = self._repo.get_discussion_internal(discussion_id)
                        reply_id = str(uuid4())
                        reply_route = resolve_inhabitant_reply_route(
                            discussion_id=discussion_id,
                            new_message_id=reply_id,
                            author_handle=handle,
                            phase="social",
                            existing_messages=latest_record.messages,
                            target_message=human_msg,
                            explicitly_mentioned=True,
                            addressed_handles=parse_mentions(decision.reply),
                            content=decision.reply,
                        )
                        self._append_and_broadcast_message(
                            discussion_id=discussion_id,
                            author_handle=handle,
                            content=decision.reply,
                            phase="social",
                            message_id=reply_id,
                            route=reply_route,
                            visibility=latest_record.visibility,
                            execution_state=exec_state,
                            update_execution_state=True,
                        )
                    else:
                        self._update_execution_checkpoint(discussion_id, exec_state)
            else:
                for handle, _ in scheduled:
                    if handle in done_handles:
                        continue
                    if stop_event.is_set():
                        return
                    latest_record = self._repo.get_discussion_internal(discussion_id)
                    defn = INHABITANTS_BY_HANDLE[handle]
                    state = states[defn.profile.agent_id]
                    request, scoped_msgs = self._build_social_request(
                        record=latest_record,
                        handle=handle,
                        state=state,
                        states=states,
                        intent=intent,
                        explicitly_mentioned=False,
                        target_thread_id=resolved_thread_id,
                        reply_to_message_id=resolved_human_id,
                        conversation_scope=resolved_scope,
                        addressed_handles=(),
                        query_text=(
                            effective_trigger
                            if (intent.gate_professional_expertise or thread_switched)
                            else f"{effective_trigger} {latest_record.question}".strip()
                        ),
                        trigger_text=effective_trigger,
                    )
                    completed_followups = list(exec_state.completed_followup_handles)
                    if handle not in completed_followups:
                        completed_followups.append(handle)
                    if resolved_scope == "general_discussion" and should_skip_redundant_turn(
                        state=state,
                        handle=handle,
                        question=effective_trigger or latest_record.question,
                        topic_key=latest_record.topic_key,
                        thread_messages=scoped_msgs,
                        intent=intent,
                        explicitly_mentioned=False,
                    ):
                        exec_state = exec_state.model_copy(
                            update={"completed_followup_handles": completed_followups}
                        )
                        self._update_execution_checkpoint(discussion_id, exec_state)
                        continue

                    await self._set_typing(discussion_id, handle, True)
                    try:
                        raw_text = await self._invoke_and_record(
                            discussion_id=discussion_id,
                            agent_handle=handle,
                            task_type="social_turn",
                            request=request,
                        )
                    finally:
                        await self._set_typing(discussion_id, handle, False)

                    if stop_event.is_set():
                        return
                    decision = parse_social_decision(
                        raw_text,
                        author_handle=handle,
                        force_respond_on_mention=False,
                    )
                    exec_state = exec_state.model_copy(
                        update={"completed_followup_handles": completed_followups}
                    )
                    if (
                        decision.should_respond
                        and decision.reply
                        and not _is_near_duplicate_reply(decision.reply, latest_record.messages)
                    ):
                        post_record = self._repo.get_discussion_internal(discussion_id)
                        reply_id = str(uuid4())
                        reply_route = resolve_inhabitant_reply_route(
                            discussion_id=discussion_id,
                            new_message_id=reply_id,
                            author_handle=handle,
                            phase="social",
                            existing_messages=post_record.messages,
                            target_message=human_msg,
                            explicitly_mentioned=False,
                            addressed_handles=parse_mentions(decision.reply),
                            content=decision.reply,
                        )
                        self._append_and_broadcast_message(
                            discussion_id=discussion_id,
                            author_handle=handle,
                            content=decision.reply,
                            phase="social",
                            message_id=reply_id,
                            route=reply_route,
                            visibility=post_record.visibility,
                            execution_state=exec_state,
                            update_execution_state=True,
                        )
                    else:
                        self._update_execution_checkpoint(discussion_id, exec_state)

            exec_state = exec_state.model_copy(update={"phase": "finalizing"})
            self._update_execution_checkpoint(discussion_id, exec_state)

        if stop_event.is_set() or self._is_deleted(discussion_id):
            return

        await self._finalize_completed(discussion_id, states)

    async def _finalize_completed(
        self,
        discussion_id: str,
        states: dict[UUID, InhabitantCognitiveState],
    ) -> None:
        if self._is_deleted(discussion_id):
            return
        record = self._repo.get_discussion_internal(discussion_id)
        now = datetime.now(UTC)
        exec_state = record.execution_state

        # STRICT PRIVACY INVARIANT: Consolidate ONLY when visibility == "public".
        if record.visibility == "public" and not (
            exec_state is not None and exec_state.consolidated_for_wave
        ):
            participant_ids = [
                INHABITANTS_BY_HANDLE[h].profile.agent_id
                for h in record.participants
                if h in INHABITANTS_BY_HANDLE
            ]
            sub_states = {aid: states[aid] for aid in participant_ids if aid in states}
            consolidation_msgs = [
                ConsolidationMessage(
                    message_id=m.id,
                    author_handle=m.author_handle,
                    author_agent_id=(
                        INHABITANTS_BY_HANDLE[m.author_handle].profile.agent_id
                        if m.author_handle in INHABITANTS_BY_HANDLE
                        else None
                    ),
                    author_type=m.author_type,
                    content=m.content,
                    created_at=m.created_at,
                )
                for m in record.messages
                if m.phase != "question"
            ]
            if sub_states and consolidation_msgs:
                output = consolidate_public_discussion(
                    discussion_id=record.id,
                    discussion_visibility=record.visibility,
                    question=record.question,
                    topic_key=record.topic_key,
                    messages=consolidation_msgs,
                    participant_states=sub_states,
                    now=now,
                )
                self._repo.apply_public_consolidation(
                    visibility=record.visibility,
                    consolidation=output,
                )
                if exec_state is not None:
                    exec_state = exec_state.model_copy(
                        update={"phase": "finalizing", "consolidated_for_wave": True}
                    )
                    self._update_execution_checkpoint(discussion_id, exec_state)

        self._repo.update_discussion_state(
            discussion_id,
            status="completed",
            error=None,
            update_error=True,
            execution_state=None,
            update_execution_state=True,
            updated_at=now,
        )
        self._emit_persisted_event(
            discussion_id,
            "status",
            {"status": "completed"},
            created_at=now,
        )
        self._emit_persisted_event(
            discussion_id,
            "completed",
            {"status": "completed"},
            created_at=now,
        )
        log_runtime_event(
            "virtual_society.orchestration",
            "discussion_completed",
            discussion_id=discussion_id,
            visibility=record.visibility,
            status="completed",
        )
