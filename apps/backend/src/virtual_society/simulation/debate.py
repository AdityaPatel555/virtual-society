"""Deterministic, bounded first sparse debate round without opinion evolution.

This module implements:
1. Materialisation of opening ``Argument`` records from independent ``InitialOpinion``s.
2. Deterministic sparse peer-argument selection (at most four arguments per recipient,
   combining relatively similar and contrasting initial stances with stable SHA-256
   tie-breaking).
3. Recipient-isolated assessment orchestration returning ordered results and deterministic
   in-memory ``SimulationEvent`` records without mutating any opinion or persisting data.
"""

import hashlib
from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_validator

from virtual_society.agents.schemas import AgentPersonality, AgentProfile
from virtual_society.gateway.debate import (
    ArgumentAssessmentProvider,
    ArgumentAssessmentRequest,
    validate_assessments_for_request,
)
from virtual_society.simulation.schemas import (
    Argument,
    ArgumentAssessment,
    InitialOpinion,
    Simulation,
    SimulationEvent,
    SimulationEventData,
    SimulationEventType,
)

_ARGUMENT_NAMESPACE = UUID("8f1c7a2e-4d5b-4a3e-9f1c-6a2b3c4d5e6f")
_EVENT_NAMESPACE = UUID("3b9f1c4d-7e2a-4c8b-a1d5-9e0f2a3b4c5d")
_MAX_SPARSE_ARGUMENTS = 4


class _DebateSchema(BaseModel):
    """Apply a closed, immutable validation policy to debate coordination records."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class DebateParticipant(_DebateSchema):
    """One participating agent's profile, personality, and independent initial opinion."""

    profile: AgentProfile
    personality: AgentPersonality
    initial_opinion: InitialOpinion

    @model_validator(mode="after")
    def profile_and_personality_must_match(self) -> "DebateParticipant":
        """Prevent pairing one agent's profile with another agent's personality."""
        if self.profile.agent_id != self.personality.agent_id:
            msg = "personality.agent_id must match profile.agent_id"
            raise ValueError(msg)
        return self


class SparseArgumentAssignment(_DebateSchema):
    """The ordered subset of peer arguments exposed to one recipient in a round."""

    recipient_agent_id: UUID
    debate_round: int = Field(ge=1, le=3)
    selected_arguments: tuple[Argument, ...] = Field(default_factory=tuple, max_length=4)
    similar_argument_ids: tuple[UUID, ...] = Field(default_factory=tuple, max_length=4)
    contrasting_argument_ids: tuple[UUID, ...] = Field(default_factory=tuple, max_length=4)


class RecipientArgumentAssessment(_DebateSchema):
    """One validated assessment paired with its recipient and evaluated peer argument."""

    recipient_agent_id: UUID
    debate_round: int = Field(ge=1, le=3)
    argument: Argument
    assessment: ArgumentAssessment


class DebateRoundResult(_DebateSchema):
    """Complete, inspectable output of one deterministic sparse debate round."""

    simulation_id: UUID
    debate_round: int = Field(ge=1, le=3)
    opening_arguments: tuple[Argument, ...]
    assignments: tuple[SparseArgumentAssignment, ...]
    assessments: tuple[RecipientArgumentAssessment, ...]
    events: tuple[SimulationEvent, ...]


class EmptyDebatePopulationError(ValueError):
    """Raised when a debate round is invoked with zero participants."""


class DuplicateDebateParticipantError(ValueError):
    """Raised when a debate round receives duplicate participant agent IDs."""


class InvalidDebateRoundError(ValueError):
    """Raised when the requested debate round is outside the configured round limit."""


class DebateTopicMismatchError(ValueError):
    """Raised when a participant's initial opinion belongs to another topic."""


class CrossSimulationArgumentError(ValueError):
    """Raised when arguments from another simulation or round are supplied to selection."""


def _deterministic_argument_id(
    simulation_id: UUID,
    debate_round: int,
    author_agent_id: UUID,
    argument_index: int,
) -> UUID:
    """Derive a stable UUIDv5 from scenario, round, author, and argument index."""
    return uuid5(
        _ARGUMENT_NAMESPACE,
        f"{simulation_id}:{debate_round}:{author_agent_id}:{argument_index}",
    )


def _deterministic_event_id(
    simulation_id: UUID,
    debate_round: int,
    sequence_number: int,
    event_type: SimulationEventType,
) -> UUID:
    """Derive a stable UUIDv5 for an in-memory debate event."""
    return uuid5(
        _EVENT_NAMESPACE,
        f"{simulation_id}:{debate_round}:{sequence_number}:{event_type.value}",
    )


