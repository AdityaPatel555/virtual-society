"""A closed, provider-neutral boundary for bounded peer-argument assessment.

Requests expose exactly one recipient's identity, personality, initial opinion, shared
prompt metadata, and up to four selected peer arguments.  Population lists, peer
profiles, peer personalities, unselected arguments, and mutable world state are
structurally absent from this interface.
"""

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from virtual_society.agents.schemas import AgentPersonality, AgentProfile
from virtual_society.simulation.schemas import Argument, ArgumentAssessment, InitialOpinion

NonEmptyText = Annotated[str, Field(min_length=1)]
QuestionText = Annotated[str, Field(min_length=1, max_length=2000)]


class _DebateGatewaySchema(BaseModel):
    """Apply a closed, immutable parsing policy at the assessment provider boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ArgumentAssessmentRequest(_DebateGatewaySchema):
    """The complete permitted context for one recipient's sparse debate evaluation."""

    profile: AgentProfile
    personality: AgentPersonality
    initial_opinion: InitialOpinion
    topic_key: NonEmptyText
    question: QuestionText
    debate_round: int = Field(ge=1, le=3)
    peer_arguments: tuple[Argument, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def request_must_be_isolated_and_consistent(self) -> "ArgumentAssessmentRequest":
        """Enforce single-recipient identity and valid peer-argument exposure bounds."""
        if self.profile.agent_id != self.personality.agent_id:
            msg = "personality.agent_id must match profile.agent_id"
            raise ValueError(msg)
        if self.initial_opinion.topic_key != self.topic_key:
            msg = "initial_opinion.topic_key must match topic_key"
            raise ValueError(msg)

        seen_ids: set[UUID] = set()
        simulation_ids: set[UUID] = set()
        for argument in self.peer_arguments:
            if argument.author_agent_id == self.profile.agent_id:
                msg = "peer_arguments must not include the recipient's own arguments"
                raise ValueError(msg)
            if argument.debate_round != self.debate_round:
                msg = "every peer argument must match the requested debate_round"
                raise ValueError(msg)
            if argument.argument_id in seen_ids:
                msg = "peer_arguments must not contain duplicate argument IDs"
                raise ValueError(msg)
            seen_ids.add(argument.argument_id)
            simulation_ids.add(argument.simulation_id)

        if len(simulation_ids) != 1:
            msg = "all peer_arguments in one request must belong to the same simulation"
            raise ValueError(msg)
        return self


class ArgumentAssessmentProvider(Protocol):
    """Evaluate exposed peer arguments for one isolated recipient request."""

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> Sequence[ArgumentAssessment]:
        """Return one validated assessment per exposed argument in ``request``."""
        ...


class AssessmentValidationError(ValueError):
    """Base error raised when a provider returns invalid argument assessments."""


class MissingAssessmentError(AssessmentValidationError):
    """Raised when one or more exposed arguments lack a returned assessment."""


class DuplicateAssessmentError(AssessmentValidationError):
    """Raised when a provider returns multiple assessments for the same argument."""


class UnexpectedAssessmentError(AssessmentValidationError):
    """Raised when an assessment references an argument outside the recipient's request."""


def validate_assessments_for_request(
    request: ArgumentAssessmentRequest,
    raw_assessments: object,
) -> tuple[ArgumentAssessment, ...]:
    """Validate provider output completeness, uniqueness, and scope against ``request``."""
    if isinstance(raw_assessments, (str, bytes)) or not isinstance(raw_assessments, Sequence):
        msg = "provider must return a sequence of ArgumentAssessment objects"
        raise AssessmentValidationError(msg)

    expected_ids = [str(argument.argument_id) for argument in request.peer_arguments]
    expected_set = set(expected_ids)
    assessments_by_id: dict[str, ArgumentAssessment] = {}

    for item in raw_assessments:
        if not isinstance(item, ArgumentAssessment):
            msg = "provider returned a non-ArgumentAssessment item"
            raise AssessmentValidationError(msg)
        try:
            validated = ArgumentAssessment.model_validate(item.model_dump())
        except ValidationError as error:
            msg = "provider returned an invalid ArgumentAssessment"
            raise AssessmentValidationError(msg) from error

        if validated.argument_id not in expected_set:
            msg = f"provider returned unexpected assessment for argument '{validated.argument_id}'"
            raise UnexpectedAssessmentError(msg)
        if validated.argument_id in assessments_by_id:
            msg = f"provider returned duplicate assessment for argument '{validated.argument_id}'"
            raise DuplicateAssessmentError(msg)
        assessments_by_id[validated.argument_id] = validated

    missing_ids = [arg_id for arg_id in expected_ids if arg_id not in assessments_by_id]
    if missing_ids:
        msg = f"provider omitted assessments for arguments: {', '.join(missing_ids)}"
        raise MissingAssessmentError(msg)

    return tuple(assessments_by_id[arg_id] for arg_id in expected_ids)


class FakeArgumentAssessmentProvider:
    """Deterministic test double returning neutral or explicitly scripted assessments.

    This provider makes zero network calls and never modifies opinion values.  When
    ``scripted_assessments`` is omitted, every exposed argument receives a fixed neutral
    prototype assessment.  When ``scripted_assessments`` is provided, lookups use
    ``(recipient_agent_id, argument_id)`` and strictly enforce completeness and ID match.
    """

    def __init__(
        self,
        scripted_assessments: Mapping[tuple[UUID, UUID], ArgumentAssessment] | None = None,
    ) -> None:
        self._has_scripts = scripted_assessments is not None
        copied: dict[tuple[UUID, UUID], ArgumentAssessment] = {}
        if scripted_assessments is not None:
            for key, assessment in scripted_assessments.items():
                copied[key] = ArgumentAssessment.model_validate(assessment.model_dump())
        self._scripted_assessments = MappingProxyType(copied)

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> tuple[ArgumentAssessment, ...]:
        """Return validated deterministic assessments for all arguments in ``request``."""
        if not self._has_scripts:
            neutral = tuple(
                ArgumentAssessment(
                    argument_id=str(argument.argument_id),
                    relevance=0.5,
                    persuasiveness=0.0,
                    novel_evidence=False,
                    evidence_quality=0.5,
                    perceived_hostility=0.0,
                    explanation="Deterministic neutral assessment for prototype debate routing.",
                )
                for argument in request.peer_arguments
            )
            return validate_assessments_for_request(request, neutral)

        collected: list[ArgumentAssessment] = []
        recipient_id = request.profile.agent_id
        for argument in request.peer_arguments:
            scripted = self._scripted_assessments.get((recipient_id, argument.argument_id))
            if scripted is None:
                msg = (
                    f"no scripted assessment for recipient {recipient_id} "
                    f"and argument {argument.argument_id}"
                )
                raise MissingAssessmentError(msg)
            collected.append(ArgumentAssessment.model_validate(scripted.model_dump()))

        return validate_assessments_for_request(request, collected)


__all__ = [
    "ArgumentAssessmentProvider",
    "ArgumentAssessmentRequest",
    "AssessmentValidationError",
    "DuplicateAssessmentError",
    "FakeArgumentAssessmentProvider",
    "MissingAssessmentError",
    "UnexpectedAssessmentError",
    "validate_assessments_for_request",
]
