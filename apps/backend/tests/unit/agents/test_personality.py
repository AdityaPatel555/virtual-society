"""Validation tests for the standalone AgentPersonality contract."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from virtual_society.agents.schemas import AgentPersonality, AgentProfile, Opinion


def personality_payload() -> dict[str, object]:
    """Return a valid independently assigned personality snapshot payload."""
    return {
        "agent_id": uuid4(),
        "personality_version": 1,
        "openness": 0.7,
        "conscientiousness": 0.6,
        "extraversion": 0.4,
        "agreeableness": 0.65,
        "neuroticism": 0.35,
        "stubbornness": 0.5,
        "confidence_radius": 1.2,
        "reactance": 0.3,
        "evidence_threshold": 0.55,
        "epistemic_style": "empirical_evidence",
    }


def test_valid_personality_round_trip() -> None:
    """A complete snapshot serializes and revalidates without changing its values."""
    personality = AgentPersonality.model_validate(personality_payload())

    restored = AgentPersonality.model_validate_json(personality.model_dump_json())

    assert restored == personality
    assert restored.personality_version == 1
    assert restored.epistemic_style == "empirical_evidence"


@pytest.mark.parametrize(
    "epistemic_style",
    [
        "empirical_evidence",
        "lived_experience",
        "institutional_authority",
        "first_principles",
        "community_consensus",
    ],
)
def test_every_declared_epistemic_style_is_valid(epistemic_style: str) -> None:
    """The contract contains exactly the five design-document epistemic styles."""
    payload = personality_payload()
    payload["epistemic_style"] = epistemic_style

    assert AgentPersonality.model_validate(payload).epistemic_style == epistemic_style


@pytest.mark.parametrize(
    ("field_name", "lower", "upper"),
    [
        ("openness", 0.0, 1.0),
        ("conscientiousness", 0.0, 1.0),
        ("extraversion", 0.0, 1.0),
        ("agreeableness", 0.0, 1.0),
        ("neuroticism", 0.0, 1.0),
        ("stubbornness", 0.0, 1.0),
        ("confidence_radius", 0.0, 2.0),
        ("reactance", 0.0, 1.0),
        ("evidence_threshold", 0.0, 1.0),
    ],
)
def test_personality_accepts_lower_and_upper_bounds(
    field_name: str, lower: float, upper: float
) -> None:
    """Every numerical trait includes both endpoints of its documented interval."""
    for value in (lower, upper):
        payload = personality_payload()
        payload[field_name] = value

        assert getattr(AgentPersonality.model_validate(payload), field_name) == value


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("openness", -0.01),
        ("conscientiousness", 1.01),
        ("extraversion", -0.01),
        ("agreeableness", 1.01),
        ("neuroticism", -0.01),
        ("stubbornness", 1.01),
        ("confidence_radius", -0.01),
        ("confidence_radius", 2.01),
        ("reactance", -0.01),
        ("evidence_threshold", 1.01),
    ],
)
def test_personality_rejects_out_of_range_values(field_name: str, value: float) -> None:
    """No trait range can be silently widened at a boundary."""
    payload = personality_payload()
    payload[field_name] = value

    with pytest.raises(ValidationError):
        AgentPersonality.model_validate(payload)


def test_personality_rejects_invalid_style_extra_and_missing_fields() -> None:
    """The model remains a closed contract with complete required trait data."""
    invalid_style = personality_payload()
    invalid_style["epistemic_style"] = "intuition"
    unexpected_field = personality_payload()
    unexpected_field["occupation"] = "software engineer"
    missing_trait = personality_payload()
    del missing_trait["openness"]

    for payload in (invalid_style, unexpected_field, missing_trait):
        with pytest.raises(ValidationError):
            AgentPersonality.model_validate(payload)


def test_personality_is_frozen_and_revisions_use_new_versions() -> None:
    """A stable snapshot cannot be mutated; a later revision is a distinct version."""
    personality = AgentPersonality.model_validate(personality_payload())

    with pytest.raises(ValidationError):
        personality.stubbornness = 0.9

    revised_payload = personality.model_dump()
    revised_payload["personality_version"] = 2
    revised = AgentPersonality.model_validate(revised_payload)

    assert revised.personality_version == 2
    assert personality.personality_version == 1


def test_personality_stays_separate_from_profile_and_opinion_contracts() -> None:
    """Personality traits do not leak into identity or dynamic-opinion schemas."""
    personality_fields = set(AgentPersonality.model_fields)
    profile_fields = set(AgentProfile.model_fields)
    opinion_fields = set(Opinion.model_fields)

    assert "voice" not in personality_fields
    assert "stance" not in personality_fields
    assert "openness" not in profile_fields
    assert "epistemic_style" not in profile_fields
    assert "stubbornness" not in opinion_fields
    assert "confidence_radius" not in opinion_fields
