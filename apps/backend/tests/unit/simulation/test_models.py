"""Validation tests for the Day-3 simulation domain models and fixed scenario."""

import importlib
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

import tests.fixtures.scenarios as scenarios_module
from tests.fixtures.agents import AGENT_FIXTURES, TEST_QUESTION, TEST_TOPIC_KEY, TEST_WORLD_ID
from tests.fixtures.scenarios import (
    TEST_SCENARIO_ID,
    TEST_SCENARIO_SEED,
    TEST_SIMULATION_ID,
    TEST_SIMULATION_SCENARIO,
)
from virtual_society.agents.schemas import Opinion
from virtual_society.simulation.schemas import (
    Argument,
    InitialOpinion,
    OpinionHistory,
    ParticipantRole,
    Simulation,
    SimulationConfig,
    SimulationEvent,
    SimulationEventData,
    SimulationEventType,
    SimulationParticipant,
    SimulationStatus,
)

_TIMESTAMP = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


def valid_config(seed: int = 20261127) -> SimulationConfig:
    """Build a valid small-run configuration."""
    return SimulationConfig(
        participant_count=10,
        debate_rounds=1,
        max_budget_usd=0.1,
        rng_seed=seed,
    )


def valid_simulation(
    *,
    status: SimulationStatus = SimulationStatus.QUEUED,
    config: SimulationConfig | None = None,
    rng_seed: int = 20261127,
) -> Simulation:
    """Build a valid simulation with an explicit static timestamp."""
    return Simulation(
        simulation_id=uuid4(),
        world_id=uuid4(),
        topic_key="ai-in-introductory-programming",
        question="Should students use generative AI while learning introductory programming?",
        config=config or valid_config(rng_seed),
        rng_seed=rng_seed,
        status=status,
        created_at=_TIMESTAMP,
        updated_at=_TIMESTAMP,
    )


def valid_initial_opinion() -> InitialOpinion:
    """Build a valid independently formed initial opinion."""
    return InitialOpinion(
        topic_key="ai-in-introductory-programming",
        stance=0.2,
        certainty=0.6,
        position_summary=(
            "Bounded AI assistance can support learning with clear verification tasks."
        ),
        arguments=["Students should explain and test generated code."],
        language="en",
    )


def valid_final_opinion(
    agent_id: UUID, topic_key: str = "ai-in-introductory-programming"
) -> Opinion:
    """Build a current opinion suitable for a participant's final state."""
    return Opinion(
        agent_id=agent_id,
        world_id=uuid4(),
        topic_key=topic_key,
        stance=0.3,
        anchor_stance=0.1,
        certainty=0.65,
        rationale="Verification requirements address the main concern.",
        last_updated_at=_TIMESTAMP,
        profile_version=1,
    )


def valid_participant() -> SimulationParticipant:
    """Build a selected debate participant with an initial opinion."""
    return SimulationParticipant(
        simulation_id=uuid4(),
        agent_id=uuid4(),
        role=ParticipantRole.DEBATER,
        initial_opinion=valid_initial_opinion(),
    )


def valid_argument() -> Argument:
    """Build a valid contributed argument."""
    return Argument(
        argument_id=uuid4(),
        simulation_id=uuid4(),
        author_agent_id=uuid4(),
        debate_round=1,
        content="Require students to explain the implementation and test boundary cases.",
        language="en",
    )


def valid_event(
    *,
    event_type: SimulationEventType = SimulationEventType.SIMULATION_CREATED,
    actor_agent_id: UUID | None = None,
    debate_round: int | None = None,
) -> SimulationEvent:
    """Build a valid ordered event with bounded structured data."""
    return SimulationEvent(
        event_id=uuid4(),
        simulation_id=uuid4(),
        event_type=event_type,
        sequence_number=1,
        occurred_at=_TIMESTAMP,
        actor_agent_id=actor_agent_id,
        debate_round=debate_round,
        data=SimulationEventData(
            message="The event was recorded.",
            references=("argument-001",),
            attributes={"phase": "queued", "participant_count": 10},
        ),
    )


