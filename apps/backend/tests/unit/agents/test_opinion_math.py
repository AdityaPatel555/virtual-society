"""Comprehensive unit tests for Day-6 deterministic opinion-update mathematics."""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from tests.fixtures.agents import AGENT_FIXTURES, TEST_TOPIC_KEY, TEST_WORLD_ID
from tests.fixtures.scenarios import TEST_SIMULATION_ID
from virtual_society.agents.opinion_math import (
    AgentOpinionMismatchError,
    AssessedPeerArgument,
    DuplicateAssessedArgumentError,
    NaiveTimestampError,
    OpinionUpdateConfig,
    SelfArgumentAssessmentError,
    apply_opinion_update,
    build_assessed_peer_arguments,
    compute_opinion_update,
)
from virtual_society.agents.schemas import AgentPersonality, Opinion
from virtual_society.gateway.debate import FakeArgumentAssessmentProvider
from virtual_society.simulation.debate import DebateParticipant, DebateRoundCoordinator
from virtual_society.simulation.schemas import ArgumentAssessment

_RECORDED_AT = datetime(2026, 11, 28, 8, 0, tzinfo=UTC)


def make_personality(
    agent_id: UUID | None = None,
    *,
    stubbornness: float = 0.4,
    confidence_radius: float = 1.5,
    evidence_threshold: float = 0.5,
) -> AgentPersonality:
    """Build a valid AgentPersonality fixture with explicit mathematical traits."""
    return AgentPersonality(
        agent_id=agent_id or uuid4(),
        personality_version=1,
        openness=0.65,
        conscientiousness=0.70,
        extraversion=0.50,
        agreeableness=0.60,
        neuroticism=0.35,
        stubbornness=stubbornness,
        confidence_radius=confidence_radius,
        reactance=0.30,
        evidence_threshold=evidence_threshold,
        epistemic_style="empirical_evidence",
    )


def make_opinion(
    agent_id: UUID,
    *,
    stance: float = 0.2,
    anchor_stance: float = 0.2,
    certainty: float = 0.5,
) -> Opinion:
    """Build an immutable Opinion record for testing opinion updates."""
    return Opinion(
        agent_id=agent_id,
        world_id=TEST_WORLD_ID,
        topic_key=TEST_TOPIC_KEY,
        stance=stance,
        anchor_stance=anchor_stance,
        certainty=certainty,
        rationale="Initial recorded position.",
        last_updated_at=_RECORDED_AT,
        profile_version=1,
        evidence_references=["seed-ref"],
    )


def make_assessed(
    *,
    peer_stance: float = 0.6,
    trust: float = 1.0,
    relevance: float = 0.9,
    persuasiveness: float = 0.8,
    novel_evidence: bool = True,
    evidence_quality: float = 0.85,
    perceived_hostility: float = 0.0,
    argument_id: UUID | None = None,
    author_agent_id: UUID | None = None,
) -> AssessedPeerArgument:
    """Build one validated AssessedPeerArgument with explicit evaluation scores."""
    arg_id = argument_id or uuid4()
    return AssessedPeerArgument(
        argument_id=arg_id,
        author_agent_id=author_agent_id or uuid4(),
        peer_stance=peer_stance,
        trust=trust,
        assessment=ArgumentAssessment(
            argument_id=str(arg_id),
            relevance=relevance,
            persuasiveness=persuasiveness,
            novel_evidence=novel_evidence,
            evidence_quality=evidence_quality,
            perceived_hostility=perceived_hostility,
            explanation="Structured test assessment.",
        ),
    )


