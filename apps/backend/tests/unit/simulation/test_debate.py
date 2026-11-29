"""Tests for Day-5 deterministic sparse debate round materialisation, selection, and isolation."""

import asyncio
import socket
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from pydantic import ValidationError

from tests.fixtures.agents import AGENT_FIXTURES, TEST_QUESTION, TEST_TOPIC_KEY, TEST_WORLD_ID
from tests.fixtures.scenarios import (
    TEST_SCENARIO_SEED,
    TEST_SIMULATION_ID,
    TEST_SIMULATION_SCENARIO,
)
from virtual_society.gateway.debate import (
    ArgumentAssessmentProvider,
    ArgumentAssessmentRequest,
    DuplicateAssessmentError,
    FakeArgumentAssessmentProvider,
    MissingAssessmentError,
    UnexpectedAssessmentError,
)
from virtual_society.simulation.debate import (
    CrossSimulationArgumentError,
    DebateParticipant,
    DebateRoundCoordinator,
    DebateTopicMismatchError,
    DuplicateDebateParticipantError,
    EmptyDebatePopulationError,
    InvalidDebateRoundError,
    materialize_opening_arguments,
    select_sparse_arguments,
)
from virtual_society.simulation.schemas import (
    Argument,
    ArgumentAssessment,
    InitialOpinion,
    Simulation,
    SimulationConfig,
    SimulationEventType,
)

_FIXED_CLOCK_TIME = datetime(2026, 11, 27, 10, 15, tzinfo=UTC)


def fixture_participants() -> tuple[DebateParticipant, ...]:
    """Build DebateParticipant records from the existing ten-agent fixture set."""
    return tuple(
        DebateParticipant(
            profile=fixture.profile,
            personality=fixture.personality,
            initial_opinion=fixture.initial_opinion,
        )
        for fixture in AGENT_FIXTURES
    )


def make_simulation(
    *,
    rng_seed: int = TEST_SCENARIO_SEED,
    debate_rounds: int = 1,
    participant_count: int = 10,
) -> Simulation:
    """Create a deterministic Simulation instance for debate tests."""
    base = TEST_SIMULATION_SCENARIO.simulation
    config = SimulationConfig(
        participant_count=participant_count,
        debate_rounds=debate_rounds,
        max_budget_usd=base.config.max_budget_usd,
        rng_seed=rng_seed,
        preserve_minority_views=True,
        environment_mode="private_lab_snapshot",
    )
    return base.model_copy(update={"config": config, "rng_seed": rng_seed})


class SpyAssessmentProvider:
    """Record every isolated request before delegating to an inner assessment provider."""

    def __init__(self, inner: ArgumentAssessmentProvider) -> None:
        self._inner = inner
        self.requests: list[ArgumentAssessmentRequest] = []

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> Sequence[ArgumentAssessment]:
        """Store the exact request received from the coordinator and delegate."""
        self.requests.append(request)
        return await self._inner.assess_arguments(request)


class MissingAssessmentRuntimeProvider:
    """Return one fewer assessment than requested to test coordinator validation."""

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> Sequence[ArgumentAssessment]:
        """Omit the final argument's assessment."""
        return tuple(
            ArgumentAssessment(
                argument_id=str(arg.argument_id),
                relevance=0.5,
                persuasiveness=0.0,
                novel_evidence=False,
                evidence_quality=0.5,
                perceived_hostility=0.0,
                explanation="Partial response.",
            )
            for arg in request.peer_arguments[:-1]
        )


class DuplicateAssessmentRuntimeProvider:
    """Duplicate the first assessment to test coordinator rejection."""

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> Sequence[ArgumentAssessment]:
        """Repeat the first argument assessment."""
        first = request.peer_arguments[0]
        item = ArgumentAssessment(
            argument_id=str(first.argument_id),
            relevance=0.5,
            persuasiveness=0.0,
            novel_evidence=False,
            evidence_quality=0.5,
            perceived_hostility=0.0,
            explanation="Duplicate response.",
        )
        return (item, item)


class UnexpectedAssessmentRuntimeProvider:
    """Return an assessment targeting an argument outside the request."""

    async def assess_arguments(
        self, request: ArgumentAssessmentRequest
    ) -> Sequence[ArgumentAssessment]:
        """Reference an unknown argument ID."""
        del request
        return (
            ArgumentAssessment(
                argument_id=str(uuid4()),
                relevance=0.5,
                persuasiveness=0.0,
                novel_evidence=False,
                evidence_quality=0.5,
                perceived_hostility=0.0,
                explanation="Unexpected argument ID.",
            ),
        )


