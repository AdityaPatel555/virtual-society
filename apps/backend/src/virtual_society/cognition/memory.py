"""Public-only memory retrieval and post-discussion cognitive consolidation."""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from virtual_society.agents.opinion_math import AssessedPeerArgument, compute_opinion_update
from virtual_society.agents.schemas import AgentPersonality
from virtual_society.cognition.schemas import (
    BeliefRecord,
    EmotionalState,
    EpisodicMemory,
    InhabitantCognitiveState,
    SemanticMemory,
    SocialRelationship,
)
from virtual_society.simulation.schemas import ArgumentAssessment, OpinionHistory

_MEMORY_NAMESPACE = UUID("31d7b2a9-5c4e-48e1-9a14-7e01f2d9b6c1")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "for",
        "from",
        "how",
        "if",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "their",
        "they",
        "this",
        "to",
        "use",
        "what",
        "when",
        "while",
        "with",
        "you",
    }
)
_POSITIVE_TONE_WORDS = frozenset(
    {
        "agree",
        "helpful",
        "fair",
        "support",
        "benefit",
        "allow",
        "useful",
        "constructive",
        "clarifies",
        "good",
        "practical",
    }
)
_NEGATIVE_TONE_WORDS = frozenset(
    {
        "ban",
        "prohibit",
        "risk",
        "harm",
        "wrong",
        "naive",
        "fail",
        "dangerous",
        "worse",
        "never",
        "reject",
        "hurts",
    }
)
_HOSTILE_WORDS = frozenset(
    {
        "ridiculous",
        "absurd",
        "clueless",
        "nonsense",
        "ignorant",
        "foolish",
        "lazy",
        "magic",
    }
)
_EVIDENCE_WORDS = frozenset(
    {
        "study",
        "studies",
        "data",
        "evidence",
        "test",
        "tests",
        "trace",
        "example",
        "measure",
        "metric",
        "metrics",
        "cohort",
        "error",
        "because",
        "specific",
        "benchmark",
    }
)


class PrivateConsolidationForbiddenError(ValueError):
    """Raised when non-public discussion data is passed to public consolidation."""


@dataclass(frozen=True, slots=True)
class RetrievedMemory:
    """One ranked public episodic or semantic memory returned for prompt assembly."""

    kind: str  # "episodic" | "semantic"
    memory_id: UUID
    topic_key: str
    text: str
    importance: float
    score: float
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ConsolidationMessage:
    """Minimal immutable view of one discussion message used during consolidation."""

    message_id: str
    author_handle: str
    author_agent_id: UUID | None
    author_type: str  # "inhabitant" | "human"
    content: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ConsolidationOutput:
    """Persisted public cognitive updates produced after a public discussion."""

    updated_beliefs: tuple[BeliefRecord, ...]
    opinion_histories: tuple[OpinionHistory, ...]
    new_episodes: tuple[EpisodicMemory, ...]
    updated_semantics: tuple[SemanticMemory, ...]
    updated_emotions: tuple[tuple[UUID, EmotionalState], ...]
    updated_relationships: tuple[SocialRelationship, ...]


def tokenize_keywords(text: str) -> list[str]:
    """Extract normalized meaningful keywords from text in order of first appearance."""
    seen: set[str] = set()
    tokens: list[str] = []
    for raw in re.findall(r"[a-z0-9_]+", text.lower()):
        if len(raw) < 2 or raw in _STOPWORDS:
            continue
        if raw not in seen:
            seen.add(raw)
            tokens.append(raw)
    return tokens


def derive_topic_key(question: str) -> str:
    """Derive a stable, compact topic key from a user question (excluding @mentions)."""
    mentionless = re.sub(r"@(?:u/)?[A-Za-z0-9_]+", " ", question)
    tokens = tokenize_keywords(mentionless)
    ai_edu_markers = {"ai", "generative", "programming", "universities", "students", "introductory"}
    if len(set(tokens) & ai_edu_markers) >= 3:
        return "ai-in-introductory-programming"
    if not tokens:
        return "general-discussion"
    return "-".join(tokens[:6])[:64]