def _stable_tie_breaker(rng_seed: int, recipient_id: UUID, item_id: UUID) -> str:
    """Compute a process-independent deterministic SHA-256 tie-break key."""
    payload = f"{rng_seed}:{recipient_id}:{item_id}".encode()
    return hashlib.sha256(payload).hexdigest()


def _validate_participants(
    simulation: Simulation,
    participants: Sequence[DebateParticipant],
    debate_round: int,
) -> None:
    """Validate population uniqueness, round bounds, and topic alignment."""
    if debate_round < 1 or debate_round > 3 or debate_round > simulation.config.debate_rounds:
        msg = (
            f"debate_round {debate_round} is invalid for configured debate_rounds="
            f"{simulation.config.debate_rounds}"
        )
        raise InvalidDebateRoundError(msg)
    if not participants:
        msg = "at least one participant is required to run a debate round"
        raise EmptyDebatePopulationError(msg)

    seen_ids: set[UUID] = set()
    for participant in participants:
        agent_id = participant.profile.agent_id
        if agent_id in seen_ids:
            msg = f"duplicate debate participant agent_id: {agent_id}"
            raise DuplicateDebateParticipantError(msg)
        seen_ids.add(agent_id)
        if participant.initial_opinion.topic_key != simulation.topic_key:
            msg = (
                f"participant {agent_id} initial opinion topic "
                f"'{participant.initial_opinion.topic_key}' does not match "
                f"simulation topic '{simulation.topic_key}'"
            )
            raise DebateTopicMismatchError(msg)


def materialize_opening_arguments(
    simulation: Simulation,
    participants: Sequence[DebateParticipant],
    *,
    debate_round: int = 1,
) -> tuple[Argument, ...]:
    """Convert each participant's independent initial arguments into ``Argument`` objects."""
    _validate_participants(simulation, participants, debate_round)

    materialised: list[Argument] = []
    for participant in participants:
        author_id = participant.profile.agent_id
        opinion = participant.initial_opinion
        for index, content in enumerate(opinion.arguments):
            materialised.append(
                Argument(
                    argument_id=_deterministic_argument_id(
                        simulation.simulation_id,
                        debate_round,
                        author_id,
                        index,
                    ),
                    simulation_id=simulation.simulation_id,
                    author_agent_id=author_id,
                    debate_round=debate_round,
                    content=content,
                    language=opinion.language,
                )
            )
    return tuple(materialised)


def _select_for_recipient(
    recipient: DebateParticipant,
    participants_by_id: dict[UUID, DebateParticipant],
    args_by_author: dict[UUID, list[Argument]],
    *,
    rng_seed: int,
    debate_round: int,
    max_arguments: int,
) -> SparseArgumentAssignment:
    """Select up to ``max_arguments`` peer arguments balancing similar and contrasting stances."""
    recipient_id = recipient.profile.agent_id
    recipient_stance = recipient.initial_opinion.stance

    eligible_authors = [
        author_id
        for author_id, author_args in args_by_author.items()
        if author_id != recipient_id and author_args
    ]
    if not eligible_authors:
        return SparseArgumentAssignment(
            recipient_agent_id=recipient_id,
            debate_round=debate_round,
        )

    # Order each peer author's arguments deterministically for this recipient and seed.
    ordered_author_args: dict[UUID, list[Argument]] = {
        author_id: sorted(
            args_by_author[author_id],
            key=lambda arg: (
                _stable_tie_breaker(rng_seed, recipient_id, arg.argument_id),
                str(arg.argument_id),
            ),
        )
        for author_id in eligible_authors
    }

    similar_ranked_authors = sorted(
        eligible_authors,
        key=lambda author_id: (
            round(abs(participants_by_id[author_id].initial_opinion.stance - recipient_stance), 12),
            _stable_tie_breaker(rng_seed, recipient_id, author_id),
            str(author_id),
        ),
    )
    contrasting_ranked_authors = sorted(
        eligible_authors,
        key=lambda author_id: (
            -round(
                abs(participants_by_id[author_id].initial_opinion.stance - recipient_stance), 12
            ),
            _stable_tie_breaker(rng_seed, recipient_id, author_id),
            str(author_id),
        ),
    )

    similar_quota = max_arguments // 2
    contrasting_quota = max_arguments - similar_quota

    selected_authors: list[UUID] = []
    similar_authors: list[UUID] = []
    contrasting_authors: list[UUID] = []

    for author_id in similar_ranked_authors:
        if len(similar_authors) >= similar_quota:
            break
        similar_authors.append(author_id)
        selected_authors.append(author_id)

    for author_id in contrasting_ranked_authors:
        if len(contrasting_authors) >= contrasting_quota:
            break
        if author_id in selected_authors:
            continue
        contrasting_authors.append(author_id)
        selected_authors.append(author_id)

    # Fallback Pass 1: if fewer authors appeared on one side, pick remaining distinct authors.
    for author_id in similar_ranked_authors:
        if len(selected_authors) >= max_arguments:
            break
        if author_id not in selected_authors:
            selected_authors.append(author_id)

    selected_args: list[Argument] = []
    selected_arg_ids: set[UUID] = set()
    similar_ids: list[UUID] = []
    contrasting_ids: list[UUID] = []

    for author_id in selected_authors:
        arg = ordered_author_args[author_id][0]
        selected_args.append(arg)
        selected_arg_ids.add(arg.argument_id)
        if author_id in similar_authors:
            similar_ids.append(arg.argument_id)
        elif author_id in contrasting_authors:
            contrasting_ids.append(arg.argument_id)

    # Fallback Pass 2: if fewer than ``max_arguments`` unique peer authors exist, fill remaining
    # slots using unused arguments from those authors without ever duplicating an argument ID.
    if len(selected_args) < max_arguments:
        added_in_round = True
        while len(selected_args) < max_arguments and added_in_round:
            added_in_round = False
            for author_id in selected_authors:
                if len(selected_args) >= max_arguments:
                    break
                for candidate in ordered_author_args[author_id]:
                    if candidate.argument_id not in selected_arg_ids:
                        selected_args.append(candidate)
                        selected_arg_ids.add(candidate.argument_id)
                        added_in_round = True
                        break

    return SparseArgumentAssignment(
        recipient_agent_id=recipient_id,
        debate_round=debate_round,
        selected_arguments=tuple(selected_args),
        similar_argument_ids=tuple(similar_ids),
        contrasting_argument_ids=tuple(contrasting_ids),
    )