def valid_history(
    *,
    previous_stance: float = 0.1,
    new_stance: float = 0.3,
    stance_changed: bool = True,
    triggering_event_id: UUID | None = None,
    argument_references: tuple[UUID, ...] = (),
    include_default_event: bool = True,
) -> OpinionHistory:
    """Build an auditable opinion transition with valid provenance by default."""
    return OpinionHistory(
        opinion_history_id=uuid4(),
        simulation_id=uuid4(),
        agent_id=uuid4(),
        topic_key="ai-in-introductory-programming",
        previous_stance=previous_stance,
        new_stance=new_stance,
        previous_certainty=0.5,
        new_certainty=0.65,
        stance_changed=stance_changed,
        triggering_event_id=(
            triggering_event_id
            if triggering_event_id is not None
            else uuid4()
            if include_default_event
            else None
        ),
        argument_references=argument_references,
        explanation="A concrete verification proposal addressed the participant's concern.",
        recorded_at=_TIMESTAMP,
    )


def test_simulation_construction_and_seed_consistency() -> None:
    """A simulation makes its world, configuration, status, and reproducibility seed explicit."""
    simulation = valid_simulation()

    assert simulation.status is SimulationStatus.QUEUED
    assert simulation.rng_seed == simulation.config.rng_seed
    assert simulation.created_at.tzinfo is UTC

    with pytest.raises(ValidationError):
        valid_simulation(config=valid_config(3), rng_seed=4)


@pytest.mark.parametrize("status", list(SimulationStatus))
def test_simulation_accepts_every_lifecycle_status(status: SimulationStatus) -> None:
    """The documented lifecycle vocabulary remains stable and closed."""
    assert valid_simulation(status=status).status is status


def test_simulation_rejects_invalid_status_missing_required_data_and_bad_timestamps() -> None:
    """Lifecycle state, identity data, and chronology cannot be silently malformed."""
    invalid_status = valid_simulation().model_dump()
    invalid_status["status"] = "running"
    missing_question = valid_simulation().model_dump()
    del missing_question["question"]
    naive_timestamp = valid_simulation().model_dump()
    naive_timestamp["created_at"] = datetime(2026, 11, 27, 9, 0)
    backward_timestamp = valid_simulation().model_dump()
    backward_timestamp["updated_at"] = _TIMESTAMP - timedelta(seconds=1)

    for payload in (invalid_status, missing_question, naive_timestamp, backward_timestamp):
        with pytest.raises(ValidationError):
            Simulation.model_validate(payload)


@pytest.mark.parametrize("role", list(ParticipantRole))
def test_participant_accepts_declared_roles(role: ParticipantRole) -> None:
    """Debaters and observers remain separate participation modes."""
    participant = SimulationParticipant(
        simulation_id=uuid4(),
        agent_id=uuid4(),
        role=role,
        initial_opinion=valid_initial_opinion(),
    )

    assert participant.role is role


def test_participant_validates_identifiers_nested_opinions_and_optional_pod() -> None:
    """Participants retain scoped IDs while accepting an optional future debate-pod ID."""
    participant = valid_participant()
    pod_id = uuid4()
    with_pod = SimulationParticipant(
        simulation_id=participant.simulation_id,
        agent_id=participant.agent_id,
        role=participant.role,
        debate_pod_id=pod_id,
        initial_opinion=participant.initial_opinion,
    )
    invalid_identifier = participant.model_dump()
    invalid_identifier["agent_id"] = "not-a-uuid"
    invalid_nested_opinion = participant.model_dump()
    invalid_nested_opinion["initial_opinion"] = {
        **valid_initial_opinion().model_dump(),
        "stance": 1.1,
    }

    assert participant.debate_pod_id is None
    assert with_pod.debate_pod_id == pod_id
    for payload in (invalid_identifier, invalid_nested_opinion):
        with pytest.raises(ValidationError):
            SimulationParticipant.model_validate(payload)