def _recency_score(created_at: datetime, now: datetime) -> float:
    age_seconds = max(0.0, (now.astimezone(UTC) - created_at.astimezone(UTC)).total_seconds())
    age_hours = age_seconds / 3600.0
    return math.exp(-age_hours / 168.0)


def _topic_match_score(memory_topic: str, query_topic: str | None) -> float:
    if not query_topic:
        return 0.0
    if memory_topic == query_topic:
        return 1.0
    mem_parts = set(memory_topic.split("-"))
    query_parts = set(query_topic.split("-"))
    if not mem_parts or not query_parts:
        return 0.0
    return 0.6 * (len(mem_parts & query_parts) / len(mem_parts | query_parts))


def _lexical_overlap(query_tokens: set[str], memory_tokens: set[str]) -> float:
    if not query_tokens or not memory_tokens:
        return 0.0
    return len(query_tokens & memory_tokens) / max(1, len(query_tokens))


def retrieve_relevant_memories(
    *,
    episodic_memories: Sequence[EpisodicMemory],
    semantic_memories: Sequence[SemanticMemory],
    query_text: str,
    topic_key: str | None = None,
    now: datetime | None = None,
    top_k: int = 4,
    min_relevance: float = 0.0,
    require_lexical_or_topic_match: bool = False,
) -> tuple[RetrievedMemory, ...]:
    """Retrieve up to ``top_k`` strictly public memories ranked by relevance and recency."""
    if top_k <= 0:
        return ()

    current_time = (now or datetime.now(UTC)).astimezone(UTC)
    query_tokens = set(tokenize_keywords(query_text))
    if topic_key:
        query_tokens.update(tokenize_keywords(topic_key.replace("-", " ")))

    candidates: list[RetrievedMemory] = []

    for episode in episodic_memories:
        if getattr(episode, "visibility", None) != "public":
            continue
        mem_tokens = set(episode.keywords) | set(tokenize_keywords(episode.summary))
        lexical = _lexical_overlap(query_tokens, mem_tokens)
        topic_score = _topic_match_score(episode.topic_key, topic_key)
        if require_lexical_or_topic_match and lexical <= 0.0 and topic_score <= 0.0:
            continue
        recency = _recency_score(episode.created_at, current_time)
        score = 0.35 * lexical + 0.25 * topic_score + 0.25 * episode.importance + 0.15 * recency
        if score < min_relevance:
            continue
        candidates.append(
            RetrievedMemory(
                kind="episodic",
                memory_id=episode.memory_id,
                topic_key=episode.topic_key,
                text=episode.summary,
                importance=episode.importance,
                score=round(score, 6),
                created_at=episode.created_at,
            )
        )

    for semantic in semantic_memories:
        if getattr(semantic, "visibility", None) != "public":
            continue
        mem_tokens = set(tokenize_keywords(semantic.conclusion))
        lexical = _lexical_overlap(query_tokens, mem_tokens)
        topic_score = _topic_match_score(semantic.topic_key, topic_key)
        if require_lexical_or_topic_match and lexical <= 0.0 and topic_score <= 0.0:
            continue
        recency = _recency_score(semantic.updated_at, current_time)
        score = 0.35 * lexical + 0.25 * topic_score + 0.25 * semantic.importance + 0.15 * recency
        if score < min_relevance:
            continue
        candidates.append(
            RetrievedMemory(
                kind="semantic",
                memory_id=semantic.semantic_id,
                topic_key=semantic.topic_key,
                text=semantic.conclusion,
                importance=semantic.importance,
                score=round(score, 6),
                created_at=semantic.updated_at,
            )
        )

    ranked = sorted(
        candidates,
        key=lambda item: (-item.score, -item.created_at.timestamp(), str(item.memory_id)),
    )
    return tuple(ranked[:top_k])