def test_materialize_opening_arguments_uses_stable_ids_and_preserves_fixtures() -> None:
    """Opening arguments carry deterministic IDs, exact contents, and leave fixtures untouched."""
    simulation = make_simulation()
    participants = fixture_participants()
    before_fixtures = tuple(
        (
            f.profile.model_dump(),
            f.personality.model_dump(),
            f.initial_opinion.model_dump(),
        )
        for f in AGENT_FIXTURES
    )

    first = materialize_opening_arguments(simulation, participants, debate_round=1)
    second = materialize_opening_arguments(simulation, participants, debate_round=1)

    expected_count = sum(len(p.initial_opinion.arguments) for p in participants)
    assert len(first) == expected_count
    assert first == second
    assert len({arg.argument_id for arg in first}) == expected_count

    cursor = 0
    for participant in participants:
        for text in participant.initial_opinion.arguments:
            arg = first[cursor]
            assert arg.simulation_id == TEST_SIMULATION_ID
            assert arg.author_agent_id == participant.profile.agent_id
            assert arg.debate_round == 1
            assert arg.content == text
            assert arg.language == participant.initial_opinion.language
            cursor += 1

    after_fixtures = tuple(
        (
            f.profile.model_dump(),
            f.personality.model_dump(),
            f.initial_opinion.model_dump(),
        )
        for f in AGENT_FIXTURES
    )
    assert after_fixtures == before_fixtures


def test_sparse_selection_enforces_bounds_diversity_and_reproducibility() -> None:
    """Ten participants get 4 unique-author peer arguments each (40 total, not 90)."""
    simulation = make_simulation()
    participants = fixture_participants()
    opening_args = materialize_opening_arguments(simulation, participants)
    opening_by_id = {arg.argument_id: arg for arg in opening_args}

    assignments_a = select_sparse_arguments(simulation, participants, opening_args)
    assignments_b = select_sparse_arguments(simulation, participants, opening_args)

    assert assignments_a == assignments_b
    assert len(assignments_a) == 10
    total_exposures = sum(len(item.selected_arguments) for item in assignments_a)
    assert total_exposures == 40  # <= 40 vs 90 all-to-all

    for participant, assignment in zip(participants, assignments_a, strict=True):
        recipient_id = participant.profile.agent_id
        assert assignment.recipient_agent_id == recipient_id
        assert len(assignment.selected_arguments) == 4
        assert len({arg.argument_id for arg in assignment.selected_arguments}) == 4
        assert len({arg.author_agent_id for arg in assignment.selected_arguments}) == 4
        assert all(arg.author_agent_id != recipient_id for arg in assignment.selected_arguments)
        assert all(arg.argument_id in opening_by_id for arg in assignment.selected_arguments)
        assert len(assignment.similar_argument_ids) == 2
        assert len(assignment.contrasting_argument_ids) == 2


def test_sparse_selection_breaks_exact_stance_ties_differently_across_seeds() -> None:
    """Different RNG seeds can yield different selections when peer stance distances tie."""
    base_participants = fixture_participants()
    # Give 6 agents identical initial stances so distance ties exist across peers.
    tied_participants = tuple(
        DebateParticipant(
            profile=p.profile,
            personality=p.personality,
            initial_opinion=p.initial_opinion.model_copy(update={"stance": 0.25}),
        )
        for p in base_participants[:6]
    )

    sim_seed_1 = make_simulation(rng_seed=101, participant_count=6)
    sim_seed_2 = make_simulation(rng_seed=202, participant_count=6)

    args_1 = materialize_opening_arguments(sim_seed_1, tied_participants)
    args_2 = materialize_opening_arguments(sim_seed_2, tied_participants)

    assign_1 = select_sparse_arguments(sim_seed_1, tied_participants, args_1)
    assign_2 = select_sparse_arguments(sim_seed_2, tied_participants, args_2)

    authors_1 = [tuple(a.author_agent_id for a in item.selected_arguments) for item in assign_1]
    authors_2 = [tuple(a.author_agent_id for a in item.selected_arguments) for item in assign_2]
    assert authors_1 != authors_2


def test_sparse_selection_handles_small_population_fallbacks_without_duplicates() -> None:
    """When fewer than four unique peer authors exist, fallback fills without duplicating IDs."""
    participants = fixture_participants()[:2]  # 2 agents; peer has multiple opening arguments
    simulation = make_simulation(participant_count=2)
    opening_args = materialize_opening_arguments(simulation, participants)

    assignments = select_sparse_arguments(simulation, participants, opening_args)

    assert len(assignments) == 2
    for participant, assignment in zip(participants, assignments, strict=True):
        peer = [p for p in participants if p.profile.agent_id != participant.profile.agent_id][0]
        expected_cap = min(4, len(peer.initial_opinion.arguments))
        assert len(assignment.selected_arguments) == expected_cap
        assert len({arg.argument_id for arg in assignment.selected_arguments}) == expected_cap
        assert all(
            arg.author_agent_id == peer.profile.agent_id for arg in assignment.selected_arguments
        )

    # Single-argument-per-peer 2-agent case must NOT duplicate an argument to pad to 4.
    single_arg_participants = tuple(
        DebateParticipant(
            profile=p.profile,
            personality=p.personality,
            initial_opinion=p.initial_opinion.model_copy(
                update={"arguments": [p.initial_opinion.arguments[0]]}
            ),
        )
        for p in participants
    )
    single_args = materialize_opening_arguments(simulation, single_arg_participants)
    single_assignments = select_sparse_arguments(simulation, single_arg_participants, single_args)
    assert all(len(item.selected_arguments) == 1 for item in single_assignments)