def test_no_assessments_and_neutral_assessments_produce_no_change() -> None:
    """Empty input or zero-persuasiveness neutral assessments keep stance and certainty intact."""
    personality = make_personality()
    empty_res = compute_opinion_update(
        current_stance=0.25,
        anchor_stance=0.25,
        certainty=0.6,
        personality=personality,
        assessed_arguments=(),
    )
    neutral = make_assessed(
        peer_stance=-0.8,
        relevance=0.5,
        persuasiveness=0.0,
        novel_evidence=False,
        evidence_quality=0.5,
        perceived_hostility=0.0,
    )
    neutral_res = compute_opinion_update(
        current_stance=0.25,
        anchor_stance=0.25,
        certainty=0.6,
        personality=personality,
        assessed_arguments=(neutral,),
    )

    for res in (empty_res, neutral_res):
        assert res.new_stance == 0.25
        assert res.stance_delta == 0.0
        assert res.stance_changed is False
        assert res.new_certainty == 0.6
        assert res.certainty_delta == 0.0
        assert res.total_weight == 0.0
        assert res.contributing_argument_ids == ()


def test_highly_persuasive_supporting_argument_increases_certainty_without_changing_stance() -> (
    None
):
    """Corroborating high-quality evidence strengthens certainty even when stance holds steady."""
    personality = make_personality(stubbornness=0.5, confidence_radius=1.5, evidence_threshold=0.5)
    supporting = make_assessed(
        peer_stance=0.4,
        relevance=0.95,
        persuasiveness=0.9,
        novel_evidence=True,
        evidence_quality=0.9,
    )

    res = compute_opinion_update(
        current_stance=0.4,
        anchor_stance=0.4,
        certainty=0.5,
        personality=personality,
        assessed_arguments=(supporting,),
    )

    assert res.new_stance == 0.4
    assert res.stance_changed is False
    assert res.new_certainty > 0.5
    assert len(res.contributing_argument_ids) == 1


def test_highly_persuasive_opposing_argument_moves_receptive_agent_within_max_delta() -> None:
    """A receptive agent shifts toward persuasive opposing evidence within the per-round cap."""
    personality = make_personality(stubbornness=0.2, confidence_radius=1.8, evidence_threshold=0.4)
    opposing = make_assessed(
        peer_stance=-0.7,
        relevance=0.95,
        persuasiveness=0.9,
        novel_evidence=True,
        evidence_quality=0.9,
    )
    config = OpinionUpdateConfig(max_delta=0.12)

    res = compute_opinion_update(
        current_stance=0.4,
        anchor_stance=0.4,
        certainty=0.7,
        personality=personality,
        assessed_arguments=(opposing,),
        config=config,
    )

    assert res.stance_changed is True
    assert res.new_stance < 0.4
    assert abs(res.stance_delta) <= 0.12 + 1e-12
    assert res.new_certainty < 0.7


def test_irrelevant_and_poor_quality_evidence_have_zero_persuasive_weight() -> None:
    """Zero relevance or sub-threshold poor-quality evidence cannot alter stance or certainty."""
    personality = make_personality(evidence_threshold=0.6)
    irrelevant = make_assessed(
        peer_stance=-0.5, relevance=0.0, persuasiveness=1.0, evidence_quality=1.0
    )
    poor_evidence = make_assessed(
        peer_stance=-0.5, relevance=1.0, persuasiveness=1.0, evidence_quality=0.2
    )
    zero_quality = make_assessed(
        peer_stance=-0.5, relevance=1.0, persuasiveness=1.0, evidence_quality=0.0
    )

    res = compute_opinion_update(
        current_stance=0.3,
        anchor_stance=0.3,
        certainty=0.65,
        personality=make_personality(evidence_threshold=0.0),
        assessed_arguments=(irrelevant, zero_quality),
    )
    res_threshold = compute_opinion_update(
        current_stance=0.3,
        anchor_stance=0.3,
        certainty=0.65,
        personality=personality,
        assessed_arguments=(poor_evidence,),
    )

    assert res.stance_changed is False
    assert res.new_certainty == 0.65
    assert res_threshold.stance_changed is False
    assert res_threshold.total_weight == 0.0


