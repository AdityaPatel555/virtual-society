"""Pure, deterministic opinion-update mathematics and history provenance assembly.

This module implements the Phase 1 / Day 6 opinion-update formulas from
``docs/implementation-blueprint.md`` (§7) and ``docs/system-design.md`` (§9), with
explicitly documented resolutions for boundary and certainty rules that the blueprint left
configurable.  All functions are pure Python with zero LLM calls, database I/O, or
mutation of input models.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_validator

from virtual_society.agents.schemas import (
    AgentPersonality,
    Opinion,
    UnitInterval,
)
from virtual_society.simulation.debate import RecipientArgumentAssessment
from virtual_society.simulation.schemas import (
    ArgumentAssessment,
    OpinionHistory,
    Probability,
    Stance,
)

_HISTORY_NAMESPACE = UUID("c7e8d910-4b2a-4f7c-8e91-0a1b2c3d4e5f")
_ZERO_TOLERANCE = 1e-12


class _OpinionMathSchema(BaseModel):
    """Apply a closed, immutable validation policy to opinion-math inputs and outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class DuplicateAssessedArgumentError(ValueError):
    """Raised when multiple assessments target the same argument ID in one update."""


class SelfArgumentAssessmentError(ValueError):
    """Raised when an agent attempts to evaluate its own argument as peer influence."""


class AgentOpinionMismatchError(ValueError):
    """Raised when an opinion and personality belong to different agents."""


class NaiveTimestampError(ValueError):
    """Raised when ``recorded_at`` lacks timezone awareness."""


class OpinionUpdateConfig(_OpinionMathSchema):
    """Configurable per-round bounds for deterministic stance and certainty updates."""

    max_delta: float = Field(default=0.15, gt=0.0, le=1.0)
    max_certainty_delta: float = Field(default=0.15, gt=0.0, le=1.0)
    novel_evidence_boost: float = Field(default=1.25, ge=1.0, le=2.0)


class AssessedPeerArgument(_OpinionMathSchema):
    """One validated peer argument assessment paired with author stance and source trust."""

    argument_id: UUID
    author_agent_id: UUID
    peer_stance: Stance
    trust: UnitInterval = 1.0
    assessment: ArgumentAssessment

    @model_validator(mode="after")
    def assessment_must_match_argument_id(self) -> "AssessedPeerArgument":
        """Ensure the embedded assessment explicitly targets ``argument_id``."""
        if self.assessment.argument_id != str(self.argument_id):
            msg = (
                f"assessment.argument_id '{self.assessment.argument_id}' does not match "
                f"argument_id '{self.argument_id}'"
            )
            raise ValueError(msg)
        return self


class ArgumentWeightDetail(_OpinionMathSchema):
    """Inspectable per-argument weighting breakdown for auditability."""

    argument_id: UUID
    confidence_weight: float = Field(ge=0.0, le=1.0)
    evidence_factor: float = Field(ge=0.0, le=1.0)
    hostility_factor: float = Field(ge=0.0, le=1.0)
    weight: float = Field(ge=0.0, le=1.0)
    contributed: bool


class OpinionMathResult(_OpinionMathSchema):
    """Pure numerical outcome of one deterministic opinion-update calculation."""

    previous_stance: Stance
    new_stance: Stance
    stance_delta: float
    stance_changed: bool
    previous_certainty: Probability
    new_certainty: Probability
    certainty_delta: float
    weighted_peer_stance: Stance | None
    total_weight: float = Field(ge=0.0)
    contributing_argument_ids: tuple[UUID, ...] = Field(default_factory=tuple)
    argument_weights: tuple[ArgumentWeightDetail, ...] = Field(default_factory=tuple)
    explanation: str = Field(min_length=1, max_length=500)


class OpinionUpdateResult(_OpinionMathSchema):
    """Complete immutable opinion transition pairing updated ``Opinion`` and ``OpinionHistory``."""

    previous_opinion: Opinion
    updated_opinion: Opinion
    history: OpinionHistory
    math: OpinionMathResult


def _clip(value: float, lower: float, upper: float) -> float:
    """Clamp ``value`` into the closed interval ``[lower, upper]``."""
    return max(lower, min(upper, value))


