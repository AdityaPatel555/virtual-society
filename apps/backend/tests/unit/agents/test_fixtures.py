"""Validation and quality checks for the first 10 fictional agent fixtures."""

import importlib
import re
from dataclasses import FrozenInstanceError
from zoneinfo import available_timezones

import pytest

import tests.fixtures.agents as agents_module
from tests.fixtures.agents import (
    AGENT_FIXTURES,
    TEST_QUESTION,
    TEST_TOPIC_KEY,
    TEST_WORLD_ID,
    AgentFixture,
)
from virtual_society.agents.schemas import AgentProfile
from virtual_society.simulation.schemas import InitialOpinion

_EXPECTED_AGENT_DIRECTION: dict[str, str] = {
    "maya_builds": "positive",
    "hlindqvist_cs": "negative",
    "tessa_k_ops": "negative",
    "devon_sophomore": "uncertain",
    "amara_a11y": "positive",
    "kenji_oss": "positive",
    "nadia_edresearch": "positive",
    "carlos_mendez": "positive",
    "priya_recruits": "negative",
    "hannah_qa_lead": "positive",
}


def _word_tokens(text: str) -> set[str]:
    """Extract normalized lowercase alphanumeric tokens for near-duplicate checks."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard_similarity(left: str, right: str) -> float:
    """Compute token-level Jaccard similarity between two short texts."""
    left_tokens = _word_tokens(left)
    right_tokens = _word_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def test_exactly_ten_immutable_fixtures_exist() -> None:
    """The initial prototype population contains exactly ten immutable paired fixtures."""
    assert isinstance(AGENT_FIXTURES, tuple)
    assert len(AGENT_FIXTURES) == 10
    assert all(isinstance(fixture, AgentFixture) for fixture in AGENT_FIXTURES)

    first_fixture = AGENT_FIXTURES[0]
    with pytest.raises(FrozenInstanceError):
        first_fixture.profile = first_fixture.profile  # type: ignore[misc]


def test_all_profiles_and_opinions_validate_against_authoritative_schemas() -> None:
    """Every profile and initial opinion passes clean Pydantic round-trip validation."""
    system_timezones = available_timezones()

    for fixture in AGENT_FIXTURES:
        validated_profile = AgentProfile.model_validate(fixture.profile.model_dump())
        validated_opinion = InitialOpinion.model_validate(fixture.initial_opinion.model_dump())

        assert validated_profile == fixture.profile
        assert validated_opinion == fixture.initial_opinion
        assert re.fullmatch(r"[A-Za-z_]+/[A-Za-z_]+", fixture.profile.timezone) is not None
        if system_timezones:
            assert fixture.profile.timezone in system_timezones


def test_synthetic_flag_shared_world_and_unique_identities() -> None:
    """All ten agents are synthetic, share the test world, and have unique IDs/handles."""
    assert all(fixture.profile.is_synthetic_ai is True for fixture in AGENT_FIXTURES)
    assert {fixture.profile.world_id for fixture in AGENT_FIXTURES} == {TEST_WORLD_ID}

    agent_ids = [fixture.profile.agent_id for fixture in AGENT_FIXTURES]
    handles = [fixture.profile.handle.lower() for fixture in AGENT_FIXTURES]
    display_names = [fixture.profile.display_name.lower() for fixture in AGENT_FIXTURES]
    occupations = [fixture.profile.occupation.lower() for fixture in AGENT_FIXTURES]

    assert len(set(agent_ids)) == 10
    assert TEST_WORLD_ID not in agent_ids
    assert len(set(handles)) == 10
    assert len(set(display_names)) == 10
    assert len(set(occupations)) == 10


def test_profiles_have_non_empty_attributes_and_distinct_voices() -> None:
    """Profiles populate expertise, interests, values, gaps, and distinct voices."""
    formalities = {fixture.profile.voice.formality for fixture in AGENT_FIXTURES}
    reply_word_counts = {fixture.profile.voice.typical_reply_words for fixture in AGENT_FIXTURES}
    serialized_voices = {fixture.profile.voice.model_dump_json() for fixture in AGENT_FIXTURES}

    all_habits: list[str] = []
    all_voice_examples: list[str] = []

    for fixture in AGENT_FIXTURES:
        profile = fixture.profile
        assert len(profile.expertise) >= 1
        assert len(profile.interests) >= 1
        assert len(profile.core_values) >= 1
        assert len(profile.knowledge_gaps) >= 1
        assert profile.profile_version >= 1
        all_habits.extend(habit.lower() for habit in profile.voice.rhetorical_habits)
        all_voice_examples.extend(example.lower() for example in profile.voice.voice_examples)

    assert formalities == {"casual", "conversational", "professional", "academic", "terse"}
    assert len(reply_word_counts) == 10
    assert len(serialized_voices) == 10
    assert len(set(all_habits)) == len(all_habits)
    assert len(set(all_voice_examples)) == len(all_voice_examples)


def test_initial_opinions_share_topic_and_stay_within_bounds() -> None:
    """All ten initial opinions use the same English topic prompt and valid numeric ranges."""
    assert TEST_TOPIC_KEY == "ai-in-introductory-programming"
    assert (
        TEST_QUESTION
        == "Should universities allow students to use generative AI tools while learning "
        "introductory programming?"
    )

    for fixture in AGENT_FIXTURES:
        opinion = fixture.initial_opinion
        assert opinion.topic_key == TEST_TOPIC_KEY
        assert opinion.language == "en"
        assert -1.0 <= opinion.stance <= 1.0
        assert 0.0 <= opinion.certainty <= 1.0
        assert 1 <= len(opinion.arguments) <= 4


def test_initial_stances_span_genuinely_diverse_positions() -> None:
    """The population includes supportive, conditional, uncertain, and opposing stances."""
    stances = [fixture.initial_opinion.stance for fixture in AGENT_FIXTURES]
    certainties = [fixture.initial_opinion.certainty for fixture in AGENT_FIXTURES]

    assert any(stance >= 0.7 for stance in stances)
    assert any(0.3 <= stance < 0.7 for stance in stances)
    assert any(0.1 <= stance < 0.3 for stance in stances)
    assert any(abs(stance) < 0.15 for stance in stances)
    assert any(-0.7 < stance <= -0.3 for stance in stances)
    assert any(stance <= -0.7 for stance in stances)

    assert max(stances) - min(stances) >= 1.5
    assert len(set(stances)) == 10
    assert max(certainties) - min(certainties) >= 0.4


def test_profiles_and_opinions_are_paired_and_independent() -> None:
    """Each agent is paired with its intended stance band and shows no cross-agent reply."""
    all_handles = [fixture.profile.handle for fixture in AGENT_FIXTURES]
    all_names = [fixture.profile.display_name for fixture in AGENT_FIXTURES]

    paired_handles = [fixture.profile.handle for fixture in AGENT_FIXTURES]
    assert set(paired_handles) == set(_EXPECTED_AGENT_DIRECTION)

    for fixture in AGENT_FIXTURES:
        handle = fixture.profile.handle
        stance = fixture.initial_opinion.stance
        expected_direction = _EXPECTED_AGENT_DIRECTION[handle]

        if expected_direction == "positive":
            assert stance > 0.1
        elif expected_direction == "negative":
            assert stance < -0.3
        else:
            assert abs(stance) < 0.15
            assert fixture.initial_opinion.certainty < 0.45

        combined_opinion_text = " ".join(
            [fixture.initial_opinion.position_summary, *fixture.initial_opinion.arguments]
        ).lower()
        for other_handle, other_name in zip(all_handles, all_names, strict=True):
            if other_handle == handle:
                continue
            assert other_handle.lower() not in combined_opinion_text
            assert other_name.lower() not in combined_opinion_text


def test_no_duplicate_or_near_duplicate_summaries_arguments_or_voice_examples() -> None:
    """Summaries, arguments, and voice examples remain meaningfully distinct across agents."""
    summaries = [fixture.initial_opinion.position_summary for fixture in AGENT_FIXTURES]
    all_arguments = [arg for fixture in AGENT_FIXTURES for arg in fixture.initial_opinion.arguments]
    all_voice_examples = [
        example for fixture in AGENT_FIXTURES for example in fixture.profile.voice.voice_examples
    ]

    assert len({summary.lower() for summary in summaries}) == 10
    assert len({arg.lower() for arg in all_arguments}) == len(all_arguments)

    for idx, left in enumerate(summaries):
        for right in summaries[idx + 1 :]:
            assert _jaccard_similarity(left, right) < 0.45

    for idx, left in enumerate(all_arguments):
        for right in all_arguments[idx + 1 :]:
            assert _jaccard_similarity(left, right) < 0.45

    for idx, left in enumerate(all_voice_examples):
        for right in all_voice_examples[idx + 1 :]:
            assert _jaccard_similarity(left, right) < 0.45


def test_repeated_imports_produce_identical_deterministic_fixtures() -> None:
    """Reloading the fixture module preserves exact deterministic UUIDs, profiles, and views."""
    snapshot_before = (
        TEST_WORLD_ID,
        TEST_TOPIC_KEY,
        TEST_QUESTION,
        tuple(
            (
                fixture.profile.model_dump(),
                fixture.initial_opinion.model_dump(),
            )
            for fixture in AGENT_FIXTURES
        ),
    )

    reloaded = importlib.reload(agents_module)
    snapshot_after = (
        reloaded.TEST_WORLD_ID,
        reloaded.TEST_TOPIC_KEY,
        reloaded.TEST_QUESTION,
        tuple(
            (
                fixture.profile.model_dump(),
                fixture.initial_opinion.model_dump(),
            )
            for fixture in reloaded.AGENT_FIXTURES
        ),
    )

    assert snapshot_after == snapshot_before
