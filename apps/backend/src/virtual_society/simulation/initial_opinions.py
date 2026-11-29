"""Coordination of independent initial-opinion requests.

This module deliberately stops after collecting validated initial opinions. It does not
execute a debate, update opinions, create reports, persist state, or emit events.
"""

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from virtual_society.agents.schemas import AgentPersonality, AgentProfile
from virtual_society.gateway.initial_opinions import InitialOpinionProvider, InitialOpinionRequest
from virtual_society.simulation.schemas import InitialOpinion

NonEmptyText = Annotated[str, Field(min_length=1)]
QuestionText = Annotated[str, Field(min_length=1, max_length=2000)]


class _InitialOpinionGenerationSchema(BaseModel):
    """Apply a closed, immutable policy to coordinator input and output records."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class InitialOpinionParticipant(_InitialOpinionGenerationSchema):
    """One selected agent's static context, without any peer or simulation state."""

    profile: AgentProfile
    personality: AgentPersonality

    @model_validator(mode="after")
    def profile_and_personality_must_identify_the_same_agent(self) -> "InitialOpinionParticipant":
        """Reject a participant assembled from different agents' source records."""
        if self.profile.agent_id != self.personality.agent_id:
            msg = "personality.agent_id must match profile.agent_id"
            raise ValueError(msg)
        return self


class GeneratedInitialOpinion(_InitialOpinionGenerationSchema):
    """One validated provider response associated with its source participant."""

    agent_id: UUID
    opinion: InitialOpinion


class EmptyPopulationError(ValueError):
    """Raised when no participant has been selected for initial opinion generation."""


class DuplicateParticipantError(ValueError):
    """Raised when a selected population repeats an agent identity."""


class InvalidInitialOpinionResponseError(ValueError):
    """Raised when a provider returns no response or an invalid response shape."""


class ReturnedOpinionTopicMismatchError(ValueError):
    """Raised when a provider returns a valid opinion for a different topic."""


class InitialOpinionCoordinator:
    """Collect independent initial opinions in the supplied participant order.

    Calls are intentionally sequential for the fixed ten-agent fake-provider scenario.
    This preserves result order and straightforward diagnostics without introducing worker
    scheduling. A later provider integration can add bounded concurrency behind this same
    request boundary while retaining the input order for returned results.
    """

    def __init__(self, provider: InitialOpinionProvider) -> None:
        self._provider = provider

    async def generate_initial_opinions(
        self,
        participants: Sequence[InitialOpinionParticipant],
        *,
        topic_key: NonEmptyText,
        question: QuestionText,
    ) -> tuple[GeneratedInitialOpinion, ...]:
        """Request, validate, and pair one initial opinion for every selected agent."""
        if not participants:
            msg = "at least one participant is required to generate initial opinions"
            raise EmptyPopulationError(msg)

        agent_ids = [participant.profile.agent_id for participant in participants]
        if len(set(agent_ids)) != len(agent_ids):
            msg = "selected participants must not contain duplicate agent IDs"
            raise DuplicateParticipantError(msg)

        results: list[GeneratedInitialOpinion] = []
        for participant in participants:
            request = InitialOpinionRequest(
                profile=AgentProfile.model_validate(participant.profile.model_dump()),
                personality=participant.personality,
                topic_key=topic_key,
                question=question,
            )
            provider_response = await self._provider.generate_initial_opinion(request)
            opinion = self._validate_provider_response(provider_response)
            if opinion.topic_key != topic_key:
                msg = (
                    "provider returned an initial opinion for a topic other than the requested "
                    f"topic for agent {participant.profile.agent_id}"
                )
                raise ReturnedOpinionTopicMismatchError(msg)
            results.append(
                GeneratedInitialOpinion(agent_id=participant.profile.agent_id, opinion=opinion)
            )

        return tuple(results)

    @staticmethod
    def _validate_provider_response(provider_response: object) -> InitialOpinion:
        """Revalidate an untrusted runtime provider return value before using it."""
        if not isinstance(provider_response, InitialOpinion):
            msg = "provider returned no initial opinion or an unsupported response type"
            raise InvalidInitialOpinionResponseError(msg)
        try:
            return InitialOpinion.model_validate(provider_response.model_dump())
        except ValidationError as error:
            msg = "provider returned an invalid initial opinion"
            raise InvalidInitialOpinionResponseError(msg) from error