def _bounded_confidence_weight(
    peer_stance: float,
    current_stance: float,
    confidence_radius: float,
) -> float:
    """Compute bounded-confidence acceptance in ``[0, 1]`` without zero division."""
    distance = abs(peer_stance - current_stance)
    if confidence_radius <= 0.0:
        return 1.0 if distance <= _ZERO_TOLERANCE else 0.0
    return max(0.0, 1.0 - distance / confidence_radius)


def _evidence_factor(
    assessment: ArgumentAssessment,
    evidence_threshold: float,
    novel_evidence_boost: float,
) -> float:
    """Gate claims by ``evidence_threshold`` and reward validated novel evidence."""
    if assessment.evidence_quality < evidence_threshold:
        return 0.0
    if assessment.novel_evidence:
        return min(1.0, assessment.evidence_quality * novel_evidence_boost)
    return assessment.evidence_quality


def _hostility_factor(perceived_hostility: float, trust: float) -> float:
    """Attenuate hostile arguments, eliminating low-trust hostile persuasion."""
    return max(0.0, 1.0 - perceived_hostility * (1.0 - 0.5 * trust))


def _build_explanation(
    *,
    previous_stance: float,
    new_stance: float,
    previous_certainty: float,
    new_certainty: float,
    contributing_count: int,
    assessed_count: int,
) -> str:
    """Generate a concise, deterministic explanation under 500 characters."""
    if assessed_count == 0:
        return "No peer arguments were supplied; stance and certainty remained unchanged."
    if contributing_count == 0:
        return (
            "All assessed peer arguments received zero effective weight after bounded-confidence, "
            "evidence-threshold, relevance, persuasiveness, and hostility checks; stance remained "
            "unchanged."
        )

    stance_diff = new_stance - previous_stance
    certainty_diff = new_certainty - previous_certainty
    if abs(stance_diff) <= _ZERO_TOLERANCE:
        if abs(certainty_diff) <= _ZERO_TOLERANCE:
            return (
                f"Evaluated {contributing_count} weighted peer argument(s); anchor and current "
                "position held stance and certainty steady."
            )
        direction = "increased" if certainty_diff > 0 else "decreased"
        return (
            f"Evaluated {contributing_count} weighted peer argument(s); stance remained unchanged "
            f"while certainty {direction} from {previous_certainty:.3f} to {new_certainty:.3f}."
        )

    return (
        f"Evaluated {contributing_count} weighted peer argument(s); stance shifted by "
        f"{stance_diff:+.3f} (from {previous_stance:.3f} to {new_stance:.3f}) and certainty moved "
        f"from {previous_certainty:.3f} to {new_certainty:.3f}."
    )