def retrieve_relevant_belief(
    beliefs: Mapping[str, BeliefRecord],
    *,
    topic_key: str,
    query_text: str = "",
) -> BeliefRecord | None:
    """Return exact topic belief or highest-scoring related public belief (>= 0.25)."""
    exact = beliefs.get(topic_key)
    if exact is not None:
        return exact
    if not beliefs:
        return None

    q_tokens = set(tokenize_keywords(f"{query_text} {topic_key.replace('-', ' ')}"))
    best_belief: BeliefRecord | None = None
    best_score = 0.0
    for candidate in beliefs.values():
        slug_score = _topic_match_score(candidate.topic_key, topic_key)
        rationale_tokens = set(
            tokenize_keywords(f"{candidate.topic_key.replace('-', ' ')} {candidate.rationale}")
        )
        lex_score = _lexical_overlap(q_tokens, rationale_tokens)
        score = max(slug_score, 0.5 * slug_score + 0.65 * lex_score)
        if score > best_score:
            best_score = score
            best_belief = candidate
    return best_belief if best_score >= 0.25 else None


def format_relationship_cues(
    state: InhabitantCognitiveState,
    speaker_handles: Sequence[str],
    *,
    max_items: int = 3,
) -> tuple[str, ...]:
    """Summarize public social relationship cues toward speakers active in the thread."""
    cues: list[str] = []
    seen: set[str] = set()
    for handle in speaker_handles:
        if handle == state.profile.handle or handle in seen:
            continue
        seen.add(handle)
        rel = state.relationships.get(handle)
        if rel is None or (
            rel.interaction_count == 0 and rel.familiarity <= 0.05 and not rel.notes
        ):
            continue
        tone_bits: list[str] = []
        if rel.respect >= 0.70:
            tone_bits.append(f"high respect ({rel.respect:.2f})")
        elif rel.respect <= 0.35:
            tone_bits.append(f"low respect ({rel.respect:.2f})")
        if rel.affinity >= 0.68:
            tone_bits.append(f"warm rapport ({rel.affinity:.2f})")
        elif rel.affinity <= 0.45:
            tone_bits.append(f"cool/frictional ({rel.affinity:.2f})")
        if rel.trust >= 0.70:
            tone_bits.append("trusted")
        summary = ", ".join(tone_bits) or f"familiar (trust {rel.trust:.2f})"
        note_part = f" — {rel.notes[-1]}" if rel.notes else ""
        cues.append(f"u/{handle}: {summary}{note_part}")
        if len(cues) >= max_items:
            break
    return tuple(cues)