def test_high_hostility_from_untrusted_source_never_increases_persuasion() -> None:
    """Hostile claims from an untrusted source get zero weight and cannot move stance."""
    personality = make_personality(stubbornness=0.1, confidence_radius=2.0, evidence_threshold=0.2)
    baseline_peer = make_assessed(peer_stance=0.3, trust=0.8, persuasiveness=0.8)
    calm_trusted = make_assessed(
        peer_stance=-0.6, trust=0.8, persuasiveness=0.8, perceived_hostility=0.0
    )
    hostile_trusted = make_assessed(
        peer_stance=-0.6, trust=0.8, persuasiveness=0.8, perceived_hostility=1.0
    )
    hostile_untrusted = make_assessed(
        peer_stance=-0.6, trust=0.0, persuasiveness=1.0, perceived_hostility=1.0
    )
    config = OpinionUpdateConfig(max_delta=0.8)

    res_calm = compute_opinion_update(
        current_stance=0.3,
        anchor_stance=0.3,
        certainty=0.5,
        personality=personality,
        assessed_arguments=(calm_trusted, baseline_peer),
        config=config,
    )
    res_hostile = compute_opinion_update(
        current_stance=0.3,
        anchor_stance=0.3,
        certainty=0.5,
        personality=personality,
        assessed_arguments=(hostile_trusted, baseline_peer),
        config=config,
    )
    res_untrusted = compute_opinion_update(
        current_stance=0.3,
        anchor_stance=0.3,
        certainty=0.5,
        personality=personality,
        assessed_arguments=(hostile_untrusted,),
    )

    assert res_hostile.argument_weights[0].weight < res_calm.argument_weights[0].weight
    assert abs(res_hostile.stance_delta) < abs(res_calm.stance_delta)
    assert res_untrusted.total_weight == 0.0
    assert res_untrusted.stance_changed is False


def test_min_and_max_stubbornness_differentiate_movement_and_resistance() -> None:
    """High stubbornness moves less than low stubbornness; stubbornness=1.0 holds anchor."""
    low_stubborn = make_personality(stubbornness=0.0, confidence_radius=2.0, evidence_threshold=0.2)
    high_stubborn = make_personality(
        stubbornness=0.85, confidence_radius=2.0, evidence_threshold=0.2
    )
    max_stubborn = make_personality(stubbornness=1.0, confidence_radius=2.0, evidence_threshold=0.2)
    arg = make_assessed(peer_stance=-0.8, persuasiveness=0.9, evidence_quality=0.9)

    res_low = compute_opinion_update(
        current_stance=0.4,
        anchor_stance=0.4,
        certainty=0.6,
        personality=low_stubborn,
        assessed_arguments=(arg,),
        config=OpinionUpdateConfig(max_delta=0.5),
    )
    res_high = compute_opinion_update(
        current_stance=0.4,
        anchor_stance=0.4,
        certainty=0.6,
        personality=high_stubborn,
        assessed_arguments=(arg,),
        config=OpinionUpdateConfig(max_delta=0.5),
    )
    res_max = compute_opinion_update(
        current_stance=0.4,
        anchor_stance=0.4,
        certainty=0.6,
        personality=max_stubborn,
        assessed_arguments=(arg,),
    )

    assert abs(res_high.stance_delta) < abs(res_low.stance_delta)
    assert res_max.new_stance == 0.4
    assert res_max.stance_changed is False


def test_confidence_radius_boundaries_handle_zero_exact_edge_and_wide_range() -> None:
    """Zero radius rejects non-identical stances cleanly; arguments at or past epsilon get 0."""
    zero_radius = make_personality(confidence_radius=0.0, evidence_threshold=0.2)
    exact_match = make_assessed(peer_stance=0.2, persuasiveness=0.8, evidence_quality=0.8)
    slightly_off = make_assessed(peer_stance=0.25, persuasiveness=0.8, evidence_quality=0.8)

    res_zero_off = compute_opinion_update(
        current_stance=0.2,
        anchor_stance=0.2,
        certainty=0.5,
        personality=zero_radius,
        assessed_arguments=(slightly_off,),
    )
    res_zero_exact = compute_opinion_update(
        current_stance=0.2,
        anchor_stance=0.2,
        certainty=0.5,
        personality=zero_radius,
        assessed_arguments=(exact_match,),
    )
    assert res_zero_off.total_weight == 0.0
    assert res_zero_exact.total_weight > 0.0

    # At exact boundary abs(peer_stance - current_stance) == confidence_radius -> weight is 0.
    edge_personality = make_personality(confidence_radius=0.5, evidence_threshold=0.2)
    at_edge = make_assessed(peer_stance=0.7, persuasiveness=0.9, evidence_quality=0.9)
    res_edge = compute_opinion_update(
        current_stance=0.2,
        anchor_stance=0.2,
        certainty=0.5,
        personality=edge_personality,
        assessed_arguments=(at_edge,),
    )
    assert res_edge.total_weight == 0.0