def compute_opinion_update(
    *,
    current_stance: Stance,
    anchor_stance: Stance,
    certainty: Probability,
    personality: AgentPersonality,
    assessed_arguments: Sequence[AssessedPeerArgument],
    config: OpinionUpdateConfig | None = None,
) -> OpinionMathResult:
    """Calculate deterministic stance and certainty updates for one agent on one topic."""
    if not (-1.0 <= current_stance <= 1.0):
        msg = "current_stance must be within [-1.0, 1.0]"
        raise ValueError(msg)
    if not (-1.0 <= anchor_stance <= 1.0):
        msg = "anchor_stance must be within [-1.0, 1.0]"
        raise ValueError(msg)
    if not (0.0 <= certainty <= 1.0):
        msg = "certainty must be within [0.0, 1.0]"
        raise ValueError(msg)

    active_config = config or OpinionUpdateConfig()

    seen_ids: set[UUID] = set()
    for item in assessed_arguments:
        if item.argument_id in seen_ids:
            msg = f"duplicate assessed argument_id: {item.argument_id}"
            raise DuplicateAssessedArgumentError(msg)
        seen_ids.add(item.argument_id)
        if item.author_agent_id == personality.agent_id:
            msg = "an agent cannot evaluate its own argument in opinion update math"
            raise SelfArgumentAssessmentError(msg)

    weight_details: list[ArgumentWeightDetail] = []
    contributing_ids: list[UUID] = []
    weighted_stance_sum = 0.0
    weighted_direction_sum = 0.0
    total_weight = 0.0

    for item in assessed_arguments:
        assessment = item.assessment
        conf_w = _bounded_confidence_weight(
            item.peer_stance,
            current_stance,
            personality.confidence_radius,
        )
        ev_factor = _evidence_factor(
            assessment,
            personality.evidence_threshold,
            active_config.novel_evidence_boost,
        )
        host_factor = _hostility_factor(assessment.perceived_hostility, item.trust)
        weight = (
            item.trust
            * assessment.relevance
            * assessment.persuasiveness
            * conf_w
            * ev_factor
            * host_factor
        )
        if weight <= _ZERO_TOLERANCE:
            weight = 0.0

        contributed = weight > 0.0
        if contributed:
            contributing_ids.append(item.argument_id)
            weighted_stance_sum += weight * item.peer_stance
            alignment = 1.0 - abs(item.peer_stance - current_stance)
            weighted_direction_sum += weight * alignment
            total_weight += weight

        weight_details.append(
            ArgumentWeightDetail(
                argument_id=item.argument_id,
                confidence_weight=conf_w,
                evidence_factor=ev_factor,
                hostility_factor=host_factor,
                weight=weight,
                contributed=contributed,
            )
        )

    if total_weight <= 0.0:
        explanation = _build_explanation(
            previous_stance=current_stance,
            new_stance=current_stance,
            previous_certainty=certainty,
            new_certainty=certainty,
            contributing_count=0,
            assessed_count=len(assessed_arguments),
        )
        return OpinionMathResult(
            previous_stance=current_stance,
            new_stance=current_stance,
            stance_delta=0.0,
            stance_changed=False,
            previous_certainty=certainty,
            new_certainty=certainty,
            certainty_delta=0.0,
            weighted_peer_stance=None,
            total_weight=0.0,
            contributing_argument_ids=(),
            argument_weights=tuple(weight_details),
            explanation=explanation,
        )

    mean_peer_stance = _clip(weighted_stance_sum / total_weight, -1.0, 1.0)
    stubbornness = personality.stubbornness
    candidate = stubbornness * anchor_stance + (1.0 - stubbornness) * mean_peer_stance
    raw_delta = _clip(candidate - current_stance, -active_config.max_delta, active_config.max_delta)
    new_stance = _clip(current_stance + raw_delta, -1.0, 1.0)
    if abs(new_stance - current_stance) <= _ZERO_TOLERANCE:
        new_stance = current_stance
    stance_delta = new_stance - current_stance
    stance_changed = new_stance != current_stance

    mean_alignment = weighted_direction_sum / total_weight
    mean_strength = min(1.0, total_weight / len(assessed_arguments))
    raw_certainty_delta = _clip(
        mean_strength * mean_alignment * active_config.max_certainty_delta,
        -active_config.max_certainty_delta,
        active_config.max_certainty_delta,
    )
    new_certainty = _clip(certainty + raw_certainty_delta, 0.0, 1.0)
    if abs(new_certainty - certainty) <= _ZERO_TOLERANCE:
        new_certainty = certainty
    certainty_delta = new_certainty - certainty

    explanation = _build_explanation(
        previous_stance=current_stance,
        new_stance=new_stance,
        previous_certainty=certainty,
        new_certainty=new_certainty,
        contributing_count=len(contributing_ids),
        assessed_count=len(assessed_arguments),
    )

    return OpinionMathResult(
        previous_stance=current_stance,
        new_stance=new_stance,
        stance_delta=stance_delta,
        stance_changed=stance_changed,
        previous_certainty=certainty,
        new_certainty=new_certainty,
        certainty_delta=certainty_delta,
        weighted_peer_stance=mean_peer_stance,
        total_weight=total_weight,
        contributing_argument_ids=tuple(contributing_ids),
        argument_weights=tuple(weight_details),
        explanation=explanation,
    )