def test_sparse_selection_rejects_cross_simulation_arguments() -> None:
    """Selection refuses arguments originating from another simulation or round."""
    simulation = make_simulation()
    participants = fixture_participants()
    opening_args = materialize_opening_arguments(simulation, participants)
    foreign_arg = opening_args[0].model_copy(update={"simulation_id": uuid4()})

    with pytest.raises(CrossSimulationArgumentError):
        select_sparse_arguments(simulation, participants, (*opening_args[1:], foreign_arg))


def test_context_isolation_enforced_structurally_and_verified_by_spy() -> None:
    """Provider receives one isolated recipient context and no peer profiles or unselected args."""
    simulation = make_simulation()
    participants = fixture_participants()
    spy = SpyAssessmentProvider(FakeArgumentAssessmentProvider())
    coordinator = DebateRoundCoordinator(spy, clock=lambda: _FIXED_CLOCK_TIME)

    result = asyncio.run(coordinator.run_round(simulation, participants))

    assert len(spy.requests) == 10
    expected_fields = {
        "profile",
        "personality",
        "initial_opinion",
        "topic_key",
        "question",
        "debate_round",
        "peer_arguments",
    }

    for participant, assignment, request in zip(
        participants, result.assignments, spy.requests, strict=True
    ):
        assert set(type(request).model_fields) == expected_fields
        assert request.profile == participant.profile
        assert request.profile is not participant.profile
        assert request.personality == participant.personality
        assert request.initial_opinion == participant.initial_opinion
        assert request.topic_key == TEST_TOPIC_KEY
        assert request.question == TEST_QUESTION
        assert request.debate_round == 1
        assert request.peer_arguments == assignment.selected_arguments
        assert all(
            arg.author_agent_id != request.profile.agent_id for arg in request.peer_arguments
        )
        assert not hasattr(request, "peer_profiles")
        assert not hasattr(request, "peer_personalities")
        assert not hasattr(request, "peer_opinions")
        assert not hasattr(request, "participants")
        assert not hasattr(request, "events")

    # Request schema itself rejects extra fields and self-authored arguments.
    first_req = spy.requests[0]
    with pytest.raises(ValidationError):
        ArgumentAssessmentRequest.model_validate({**first_req.model_dump(), "peer_profiles": []})

    self_arg = Argument(
        argument_id=uuid4(),
        simulation_id=TEST_SIMULATION_ID,
        author_agent_id=first_req.profile.agent_id,
        debate_round=1,
        content="Self argument must be blocked.",
        language="en",
    )
    with pytest.raises(ValidationError):
        ArgumentAssessmentRequest(
            profile=first_req.profile,
            personality=first_req.personality,
            initial_opinion=first_req.initial_opinion,
            topic_key=first_req.topic_key,
            question=first_req.question,
            debate_round=1,
            peer_arguments=(self_arg,),
        )