def test_participant_final_opinion_must_match_agent_and_topic() -> None:
    """A participant cannot receive another agent's opinion or a different topic's result."""
    participant = valid_participant()
    with pytest.raises(ValidationError):
        SimulationParticipant(
            simulation_id=participant.simulation_id,
            agent_id=participant.agent_id,
            role=participant.role,
            initial_opinion=participant.initial_opinion,
            final_opinion=valid_final_opinion(uuid4()),
        )
    with pytest.raises(ValidationError):
        SimulationParticipant(
            simulation_id=participant.simulation_id,
            agent_id=participant.agent_id,
            role=participant.role,
            initial_opinion=participant.initial_opinion,
            final_opinion=valid_final_opinion(participant.agent_id, "another-topic"),
        )


def test_argument_accepts_references_and_rejects_invalid_values() -> None:
    """Arguments are attributed, bounded, and may reference other arguments without cycles."""
    argument = valid_argument()
    reference_id = uuid4()
    referenced = Argument(
        argument_id=argument.argument_id,
        simulation_id=argument.simulation_id,
        author_agent_id=argument.author_agent_id,
        debate_round=1,
        content=argument.content,
        language="en",
        referenced_argument_ids=(reference_id,),
    )
    invalid_id = argument.model_dump()
    invalid_id["argument_id"] = "not-a-uuid"
    invalid_round = argument.model_dump()
    invalid_round["debate_round"] = 0
    blank_content = argument.model_dump()
    blank_content["content"] = " "
    blank_language = argument.model_dump()
    blank_language["language"] = " "
    self_reference = argument.model_dump()
    self_reference["referenced_argument_ids"] = [argument.argument_id]

    assert referenced.referenced_argument_ids == (reference_id,)
    for payload in (invalid_id, invalid_round, blank_content, blank_language, self_reference):
        with pytest.raises(ValidationError):
            Argument.model_validate(payload)


@pytest.mark.parametrize("event_type", list(SimulationEventType))
def test_event_accepts_every_declared_type(event_type: SimulationEventType) -> None:
    """Every first-prototype event type can be represented by the common envelope."""
    assert valid_event(event_type=event_type).event_type is event_type


def test_event_rejects_invalid_type_sequence_timestamp_and_extra_fields() -> None:
    """Events retain a closed vocabulary, positive deterministic order, and UTC timestamps."""
    event = valid_event()
    invalid_type = event.model_dump()
    invalid_type["event_type"] = "agent.ran_shell"
    invalid_sequence = event.model_dump()
    invalid_sequence["sequence_number"] = 0
    naive_timestamp = event.model_dump()
    naive_timestamp["occurred_at"] = datetime(2026, 11, 27, 9, 0)
    unexpected_field = event.model_dump()
    unexpected_field["tool"] = "shell"

    for payload in (invalid_type, invalid_sequence, naive_timestamp, unexpected_field):
        with pytest.raises(ValidationError):
            SimulationEvent.model_validate(payload)


def test_event_accepts_optional_actor_and_round() -> None:
    """Actor and round fields are available only when an event needs them."""
    event = valid_event(
        event_type=SimulationEventType.ARGUMENT_CREATED,
        actor_agent_id=uuid4(),
        debate_round=1,
    )

    assert event.actor_agent_id is not None
    assert event.debate_round == 1
    assert event.data.attributes["participant_count"] == 10


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("previous_stance", -1.01),
        ("new_stance", 1.01),
        ("previous_certainty", -0.01),
        ("new_certainty", 1.01),
    ],
)
def test_opinion_history_rejects_out_of_range_stance_and_certainty(
    field_name: str, value: float
) -> None:
    """History retains the same numerical invariants as the current opinion contract."""
    payload = valid_history().model_dump()
    payload[field_name] = value

    with pytest.raises(ValidationError):
        OpinionHistory.model_validate(payload)