def build_assessed_peer_arguments(
    assessments: Sequence[RecipientArgumentAssessment],
    *,
    peer_stances: Mapping[UUID, float],
    trust_by_author: Mapping[UUID, float] | None = None,
) -> tuple[AssessedPeerArgument, ...]:
    """Pair Day-5 ``RecipientArgumentAssessment`` records with peer stances and trust."""
    built: list[AssessedPeerArgument] = []
    for item in assessments:
        author_id = item.argument.author_agent_id
        if author_id not in peer_stances:
            msg = f"missing peer stance for author agent {author_id}"
            raise KeyError(msg)
        trust = 1.0 if trust_by_author is None else trust_by_author.get(author_id, 1.0)
        built.append(
            AssessedPeerArgument(
                argument_id=item.argument.argument_id,
                author_agent_id=author_id,
                peer_stance=peer_stances[author_id],
                trust=trust,
                assessment=item.assessment,
            )
        )
    return tuple(built)


def apply_opinion_update(
    *,
    simulation_id: UUID,
    previous_opinion: Opinion,
    personality: AgentPersonality,
    assessed_arguments: Sequence[AssessedPeerArgument],
    recorded_at: datetime,
    triggering_event_id: UUID | None = None,
    config: OpinionUpdateConfig | None = None,
) -> OpinionUpdateResult:
    """Apply deterministic opinion math and return a new ``Opinion`` plus ``OpinionHistory``."""
    if previous_opinion.agent_id != personality.agent_id:
        msg = "previous_opinion.agent_id must match personality.agent_id"
        raise AgentOpinionMismatchError(msg)
    if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        msg = "recorded_at must include timezone information"
        raise NaiveTimestampError(msg)

    utc_recorded_at = recorded_at.astimezone(UTC)
    source_opinion = Opinion.model_validate(previous_opinion.model_dump())

    math_result = compute_opinion_update(
        current_stance=source_opinion.stance,
        anchor_stance=source_opinion.anchor_stance,
        certainty=source_opinion.certainty,
        personality=personality,
        assessed_arguments=assessed_arguments,
        config=config,
    )

    contributing_refs = tuple(str(arg_id) for arg_id in math_result.contributing_argument_ids)
    merged_evidence = list(source_opinion.evidence_references)
    for ref in contributing_refs:
        if ref not in merged_evidence:
            merged_evidence.append(ref)

    updated_opinion = Opinion(
        agent_id=source_opinion.agent_id,
        world_id=source_opinion.world_id,
        topic_key=source_opinion.topic_key,
        stance=math_result.new_stance,
        anchor_stance=source_opinion.anchor_stance,
        certainty=math_result.new_certainty,
        rationale=math_result.explanation,
        last_updated_at=utc_recorded_at,
        profile_version=source_opinion.profile_version,
        evidence_references=merged_evidence,
    )

    # OpinionHistory limits argument_references to at most 4 items, matching the sparse round cap.
    history_arg_refs = math_result.contributing_argument_ids[:4]
    history_id = uuid5(
        _HISTORY_NAMESPACE,
        f"{simulation_id}:{source_opinion.agent_id}:{source_opinion.topic_key}:"
        f"{utc_recorded_at.isoformat()}:{','.join(str(x) for x in history_arg_refs)}",
    )
    history = OpinionHistory(
        opinion_history_id=history_id,
        simulation_id=simulation_id,
        agent_id=source_opinion.agent_id,
        topic_key=source_opinion.topic_key,
        previous_stance=math_result.previous_stance,
        new_stance=math_result.new_stance,
        previous_certainty=math_result.previous_certainty,
        new_certainty=math_result.new_certainty,
        stance_changed=math_result.stance_changed,
        triggering_event_id=triggering_event_id,
        argument_references=history_arg_refs,
        explanation=math_result.explanation,
        recorded_at=utc_recorded_at,
    )

    return OpinionUpdateResult(
        previous_opinion=source_opinion,
        updated_opinion=updated_opinion,
        history=history,
        math=math_result,
    )


__all__ = [
    "AgentOpinionMismatchError",
    "ArgumentWeightDetail",
    "AssessedPeerArgument",
    "DuplicateAssessedArgumentError",
    "NaiveTimestampError",
    "OpinionMathResult",
    "OpinionUpdateConfig",
    "OpinionUpdateResult",
    "SelfArgumentAssessmentError",
    "apply_opinion_update",
    "build_assessed_peer_arguments",
    "compute_opinion_update",
]