def _clip(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return round(max(low, min(high, value)), 4)


def _estimate_message_stance(text: str, baseline_stance: float | None) -> float:
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    pos_hits = len(tokens & _POSITIVE_TONE_WORDS)
    neg_hits = len(tokens & _NEGATIVE_TONE_WORDS)
    if pos_hits == neg_hits:
        return baseline_stance if baseline_stance is not None else 0.0
    lexical_stance = max(-0.85, min(0.85, (pos_hits - neg_hits) * 0.25))
    if baseline_stance is None:
        return lexical_stance
    return round(0.6 * baseline_stance + 0.4 * lexical_stance, 4)


def _estimate_hostility(text: str) -> float:
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    hits = len(tokens & _HOSTILE_WORDS)
    return min(1.0, hits * 0.35)


def _estimate_evidence_quality(text: str, query_tokens: set[str]) -> tuple[float, float, bool]:
    tokens = set(tokenize_keywords(text))
    overlap = len(tokens & query_tokens) / max(1, len(query_tokens))
    relevance = _clip(0.35 + 0.65 * overlap)
    evidence_hits = len(set(re.findall(r"[a-z]+", text.lower())) & _EVIDENCE_WORDS)
    length_bonus = min(0.30, len(text) / 600.0)
    evidence_quality = _clip(0.30 + min(0.45, evidence_hits * 0.14) + length_bonus)
    novel_evidence = evidence_hits >= 2
    return relevance, evidence_quality, novel_evidence


def _summarize_episode(handle: str, question: str, messages: Sequence[ConsolidationMessage]) -> str:
    own_msgs = [m.content for m in messages if m.author_handle == handle]
    peer_handles = sorted({m.author_handle for m in messages if m.author_handle != handle})
    own_snippet = own_msgs[-1][:210].strip() if own_msgs else "Listened to peers."
    peers_text = ", ".join(f"u/{p}" for p in peer_handles[:3]) or "peers"
    raw = f"On '{question[:90]}': argued '{own_snippet}' alongside {peers_text}."
    return raw[:495]


def _update_emotion_after_discussion(
    current: EmotionalState,
    personality: AgentPersonality,
    *,
    stance_delta: float,
    certainty_delta: float,
    max_hostility: float,
    peer_count: int,
    now: datetime,
) -> EmotionalState:
    curiosity = _clip(
        current.curiosity * 0.85 + personality.openness * 0.15 + min(0.10, peer_count * 0.02)
    )
    frustration = _clip(
        current.frustration * 0.70 + max_hostility * (0.25 + 0.25 * personality.neuroticism)
    )
    conviction = _clip(current.conviction + certainty_delta * 0.5 - abs(stance_delta) * 0.25)
    caution = _clip(current.caution * 0.85 + personality.evidence_threshold * 0.15)
    excitement = _clip(current.excitement * 0.80 + personality.extraversion * 0.15 + 0.05)
    uncertainty = _clip(current.uncertainty - certainty_delta * 0.5 + abs(stance_delta) * 0.2)
    return EmotionalState(
        curiosity=curiosity,
        frustration=frustration,
        conviction=conviction,
        caution=caution,
        excitement=excitement,
        uncertainty=uncertainty,
        updated_at=now,
    )


def consolidate_public_discussion(
    *,
    discussion_id: str,
    discussion_visibility: str,
    question: str,
    topic_key: str,
    messages: Sequence[ConsolidationMessage],
    participant_states: dict[UUID, InhabitantCognitiveState],
    now: datetime | None = None,
) -> ConsolidationOutput:
    """Consolidate a completed public discussion into beliefs, memories, emotions, and edges.

    Strictly forbids private visibility to guarantee private conversations never leak into
    shared public state.
    """
    if discussion_visibility != "public":
        msg = (
            "Private discussions must NEVER be consolidated into shared public cognitive state "
            f"(received visibility={discussion_visibility!r})."
        )
        raise PrivateConsolidationForbiddenError(msg)

    utc_now = (now or datetime.now(UTC)).astimezone(UTC)
    query_tokens = set(tokenize_keywords(question))
    sim_uuid = uuid5(_MEMORY_NAMESPACE, f"discussion:{discussion_id}")

    updated_beliefs: list[BeliefRecord] = []
    opinion_histories: list[OpinionHistory] = []
    new_episodes: list[EpisodicMemory] = []
    updated_semantics: list[SemanticMemory] = []
    updated_emotions: list[tuple[UUID, EmotionalState]] = []
    updated_relationships: list[SocialRelationship] = []

    author_last_stance: dict[str, float] = {}
    for msg_item in messages:
        baseline: float | None = None
        if msg_item.author_agent_id and msg_item.author_agent_id in participant_states:
            existing_belief = participant_states[msg_item.author_agent_id].beliefs.get(topic_key)
            if existing_belief is not None:
                baseline = existing_belief.stance
        author_last_stance[msg_item.author_handle] = _estimate_message_stance(
            msg_item.content, baseline
        )

    for agent_id, state in participant_states.items():
        handle = state.profile.handle
        own_messages = [m for m in messages if m.author_handle == handle]
        peer_messages = [m for m in messages if m.author_handle != handle and m.content.strip()]
        if not own_messages and not peer_messages:
            continue

        existing_belief = state.beliefs.get(topic_key)
        if existing_belief is not None:
            current_stance = existing_belief.stance
            anchor_stance = existing_belief.anchor_stance
            certainty = existing_belief.certainty
            existing_refs = list(existing_belief.evidence_references)
            rationale = existing_belief.rationale
        else:
            current_stance = _estimate_message_stance(
                own_messages[0].content if own_messages else question,
                None,
            )
            anchor_stance = current_stance
            certainty = 0.45
            existing_refs = []
            rationale = (
                own_messages[0].content[:480]
                if own_messages
                else f"Initial framing on {topic_key}."
            )

        assessed_args: list[AssessedPeerArgument] = []
        max_hostility = 0.0
        seen_peer_handles: dict[str, list[ConsolidationMessage]] = {}

        for peer_msg in peer_messages:
            seen_peer_handles.setdefault(peer_msg.author_handle, []).append(peer_msg)

        # Evaluate at most 1 latest substantive message per peer (capped at 4 to keep sparse).
        for peer_handle, peer_group in list(seen_peer_handles.items())[:4]:
            peer_msg = peer_group[-1]
            peer_agent_uuid = peer_msg.author_agent_id or uuid5(
                _MEMORY_NAMESPACE, f"external-author:{peer_handle}"
            )
            if peer_agent_uuid == agent_id:
                continue
            arg_uuid = uuid5(_MEMORY_NAMESPACE, f"msg:{discussion_id}:{peer_msg.message_id}")
            rel_edge = state.relationships.get(peer_handle)
            trust = rel_edge.trust if rel_edge is not None else 0.60
            relevance, ev_quality, novel = _estimate_evidence_quality(
                peer_msg.content, query_tokens
            )
            hostility = _estimate_hostility(peer_msg.content)
            max_hostility = max(max_hostility, hostility)
            persuasiveness = _clip(0.35 + 0.45 * ev_quality + 0.20 * relevance)
            peer_stance = author_last_stance.get(peer_handle, 0.0)
            assessed_args.append(
                AssessedPeerArgument(
                    argument_id=arg_uuid,
                    author_agent_id=peer_agent_uuid,
                    peer_stance=peer_stance,
                    trust=trust,
                    assessment=ArgumentAssessment(
                        argument_id=str(arg_uuid),
                        relevance=relevance,
                        persuasiveness=persuasiveness,
                        novel_evidence=novel,
                        evidence_quality=ev_quality,
                        perceived_hostility=hostility,
                        explanation=f"Evaluated public message from u/{peer_handle}.",
                    ),
                )
            )

        math_result = compute_opinion_update(
            current_stance=current_stance,
            anchor_stance=anchor_stance,
            certainty=certainty,
            personality=state.personality,
            assessed_arguments=assessed_args,
        )

        merged_refs = list(existing_refs)
        for ref_id in math_result.contributing_argument_ids:
            ref_str = str(ref_id)
            if ref_str not in merged_refs:
                merged_refs.append(ref_str)

        new_rationale = rationale
        if math_result.stance_changed or existing_belief is None:
            new_rationale = math_result.explanation

        new_belief = BeliefRecord(
            agent_id=agent_id,
            topic_key=topic_key,
            stance=math_result.new_stance,
            anchor_stance=anchor_stance,
            certainty=math_result.new_certainty,
            rationale=new_rationale,
            evidence_references=merged_refs,
            updated_at=utc_now,
        )
        updated_beliefs.append(new_belief)

        history_refs = math_result.contributing_argument_ids[:4]
        trig_id = sim_uuid if (math_result.stance_changed and not history_refs) else None
        history = OpinionHistory(
            opinion_history_id=uuid5(
                _MEMORY_NAMESPACE,
                f"history:{discussion_id}:{agent_id}:{utc_now.isoformat()}",
            ),
            simulation_id=sim_uuid,
            agent_id=agent_id,
            topic_key=topic_key,
            previous_stance=math_result.previous_stance,
            new_stance=math_result.new_stance,
            previous_certainty=math_result.previous_certainty,
            new_certainty=math_result.new_certainty,
            stance_changed=math_result.stance_changed,
            triggering_event_id=trig_id,
            argument_references=history_refs,
            explanation=math_result.explanation,
            recorded_at=utc_now,
        )
        opinion_histories.append(history)

        ep_keywords = tokenize_keywords(question + " " + " ".join(m.content for m in own_messages))[
            :8
        ]
        importance = _clip(
            0.45
            + (0.20 if own_messages else 0.0)
            + min(0.25, abs(math_result.stance_delta) * 2.0)
            + (0.10 if any(m.author_type == "human" for m in peer_messages) else 0.0)
        )
        episode = EpisodicMemory(
            memory_id=uuid5(_MEMORY_NAMESPACE, f"ep:{discussion_id}:{agent_id}"),
            agent_id=agent_id,
            discussion_id=discussion_id,
            visibility="public",
            topic_key=topic_key,
            summary=_summarize_episode(handle, question, messages),
            keywords=ep_keywords,
            importance=importance,
            source_message_ids=[m.message_id for m in own_messages[:4]],
            created_at=utc_now,
        )
        new_episodes.append(episode)

        same_topic_episodes = [
            ep
            for ep in state.episodic_memories
            if ep.visibility == "public" and ep.topic_key == topic_key
        ]
        same_topic_episodes.append(episode)
        if len(same_topic_episodes) >= 2 or abs(math_result.stance_delta) >= 0.03:
            direction = (
                "supportive"
                if math_result.new_stance > 0.2
                else "skeptical"
                if math_result.new_stance < -0.2
                else "mixed"
            )
            conclusion = (
                f"Across {len(same_topic_episodes)} public discussion(s) on {topic_key}, "
                f"position remains {direction} (stance {math_result.new_stance:+.2f}): "
                f"{new_rationale[:280]}"
            )[:495]
            updated_semantics.append(
                SemanticMemory(
                    semantic_id=uuid5(_MEMORY_NAMESPACE, f"sem:{agent_id}:{topic_key}"),
                    agent_id=agent_id,
                    visibility="public",
                    topic_key=topic_key,
                    conclusion=conclusion,
                    confidence=math_result.new_certainty,
                    supporting_episode_ids=[ep.memory_id for ep in same_topic_episodes[-6:]],
                    importance=_clip(0.55 + 0.30 * math_result.new_certainty),
                    updated_at=utc_now,
                )
            )

        updated_emotions.append(
            (
                agent_id,
                _update_emotion_after_discussion(
                    state.emotional_state,
                    state.personality,
                    stance_delta=math_result.stance_delta,
                    certainty_delta=math_result.certainty_delta,
                    max_hostility=max_hostility,
                    peer_count=len(seen_peer_handles),
                    now=utc_now,
                ),
            )
        )

        for peer_handle, peer_group in seen_peer_handles.items():
            prev_rel = state.relationships.get(peer_handle)
            base_fam = prev_rel.familiarity if prev_rel else 0.0
            base_trust = prev_rel.trust if prev_rel else 0.50
            base_respect = prev_rel.respect if prev_rel else 0.50
            base_affinity = prev_rel.affinity if prev_rel else 0.50
            prev_count = prev_rel.interaction_count if prev_rel else 0
            prev_notes = list(prev_rel.notes) if prev_rel else []

            peer_text = " ".join(m.content for m in peer_group)
            peer_hostility = _estimate_hostility(peer_text)
            _, peer_ev, _ = _estimate_evidence_quality(peer_text, query_tokens)
            peer_stance = author_last_stance.get(peer_handle, 0.0)
            stance_diff = abs(peer_stance - math_result.new_stance)

            # Disagreement can lower affinity slightly without reducing respect for strong evidence.
            affinity_delta = (0.04 if stance_diff < 0.6 else -0.02) - 0.12 * peer_hostility
            respect_delta = 0.04 * peer_ev - 0.10 * peer_hostility
            trust_delta = (0.03 if peer_ev >= 0.5 else 0.0) - 0.12 * peer_hostility
            note = f"Public exchange on {topic_key} ({len(peer_group)} msg)."
            notes = (prev_notes + [note])[-5:]

            updated_relationships.append(
                SocialRelationship(
                    source_agent_id=agent_id,
                    target_handle=peer_handle,
                    familiarity=_clip(base_fam + 0.08),
                    trust=_clip(base_trust + trust_delta),
                    respect=_clip(base_respect + respect_delta),
                    affinity=_clip(base_affinity + affinity_delta),
                    interaction_count=prev_count + 1,
                    last_interaction_at=utc_now,
                    notes=notes,
                )
            )

    return ConsolidationOutput(
        updated_beliefs=tuple(updated_beliefs),
        opinion_histories=tuple(opinion_histories),
        new_episodes=tuple(new_episodes),
        updated_semantics=tuple(updated_semantics),
        updated_emotions=tuple(updated_emotions),
        updated_relationships=tuple(updated_relationships),
    )