def test_stance_and_certainty_clamp_at_both_extremes() -> None:
    """Stance never leaves [-1.0, 1.0] and certainty never leaves [0.0, 1.0]."""
    personality = make_personality(stubbornness=0.0, confidence_radius=2.0, evidence_threshold=0.1)
    push_high = make_assessed(peer_stance=1.0, persuasiveness=1.0, evidence_quality=1.0)
    push_low = make_assessed(peer_stance=-1.0, persuasiveness=1.0, evidence_quality=1.0)
    config = OpinionUpdateConfig(max_delta=0.5, max_certainty_delta=0.5)

    res_top = compute_opinion_update(
        current_stance=0.95,
        anchor_stance=1.0,
        certainty=0.95,
        personality=personality,
        assessed_arguments=(push_high,),
        config=config,
    )
    res_bottom = compute_opinion_update(
        current_stance=-0.95,
        anchor_stance=-1.0,
        certainty=0.01,
        personality=personality,
        assessed_arguments=(
            make_assessed(peer_stance=0.9, persuasiveness=1.0, evidence_quality=1.0),
        ),
        config=config,
    )
    res_low_clamp = compute_opinion_update(
        current_stance=-0.95,
        anchor_stance=-1.0,
        certainty=0.5,
        personality=personality,
        assessed_arguments=(push_low,),
        config=config,
    )

    assert res_top.new_stance <= 1.0
    assert res_top.new_certainty == 1.0
    assert res_bottom.new_certainty == 0.0
    assert res_low_clamp.new_stance >= -1.0


def test_invalid_and_mismatched_provenance_are_rejected() -> None:
    """Duplicate IDs, self-arguments, mismatched IDs, and naive timestamps raise explicitly."""
    agent_id = uuid4()
    personality = make_personality(agent_id=agent_id)
    opinion = make_opinion(agent_id)

    arg_id = uuid4()
    with pytest.raises(ValidationError):
        AssessedPeerArgument(
            argument_id=arg_id,
            author_agent_id=uuid4(),
            peer_stance=0.5,
            assessment=ArgumentAssessment(
                argument_id=str(uuid4()),
                relevance=0.5,
                persuasiveness=0.5,
                novel_evidence=False,
                evidence_quality=0.5,
                perceived_hostility=0.0,
                explanation="Mismatched ID.",
            ),
        )

    dup = make_assessed(argument_id=arg_id)
    with pytest.raises(DuplicateAssessedArgumentError):
        compute_opinion_update(
            current_stance=0.2,
            anchor_stance=0.2,
            certainty=0.5,
            personality=personality,
            assessed_arguments=(dup, dup),
        )

    self_arg = make_assessed(author_agent_id=agent_id)
    with pytest.raises(SelfArgumentAssessmentError):
        compute_opinion_update(
            current_stance=0.2,
            anchor_stance=0.2,
            certainty=0.5,
            personality=personality,
            assessed_arguments=(self_arg,),
        )

    with pytest.raises(AgentOpinionMismatchError):
        apply_opinion_update(
            simulation_id=TEST_SIMULATION_ID,
            previous_opinion=make_opinion(uuid4()),
            personality=personality,
            assessed_arguments=(),
            recorded_at=_RECORDED_AT,
        )

    with pytest.raises(NaiveTimestampError):
        apply_opinion_update(
            simulation_id=TEST_SIMULATION_ID,
            previous_opinion=opinion,
            personality=personality,
            assessed_arguments=(),
            recorded_at=datetime(2026, 11, 28, 8, 0),
        )