def select_sparse_arguments(
    simulation: Simulation,
    participants: Sequence[DebateParticipant],
    arguments: Sequence[Argument],
    *,
    debate_round: int = 1,
    max_arguments_per_recipient: int = _MAX_SPARSE_ARGUMENTS,
) -> tuple[SparseArgumentAssignment, ...]:
    """Assign up to four deterministic, viewpoint-diverse peer arguments per recipient."""
    _validate_participants(simulation, participants, debate_round)
    if max_arguments_per_recipient < 1 or max_arguments_per_recipient > _MAX_SPARSE_ARGUMENTS:
        msg = f"max_arguments_per_recipient must be between 1 and {_MAX_SPARSE_ARGUMENTS}"
        raise ValueError(msg)

    participants_by_id = {p.profile.agent_id: p for p in participants}
    args_by_author: dict[UUID, list[Argument]] = {agent_id: [] for agent_id in participants_by_id}

    for argument in arguments:
        if argument.simulation_id != simulation.simulation_id:
            msg = (
                f"argument {argument.argument_id} belongs to simulation "
                f"{argument.simulation_id}, expected {simulation.simulation_id}"
            )
            raise CrossSimulationArgumentError(msg)
        if argument.debate_round != debate_round:
            msg = (
                f"argument {argument.argument_id} belongs to debate_round "
                f"{argument.debate_round}, expected {debate_round}"
            )
            raise CrossSimulationArgumentError(msg)
        if argument.author_agent_id not in args_by_author:
            msg = (
                f"argument {argument.argument_id} author {argument.author_agent_id} "
                "is not in population"
            )
            raise CrossSimulationArgumentError(msg)
        args_by_author[argument.author_agent_id].append(
            Argument.model_validate(argument.model_dump())
        )

    return tuple(
        _select_for_recipient(
            participant,
            participants_by_id,
            args_by_author,
            rng_seed=simulation.rng_seed,
            debate_round=debate_round,
            max_arguments=max_arguments_per_recipient,
        )
        for participant in participants
    )


