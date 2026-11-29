"""Validation tests for the agent-domain contracts."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from virtual_society.agents.schemas import AgentDecision, AgentProfile, Opinion, VoiceProfile


def voice_payload() -> dict[str, object]:
    """Return a valid voice profile payload for use in tests."""
    return {
        "formality": "conversational",
        "typical_reply_words": 80,
        "rhetorical_habits": ["uses concrete examples", "asks one clarifying question"],
        "voice_examples": ["Here is how I see it.", "The trade-off matters to me."],
    }


def agent_payload() -> dict[str, object]:
    """Return a valid agent profile payload for use in tests."""
    return {
        "agent_id": uuid4(),
        "world_id": uuid4(),
        "handle": "maya_engineer",
        "display_name": "Maya Singh",
        "native_language": "en",
        "timezone": "Asia/Kolkata",
        "occupation": "Software engineer",
        "expertise": ["software engineering"],
        "interests": ["education", "public technology"],
        "core_values": ["fairness"],
        "knowledge_gaps": ["healthcare policy"],
        "voice": voice_payload(),
        "profile_version": 1,
    }


def opinion_payload() -> dict[str, object]:
    """Return a valid current opinion payload for use in tests."""
    return {
        "agent_id": uuid4(),
        "world_id": uuid4(),
        "topic_key": "ai-in-education",
        "stance": 0.4,
        "anchor_stance": 0.25,
        "certainty": 0.6,
        "rationale": "AI can help with feedback when teachers retain oversight.",
        "last_updated_at": datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
        "profile_version": 1,
        "evidence_references": ["event-123"],
    }


def test_valid_voice_and_agent_profile_round_trip() -> None:
    """A nested profile serializes and validates without losing UUID data."""
    profile = AgentProfile.model_validate(agent_payload())

    restored = AgentProfile.model_validate_json(profile.model_dump_json())

    assert restored == profile
    assert restored.is_synthetic_ai is True
    assert restored.voice.formality == "conversational"


@pytest.mark.parametrize(
    "formality", ["casual", "conversational", "professional", "academic", "terse"]
)
def test_every_allowed_formality_is_valid(formality: str) -> None:
    """The public contract accepts exactly the documented voice formality values."""
    payload = voice_payload()
    payload["formality"] = formality

    assert VoiceProfile.model_validate(payload).formality == formality


def test_voice_rejects_invalid_formality_and_bounds() -> None:
    """Voice length and numeric limits must not silently widen."""
    unsupported_formality = voice_payload()
    unsupported_formality["formality"] = "playful"
    too_short = voice_payload()
    too_short["typical_reply_words"] = 9
    too_long = voice_payload()
    too_long["typical_reply_words"] = 161
    too_few_habits = voice_payload()
    too_few_habits["rhetorical_habits"] = ["one"]
    too_many_habits = voice_payload()
    too_many_habits["rhetorical_habits"] = ["one", "two", "three", "four", "five"]

    for payload in (
        unsupported_formality,
        too_short,
        too_long,
        too_few_habits,
        too_many_habits,
    ):
        with pytest.raises(ValidationError):
            VoiceProfile.model_validate(payload)


def test_voice_rejects_whitespace_only_list_items() -> None:
    """Style examples and habits are meaningful text, not empty placeholders."""
    payload = voice_payload()
    payload["voice_examples"] = ["A useful example.", "   "]

    with pytest.raises(ValidationError):
        VoiceProfile.model_validate(payload)


def test_agent_profile_rejects_false_synthetic_flag_invalid_uuid_and_missing_field() -> None:
    """The mandatory synthetic disclosure and stable identity are validated."""
    false_flag = agent_payload()
    false_flag["is_synthetic_ai"] = False
    invalid_id = agent_payload()
    invalid_id["agent_id"] = "not-a-uuid"
    missing_display_name = agent_payload()
    del missing_display_name["display_name"]

    for payload in (false_flag, invalid_id, missing_display_name):
        with pytest.raises(ValidationError):
            AgentProfile.model_validate(payload)


def test_agent_profile_applies_nested_voice_validation() -> None:
    """An invalid nested voice profile cannot bypass profile validation."""
    payload = agent_payload()
    payload["voice"] = {**voice_payload(), "typical_reply_words": 161}

    with pytest.raises(ValidationError):
        AgentProfile.model_validate(payload)


@pytest.mark.parametrize("stance", [-1.01, 1.01])
def test_opinion_rejects_out_of_range_stance(stance: float) -> None:
    """Current stance retains the invariant required by the update engine."""
    payload = opinion_payload()
    payload["stance"] = stance

    with pytest.raises(ValidationError):
        Opinion.model_validate(payload)


@pytest.mark.parametrize("certainty", [-0.01, 1.01])
def test_opinion_rejects_out_of_range_certainty(certainty: float) -> None:
    """Certainty remains a probability."""
    payload = opinion_payload()
    payload["certainty"] = certainty

    with pytest.raises(ValidationError):
        Opinion.model_validate(payload)


@pytest.mark.parametrize("anchor_stance", [-1.01, 1.01])
def test_opinion_rejects_out_of_range_anchor_stance(anchor_stance: float) -> None:
    """Long-term predisposition uses the same closed stance interval."""
    payload = opinion_payload()
    payload["anchor_stance"] = anchor_stance

    with pytest.raises(ValidationError):
        Opinion.model_validate(payload)


def test_opinion_requires_nonempty_text_and_an_aware_timestamp() -> None:
    """Rationales, topics, references, and timestamps retain useful provenance."""
    whitespace_topic = opinion_payload()
    whitespace_topic["topic_key"] = "   "
    naive_timestamp = opinion_payload()
    naive_timestamp["last_updated_at"] = datetime(2026, 11, 27, 8, 0)
    blank_reference = opinion_payload()
    blank_reference["evidence_references"] = [" "]

    for payload in (whitespace_topic, naive_timestamp, blank_reference):
        with pytest.raises(ValidationError):
            Opinion.model_validate(payload)


def test_opinion_normalizes_aware_timestamp_to_utc() -> None:
    """The domain record follows the design's UTC storage convention."""
    payload = opinion_payload()
    payload["last_updated_at"] = datetime(2026, 11, 27, 13, 30, tzinfo=UTC)

    opinion = Opinion.model_validate(payload)

    assert opinion.last_updated_at.tzinfo is UTC


def test_do_nothing_is_a_valid_constrained_decision() -> None:
    """A no-op is a first-class outcome and carries no implicit tool capability."""
    decision = AgentDecision(action="do_nothing", reason="No event needs a response.")

    assert decision.action == "do_nothing"
    assert decision.content is None
    assert decision.topic_keys == []


def test_decision_rejects_unsupported_actions_tools_and_blank_text() -> None:
    """The proposal format remains a small allow-list rather than a tool framework."""
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({"action": "run_shell", "reason": "Attempt a command."})
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({"action": "do_nothing", "reason": "Safe", "tool": "shell"})
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({"action": "create_post", "reason": "Post", "content": "   "})
    with pytest.raises(ValidationError):
        AgentDecision.model_validate(
            {
                "action": "create_post",
                "reason": "Post",
                "topic_keys": ["one", "two", "three", "four", "five", "six"],
            }
        )