def test_fake_assessment_provider_is_deterministic_offline_and_validates_scripts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fake provider makes no network calls and rejects missing or mismatched scripts."""

    def fail_network(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("fake assessment provider must not perform network calls")

    monkeypatch.setattr(socket, "create_connection", fail_network)

    simulation = make_simulation()
    participants = fixture_participants()
    opening_args = materialize_opening_arguments(simulation, participants)
    assignments = select_sparse_arguments(simulation, participants, opening_args)

    recipient = participants[0]
    exposed = assignments[0].selected_arguments
    request = ArgumentAssessmentRequest(
        profile=recipient.profile,
        personality=recipient.personality,
        initial_opinion=recipient.initial_opinion,
        topic_key=TEST_TOPIC_KEY,
        question=TEST_QUESTION,
        debate_round=1,
        peer_arguments=exposed,
    )

    neutral_provider = FakeArgumentAssessmentProvider()
    first = asyncio.run(neutral_provider.assess_arguments(request))
    second = asyncio.run(neutral_provider.assess_arguments(request))
    assert first == second
    assert [item.argument_id for item in first] == [str(arg.argument_id) for arg in exposed]

    # Missing scripted entry raises MissingAssessmentError.
    incomplete_scripts = {
        (recipient.profile.agent_id, arg.argument_id): ArgumentAssessment(
            argument_id=str(arg.argument_id),
            relevance=0.7,
            persuasiveness=0.3,
            novel_evidence=False,
            evidence_quality=0.6,
            perceived_hostility=0.1,
            explanation="Scripted evaluation.",
        )
        for arg in exposed[:-1]
    }
    with pytest.raises(MissingAssessmentError):
        asyncio.run(FakeArgumentAssessmentProvider(incomplete_scripts).assess_arguments(request))

    # Scripted entry pointing at a wrong argument ID raises UnexpectedAssessmentError.
    mismatched_scripts = {
        (recipient.profile.agent_id, arg.argument_id): ArgumentAssessment(
            argument_id=str(uuid4()),
            relevance=0.7,
            persuasiveness=0.3,
            novel_evidence=False,
            evidence_quality=0.6,
            perceived_hostility=0.1,
            explanation="Mismatched argument ID.",
        )
        for arg in exposed
    }
    with pytest.raises(UnexpectedAssessmentError):
        asyncio.run(FakeArgumentAssessmentProvider(mismatched_scripts).assess_arguments(request))


@pytest.mark.parametrize(
    ("provider", "expected_error"),
    [
        (MissingAssessmentRuntimeProvider(), MissingAssessmentError),
        (DuplicateAssessmentRuntimeProvider(), DuplicateAssessmentError),
        (UnexpectedAssessmentRuntimeProvider(), UnexpectedAssessmentError),
    ],
)
def test_coordinator_rejects_incomplete_duplicate_or_unexpected_provider_outputs(
    provider: ArgumentAssessmentProvider,
    expected_error: type[Exception],
) -> None:
    """Coordinator enforces assessment completeness, uniqueness, and scope."""
    coordinator = DebateRoundCoordinator(provider, clock=lambda: _FIXED_CLOCK_TIME)

    with pytest.raises(expected_error):
        asyncio.run(coordinator.run_round(make_simulation(), fixture_participants()))


def test_coordinator_runs_reproducibly_emits_ordered_events_and_handles_edge_populations() -> None:
    """Full 10-agent round runs deterministically with ordered events and no opinion changes."""
    simulation = make_simulation()
    participants = fixture_participants()
    provider = FakeArgumentAssessmentProvider()
    coordinator = DebateRoundCoordinator(provider, clock=lambda: _FIXED_CLOCK_TIME)

    result_a = asyncio.run(coordinator.run_round(simulation, participants))
    result_b = asyncio.run(coordinator.run_round(simulation, participants))

    assert result_a == result_b
    assert len(result_a.assignments) == 10
    assert len(result_a.assessments) == 40
    assert [item.recipient_agent_id for item in result_a.assignments] == [
        p.profile.agent_id for p in participants
    ]

    # Verify deterministic sequence numbers, UTC timestamps, and event vocabulary.
    events = result_a.events
    assert events[0].event_type is SimulationEventType.DEBATE_ROUND_STARTED
    assert events[-1].event_type is SimulationEventType.DEBATE_ROUND_COMPLETED
    assert [e.sequence_number for e in events] == list(range(1, len(events) + 1))
    assert all(e.occurred_at == _FIXED_CLOCK_TIME and e.occurred_at.tzinfo is UTC for e in events)
    assert all(e.debate_round == 1 for e in events)

    # Insufficient 1-agent population has zero eligible peer arguments and zero provider calls.
    spy_single = SpyAssessmentProvider(provider)
    single_result = asyncio.run(
        DebateRoundCoordinator(spy_single, clock=lambda: _FIXED_CLOCK_TIME).run_round(
            make_simulation(participant_count=2),
            participants[:1],
        )
    )
    assert len(spy_single.requests) == 0
    assert len(single_result.assessments) == 0
    assert single_result.assignments[0].selected_arguments == ()

    # Error edge cases.
    with pytest.raises(EmptyDebatePopulationError):
        asyncio.run(coordinator.run_round(simulation, ()))
    with pytest.raises(DuplicateDebateParticipantError):
        asyncio.run(coordinator.run_round(simulation, (participants[0], participants[0])))
    with pytest.raises(InvalidDebateRoundError):
        asyncio.run(coordinator.run_round(make_simulation(debate_rounds=0), participants))
    wrong_topic = DebateParticipant(
        profile=participants[0].profile,
        personality=participants[0].personality,
        initial_opinion=participants[0].initial_opinion.model_copy(
            update={"topic_key": "wrong-topic"}
        ),
    )
    with pytest.raises(DebateTopicMismatchError):
        asyncio.run(coordinator.run_round(simulation, (wrong_topic, participants[1])))
    assert TEST_WORLD_ID == simulation.world_id
    assert timedelta(0) == simulation.updated_at - simulation.created_at
    assert (
        cast(InitialOpinion, participants[0].initial_opinion) == AGENT_FIXTURES[0].initial_opinion
    )