def test_opinion_history_records_explainable_changes_and_honest_no_changes() -> None:
    """Changed stances need provenance; an unchanged stance is never labelled changed."""
    argument_id = uuid4()
    changed = valid_history(argument_references=(argument_id,))
    unchanged = valid_history(
        previous_stance=0.2,
        new_stance=0.2,
        stance_changed=False,
        include_default_event=False,
    )

    assert changed.stance_changed is True
    assert changed.argument_references == (argument_id,)
    assert unchanged.stance_changed is False
    assert unchanged.triggering_event_id is None

    with pytest.raises(ValidationError):
        valid_history(previous_stance=0.2, new_stance=0.2, stance_changed=True)
    with pytest.raises(ValidationError):
        OpinionHistory(
            opinion_history_id=uuid4(),
            simulation_id=uuid4(),
            agent_id=uuid4(),
            topic_key="ai-in-introductory-programming",
            previous_stance=0.2,
            new_stance=0.3,
            previous_certainty=0.5,
            new_certainty=0.5,
            stance_changed=True,
            explanation="Unsupported change.",
            recorded_at=_TIMESTAMP,
        )


def test_opinion_history_requires_explanation_and_aware_timestamp() -> None:
    """Every audit record has a human-readable reason and an ordered UTC timestamp."""
    blank_explanation = valid_history().model_dump()
    blank_explanation["explanation"] = " "
    naive_timestamp = valid_history().model_dump()
    naive_timestamp["recorded_at"] = datetime(2026, 11, 27, 9, 0)

    for payload in (blank_explanation, naive_timestamp):
        with pytest.raises(ValidationError):
            OpinionHistory.model_validate(payload)


def test_fixed_scenario_reuses_all_ten_fixture_agents() -> None:
    """The reusable scenario describes the one agreed 10-agent private-lab test case."""
    scenario = TEST_SIMULATION_SCENARIO
    fixture_agent_ids = tuple(fixture.profile.agent_id for fixture in AGENT_FIXTURES)

    assert scenario.scenario_id == TEST_SCENARIO_ID
    assert scenario.simulation.simulation_id == TEST_SIMULATION_ID
    assert scenario.simulation.world_id == TEST_WORLD_ID
    assert scenario.simulation.topic_key == TEST_TOPIC_KEY
    assert scenario.simulation.question == TEST_QUESTION
    assert scenario.simulation.rng_seed == TEST_SCENARIO_SEED
    assert scenario.simulation.config.rng_seed == TEST_SCENARIO_SEED
    assert scenario.simulation.config.participant_count == 10
    assert scenario.simulation.config.debate_rounds == 1
    assert scenario.simulation.config.max_budget_usd == 0.10
    assert scenario.simulation.config.environment_mode == "private_lab_snapshot"
    assert scenario.participant_agent_ids == fixture_agent_ids
    assert len(scenario.participant_agent_ids) == 10
    assert all(
        fixture.profile.world_id == scenario.simulation.world_id for fixture in AGENT_FIXTURES
    )


def test_fixed_scenario_is_deterministic_and_provider_independent() -> None:
    """Reloading the fixture reconstructs the same static data without model-provider work."""
    before = (
        TEST_SIMULATION_SCENARIO.scenario_id,
        TEST_SIMULATION_SCENARIO.simulation.model_dump(),
        TEST_SIMULATION_SCENARIO.participant_agent_ids,
    )

    reloaded = importlib.reload(scenarios_module)
    after = (
        reloaded.TEST_SIMULATION_SCENARIO.scenario_id,
        reloaded.TEST_SIMULATION_SCENARIO.simulation.model_dump(),
        reloaded.TEST_SIMULATION_SCENARIO.participant_agent_ids,
    )

    assert after == before
