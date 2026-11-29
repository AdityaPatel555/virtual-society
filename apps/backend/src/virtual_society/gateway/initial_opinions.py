"""A narrow, provider-neutral boundary for independent initial opinions.

The request deliberately contains one agent's profile and personality only. It has no
population, prior responses, world-state access, or mutation capability. Future hosted
providers can implement the asynchronous protocol without changing this boundary.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from virtual_society.agents.schemas import AgentPersonality, AgentProfile
from virtual_society.simulation.schemas import InitialOpinion

NonEmptyText = Annotated[str, Field(min_length=1)]
QuestionText = Annotated[str, Field(min_length=1, max_length=2000)]


class _GatewaySchema(BaseModel):
    """Apply the provider boundary's closed parsing policy."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class InitialOpinionRequest(_GatewaySchema):
    """The complete permitted context for exactly one initial-opinion request.

    The matching check prevents a caller from combining one agent's identity with another
    agent's personality. Deliberately absent fields make peer profiles, peer opinions,
    simulation history, tools, and mutable world data unavailable at this interface.
    """

    profile: AgentProfile
    personality: AgentPersonality
    topic_key: NonEmptyText
    question: QuestionText

    @model_validator(mode="after")
    def profile_and_personality_must_identify_the_same_agent(self) -> "InitialOpinionRequest":
        """Reject a request that accidentally pairs data from two different agents."""
        if self.profile.agent_id != self.personality.agent_id:
            msg = "personality.agent_id must match profile.agent_id"
            raise ValueError(msg)
        return self


class InitialOpinionProvider(Protocol):
    """Generate one independently scoped initial opinion.

    The protocol is asynchronous because non-fake implementations will normally perform
    network I/O. The coordinator remains sequential for this ten-agent deterministic
    prototype, so asynchronous support does not introduce scheduling or shared context.
    """

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Return a validated opinion for the single agent represented by ``request``."""
        ...


class UnknownScriptedOpinionError(LookupError):
    """Raised when the fake provider has no response for a requested agent."""


class ScriptedOpinionTopicMismatchError(ValueError):
    """Raised when a scripted response does not belong to the requested topic."""


class FakeInitialOpinionProvider:
    """Deterministic provider backed by pre-authored synthetic test responses.

    ``scripted_opinions`` is injected instead of importing tests or fixtures from the
    production package. The responses are copied and revalidated before return, so this
    provider neither mutates nor exposes the source fixture instances. It never makes a
    network request and is a permanent component for deterministic integration tests.
    """

    def __init__(self, scripted_opinions: Mapping[UUID, InitialOpinion]) -> None:
        self._scripted_opinions = MappingProxyType(
            {
                agent_id: InitialOpinion.model_validate(opinion.model_dump())
                for agent_id, opinion in scripted_opinions.items()
            }
        )

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Return the fixed response for the request's agent and matching topic."""
        scripted_opinion = self._scripted_opinions.get(request.profile.agent_id)
        if scripted_opinion is None:
            msg = f"no scripted initial opinion exists for agent {request.profile.agent_id}"
            raise UnknownScriptedOpinionError(msg)
        if scripted_opinion.topic_key != request.topic_key:
            msg = (
                "scripted initial opinion topic does not match the requested topic "
                f"for agent {request.profile.agent_id}"
            )
            raise ScriptedOpinionTopicMismatchError(msg)

        return InitialOpinion.model_validate(scripted_opinion.model_dump())
