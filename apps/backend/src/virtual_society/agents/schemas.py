"""Framework-independent validation contracts owned by the agents domain.

``Opinion`` includes both agent and world identifiers so an opinion remains explicitly
scoped when it is passed between future domain services.  Evidence references are opaque
identifiers because persistence and provenance resolution are later milestones.

``AgentDecision`` deliberately omits actor and world identifiers.  The application, not a
model, must derive those from authenticated and scheduled context before authorising an
action.  It is only a typed proposal, never a capability grant.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

NonEmptyText = Annotated[str, Field(min_length=1)]
ShortText = Annotated[str, Field(min_length=1, max_length=500)]
ContentText = Annotated[str, Field(min_length=1, max_length=2000)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0)]
ConfidenceRadius = Annotated[float, Field(ge=0.0, le=2.0)]
Formality = Literal["casual", "conversational", "professional", "academic", "terse"]
EpistemicStyle = Literal[
    "empirical_evidence",
    "lived_experience",
    "institutional_authority",
    "first_principles",
    "community_consensus",
]
DecisionAction = Literal[
    "do_nothing",
    "create_post",
    "create_comment",
    "react",
    "join_community",
    "propose_community",
    "send_dm",
]


class _AgentSchema(BaseModel):
    """Apply the common safety-oriented parsing policy for agent contracts."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VoiceProfile(_AgentSchema):
    """A compact, structured description of an agent's communication style."""

    formality: Formality
    typical_reply_words: int = Field(ge=10, le=160)
    rhetorical_habits: list[NonEmptyText] = Field(min_length=2, max_length=4)
    voice_examples: list[NonEmptyText] = Field(min_length=2, max_length=3)


class AgentProfile(_AgentSchema):
    """The stable identity and declared profile data for one synthetic inhabitant."""

    agent_id: UUID
    world_id: UUID
    handle: NonEmptyText
    display_name: NonEmptyText
    is_synthetic_ai: Literal[True] = True
    native_language: NonEmptyText
    timezone: NonEmptyText
    occupation: NonEmptyText
    expertise: list[NonEmptyText]
    interests: list[NonEmptyText]
    core_values: list[NonEmptyText]
    knowledge_gaps: list[NonEmptyText]
    voice: VoiceProfile
    profile_version: int = Field(ge=1)


class AgentPersonality(_AgentSchema):
    """A stable, versioned set of simulation traits for one agent.

    Traits are independently assigned simulation characteristics. They are not inferred
    from the agent's identity, occupation, location, or other profile attributes, and they
    are not claims of psychological measurement. The epistemic-style values map directly
    to the System Design Document's empirical evidence, lived experience, institutional
    authority, first principles, and community consensus categories.

    This model is frozen so a personality revision requires a new instance with an
    incremented ``personality_version`` rather than a silent in-place mutation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    agent_id: UUID
    personality_version: int = Field(ge=1)
    openness: UnitInterval
    conscientiousness: UnitInterval
    extraversion: UnitInterval
    agreeableness: UnitInterval
    neuroticism: UnitInterval
    stubbornness: UnitInterval
    confidence_radius: ConfidenceRadius
    reactance: UnitInterval
    evidence_threshold: UnitInterval
    epistemic_style: EpistemicStyle


class Opinion(_AgentSchema):
    """One agent's current, world-scoped opinion on a topic.

    ``last_updated_at`` accepts any timezone-aware timestamp and normalizes it to UTC,
    matching the storage convention in the system design.
    """

    agent_id: UUID
    world_id: UUID
    topic_key: NonEmptyText
    stance: float = Field(ge=-1.0, le=1.0)
    anchor_stance: float = Field(ge=-1.0, le=1.0)
    certainty: float = Field(ge=0.0, le=1.0)
    rationale: ShortText
    last_updated_at: datetime
    profile_version: int = Field(ge=1)
    evidence_references: list[NonEmptyText] = Field(default_factory=list)

    @field_validator("last_updated_at")
    @classmethod
    def last_updated_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        """Reject naïve datetimes and store aware values in UTC."""
        if value.tzinfo is None or value.utcoffset() is None:
            msg = "last_updated_at must include timezone information"
            raise ValueError(msg)
        return value.astimezone(UTC)


class AgentDecision(_AgentSchema):
    """A constrained action proposal returned by an agent decision policy or model."""

    action: DecisionAction
    reason: ShortText
    content: ContentText | None = None
    target_ref: NonEmptyText | None = None
    topic_keys: list[NonEmptyText] = Field(default_factory=list, max_length=5)