class DebateRoundCoordinator:
    """Orchestrate one bounded sparse debate round with strict recipient isolation."""

    def __init__(
        self,
        provider: ArgumentAssessmentProvider,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._provider = provider
        self._clock = clock

    async def run_round(
        self,
        simulation: Simulation,
        participants: Sequence[DebateParticipant],
        *,
        debate_round: int = 1,
        max_arguments_per_recipient: int = _MAX_SPARSE_ARGUMENTS,
    ) -> DebateRoundResult:
        """Materialise opening arguments, select sparse exposures, and collect assessments."""
        opening_arguments = materialize_opening_arguments(
            simulation,
            participants,
            debate_round=debate_round,
        )
        assignments = select_sparse_arguments(
            simulation,
            participants,
            opening_arguments,
            debate_round=debate_round,
            max_arguments_per_recipient=max_arguments_per_recipient,
        )

        participants_by_id = {p.profile.agent_id: p for p in participants}
        occurred_at = self._clock() if self._clock is not None else simulation.updated_at

        events: list[SimulationEvent] = []
        sequence = 0

        def next_event(
            event_type: SimulationEventType,
            *,
            actor_agent_id: UUID | None = None,
            data: SimulationEventData | None = None,
        ) -> SimulationEvent:
            nonlocal sequence
            sequence += 1
            return SimulationEvent(
                event_id=_deterministic_event_id(
                    simulation.simulation_id,
                    debate_round,
                    sequence,
                    event_type,
                ),
                simulation_id=simulation.simulation_id,
                event_type=event_type,
                sequence_number=sequence,
                occurred_at=occurred_at,
                actor_agent_id=actor_agent_id,
                debate_round=debate_round,
                data=data or SimulationEventData(),
            )

        events.append(
            next_event(
                SimulationEventType.DEBATE_ROUND_STARTED,
                data=SimulationEventData(
                    message=f"Started sparse debate round {debate_round}.",
                    attributes={
                        "participant_count": len(participants),
                        "opening_argument_count": len(opening_arguments),
                    },
                ),
            )
        )

        for argument in opening_arguments:
            events.append(
                next_event(
                    SimulationEventType.ARGUMENT_CREATED,
                    actor_agent_id=argument.author_agent_id,
                    data=SimulationEventData(
                        message="Materialised opening argument from independent opinion.",
                        references=(str(argument.argument_id),),
                        attributes={"language": argument.language},
                    ),
                )
            )

        collected_assessments: list[RecipientArgumentAssessment] = []
        for assignment in assignments:
            if not assignment.selected_arguments:
                continue

            recipient = participants_by_id[assignment.recipient_agent_id]
            request = ArgumentAssessmentRequest(
                profile=AgentProfile.model_validate(recipient.profile.model_dump()),
                personality=recipient.personality,
                initial_opinion=InitialOpinion.model_validate(
                    recipient.initial_opinion.model_dump()
                ),
                topic_key=simulation.topic_key,
                question=simulation.question,
                debate_round=debate_round,
                peer_arguments=tuple(
                    Argument.model_validate(arg.model_dump())
                    for arg in assignment.selected_arguments
                ),
            )
            raw_assessments = await self._provider.assess_arguments(request)
            validated = validate_assessments_for_request(request, raw_assessments)

            for exposed_arg, assessment in zip(
                assignment.selected_arguments, validated, strict=True
            ):
                collected_assessments.append(
                    RecipientArgumentAssessment(
                        recipient_agent_id=recipient.profile.agent_id,
                        debate_round=debate_round,
                        argument=Argument.model_validate(exposed_arg.model_dump()),
                        assessment=assessment,
                    )
                )
                events.append(
                    next_event(
                        SimulationEventType.ARGUMENT_ASSESSED,
                        actor_agent_id=recipient.profile.agent_id,
                        data=SimulationEventData(
                            message="Evaluated exposed peer argument.",
                            references=(str(exposed_arg.argument_id),),
                            attributes={
                                "author_agent_id": str(exposed_arg.author_agent_id),
                                "relevance": assessment.relevance,
                                "persuasiveness": assessment.persuasiveness,
                            },
                        ),
                    )
                )

        events.append(
            next_event(
                SimulationEventType.DEBATE_ROUND_COMPLETED,
                data=SimulationEventData(
                    message=f"Completed sparse debate round {debate_round}.",
                    attributes={
                        "exposure_count": len(collected_assessments),
                        "assessment_count": len(collected_assessments),
                    },
                ),
            )
        )

        return DebateRoundResult(
            simulation_id=simulation.simulation_id,
            debate_round=debate_round,
            opening_arguments=opening_arguments,
            assignments=assignments,
            assessments=tuple(collected_assessments),
            events=tuple(events),
        )


__all__ = [
    "CrossSimulationArgumentError",
    "DebateParticipant",
    "DebateRoundCoordinator",
    "DebateRoundResult",
    "DebateTopicMismatchError",
    "DuplicateDebateParticipantError",
    "EmptyDebatePopulationError",
    "InvalidDebateRoundError",
    "RecipientArgumentAssessment",
    "SparseArgumentAssignment",
    "materialize_opening_arguments",
    "select_sparse_arguments",
]