def test_apply_opinion_update_is_deterministic_preserves_originals_and_builds_history() -> None:
    """Repeated runs match bit-for-bit, preserve source objects, and emit valid OpinionHistory."""
    fixture = AGENT_FIXTURES[3]
    personality = fixture.personality
    original_opinion = make_opinion(
        fixture.profile.agent_id,
        stance=fixture.initial_opinion.stance,
        anchor_stance=fixture.initial_opinion.stance,
        certainty=fixture.initial_opinion.certainty,
    )
    original_snapshot = original_opinion.model_dump()

    arg_a = make_assessed(peer_stance=0.65, persuasiveness=0.85, evidence_quality=0.8)
    arg_b = make_assessed(peer_stance=0.50, persuasiveness=0.70, evidence_quality=0.75)
    offset_tz = timezone(timedelta(hours=5, minutes=30))
    aware_time = datetime(2026, 11, 28, 13, 30, tzinfo=offset_tz)

    result_1 = apply_opinion_update(
        simulation_id=TEST_SIMULATION_ID,
        previous_opinion=original_opinion,
        personality=personality,
        assessed_arguments=(arg_a, arg_b),
        recorded_at=aware_time,
    )
    result_2 = apply_opinion_update(
        simulation_id=TEST_SIMULATION_ID,
        previous_opinion=original_opinion,
        personality=personality,
        assessed_arguments=(arg_a, arg_b),
        recorded_at=aware_time,
    )

    assert result_1 == result_2
    assert original_opinion.model_dump() == original_snapshot
    assert result_1.updated_opinion is not original_opinion
    assert result_1.history.previous_stance == original_opinion.stance
    assert result_1.history.new_stance == result_1.updated_opinion.stance
    assert result_1.history.stance_changed is True
    assert result_1.history.argument_references == (arg_a.argument_id, arg_b.argument_id)
    assert result_1.history.recorded_at.tzinfo is UTC


def test_day5_debate_round_bridges_cleanly_to_day6_with_neutral_fake_assessments() -> None:
    """Day-5 neutral fake assessments map cleanly into Day-6 without mutating fixtures."""
    import asyncio

    participants = tuple(
        DebateParticipant(
            profile=f.profile,
            personality=f.personality,
            initial_opinion=f.initial_opinion,
        )
        for f in AGENT_FIXTURES
    )
    from tests.fixtures.scenarios import TEST_SIMULATION_SCENARIO

    round_result = asyncio.run(
        DebateRoundCoordinator(
            FakeArgumentAssessmentProvider(),
            clock=lambda: _RECORDED_AT,
        ).run_round(TEST_SIMULATION_SCENARIO.simulation, participants)
    )
    peer_stances = {f.profile.agent_id: f.initial_opinion.stance for f in AGENT_FIXTURES}
    first_fixture = AGENT_FIXTURES[0]
    first_assessments = tuple(
        a
        for a in round_result.assessments
        if a.recipient_agent_id == first_fixture.profile.agent_id
    )
    bridged = build_assessed_peer_arguments(first_assessments, peer_stances=peer_stances)
    opinion = make_opinion(
        first_fixture.profile.agent_id,
        stance=first_fixture.initial_opinion.stance,
        anchor_stance=first_fixture.initial_opinion.stance,
        certainty=first_fixture.initial_opinion.certainty,
    )
    updated = apply_opinion_update(
        simulation_id=TEST_SIMULATION_ID,
        previous_opinion=opinion,
        personality=first_fixture.personality,
        assessed_arguments=bridged,
        recorded_at=_RECORDED_AT,
    )
    assert updated.history.stance_changed is False
    assert updated.updated_opinion.stance == opinion.stance
