"""Cognitive state schemas for synthetic Virtual Society inhabitants."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from virtual_society.agents.schemas import (
    AgentPersonality,
    AgentProfile,
    NonEmptyText,
    ShortText,
    UnitInterval,
)

LengthBand = Literal["terse", "short", "medium", "detailed"]
ExamplePreference = Literal["everyday", "technical", "anecdotal", "empirical", "adaptive"]
ConversationScope = Literal["general_discussion", "direct_mention", "branch_reply"]


def _ensure_utc(value: datetime, field_name: str) -> datetime:
    """Reject naive datetimes and normalize timezone-aware datetimes to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        msg = f"{field_name} must include timezone information"
        raise ValueError(msg)
    return value.astimezone(UTC)


class _CognitionSchema(BaseModel):
    """Apply closed parsing rules for all cognitive state models."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class KnowledgeProfile(_CognitionSchema):
    """Structured domain expertise, familiarity, gaps, blind spots, and reasoning habits."""

    expertise: list[NonEmptyText] = Field(min_length=1)
    familiarity: dict[NonEmptyText, UnitInterval] = Field(min_length=1)
    knowledge_gaps: list[NonEmptyText] = Field(min_length=1)
    misconceptions: list[NonEmptyText] = Field(min_length=1)
    reasoning_preferences: list[NonEmptyText] = Field(min_length=1)


class EmotionalState(_CognitionSchema):
    """Bounded transient affective state modulating tone without overriding core values."""

    curiosity: UnitInterval
    frustration: UnitInterval
    conviction: UnitInterval
    caution: UnitInterval
    excitement: UnitInterval
    uncertainty: UnitInterval
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def _validate_updated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value, "updated_at")


class BeliefRecord(_CognitionSchema):
    """Persistent topic-scoped belief record updated via deterministic opinion math."""

    agent_id: UUID
    topic_key: NonEmptyText
    stance: float = Field(ge=-1.0, le=1.0)
    anchor_stance: float = Field(ge=-1.0, le=1.0)
    certainty: UnitInterval
    rationale: ShortText
    evidence_references: list[NonEmptyText] = Field(default_factory=list)
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def _validate_updated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value, "updated_at")


class EpisodicMemory(_CognitionSchema):
    """Public episodic record distilled from a completed public discussion."""

    memory_id: UUID
    agent_id: UUID
    discussion_id: NonEmptyText
    visibility: Literal["public"] = "public"
    topic_key: NonEmptyText
    summary: ShortText
    keywords: list[NonEmptyText] = Field(default_factory=list)
    importance: UnitInterval
    source_message_ids: list[NonEmptyText] = Field(default_factory=list)
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _validate_created_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value, "created_at")


class SemanticMemory(_CognitionSchema):
    """Consolidated long-term public conclusion synthesized across episodes."""

    semantic_id: UUID
    agent_id: UUID
    visibility: Literal["public"] = "public"
    topic_key: NonEmptyText
    conclusion: ShortText
    confidence: UnitInterval
    supporting_episode_ids: list[UUID] = Field(default_factory=list)
    importance: UnitInterval
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def _validate_updated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value, "updated_at")


class SocialRelationship(_CognitionSchema):
    """Directed, asymmetric social attitude toward a peer or human participant."""

    source_agent_id: UUID
    target_handle: NonEmptyText
    familiarity: UnitInterval = 0.0
    trust: UnitInterval = 0.5
    respect: UnitInterval = 0.5
    affinity: UnitInterval = 0.5
    interaction_count: int = Field(default=0, ge=0)
    last_interaction_at: datetime
    notes: list[ShortText] = Field(default_factory=list, max_length=5)

    @field_validator("last_interaction_at")
    @classmethod
    def _validate_last_interaction_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value, "last_interaction_at")


class CommunicationProfile(_CognitionSchema):
    """Conversational rhythm and participation tendencies for one inhabitant."""

    directness: UnitInterval
    humor_tendency: UnitInterval
    initiative: UnitInterval
    questioning_tendency: UnitInterval
    emotional_expressiveness: UnitInterval
    analytical_depth: UnitInterval
    disagreement_comfort: UnitInterval
    typical_length_band: LengthBand
    example_preference: ExamplePreference
    rhythm_note: ShortText


class PersonalProfile(_CognitionSchema):
    """Persistent everyday personal tastes and quirks distinct from domain expertise."""

    pet_preference: ShortText
    hobbies: list[NonEmptyText] = Field(min_length=1)
    everyday_tastes: list[NonEmptyText] = Field(min_length=1)
    personal_quirk: ShortText


class InhabitantCognitiveState(_CognitionSchema):
    """Complete assembled cognitive context for one synthetic inhabitant."""

    profile: AgentProfile
    personality: AgentPersonality
    knowledge: KnowledgeProfile
    emotional_state: EmotionalState
    communication: CommunicationProfile | None = None
    personal: PersonalProfile | None = None
    beliefs: dict[NonEmptyText, BeliefRecord] = Field(default_factory=dict)
    episodic_memories: list[EpisodicMemory] = Field(default_factory=list)
    semantic_memories: list[SemanticMemory] = Field(default_factory=list)
    relationships: dict[NonEmptyText, SocialRelationship] = Field(default_factory=dict)
