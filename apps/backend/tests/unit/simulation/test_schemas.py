"""Validation tests for the simulation-domain contracts."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from virtual_society.simulation.schemas import (
    ArgumentAssessment,
    InitialOpinion,
    MinorityViewpoint,
    OpinionDistribution,
    OpinionOutcome,
    ReportDisagreement,
    ReportTheme,
    SimulationConfig,
    SimulationReport,
)


def initial_opinion_payload() -> dict[str, object]:
    """Return a valid initial opinion payload for use in tests."""
    return {
        "topic_key": "ai-in-education",
        "stance": 0.5,
        "certainty": 0.7,
        "position_summary": "AI can improve feedback if people keep accountable oversight.",
        "arguments": ["Feedback is more available.", "Teachers should retain final judgment."],
        "language": "en",
    }


def assessment_payload() -> dict[str, object]:
    """Return a valid argument assessment payload for use in tests."""
    return {
        "argument_id": "argument-001",
        "relevance": 0.8,
        "persuasiveness": 0.5,
        "novel_evidence": True,
        "evidence_quality": 0.75,
        "perceived_hostility": 0.1,
        "explanation": "It directly addresses classroom feedback and cites new evidence.",
    }


def valid_report() -> SimulationReport:
    """Build a complete report with nested structures and opaque provenance IDs."""
    config = SimulationConfig(
        participant_count=3,
        debate_rounds=1,
        max_budget_usd=0.1,
        rng_seed=20261127,
    )
    return SimulationReport(
        simulation_id=uuid4(),
        participant_count=3,
        config=config,
        initial_distribution=OpinionDistribution(stances=[-0.4, 0.1, 0.7]),
        final_distribution=OpinionDistribution(stances=[-0.2, 0.1, 0.6]),
        main_themes=[
            ReportTheme(
                title="Accountable use",
                summary="Participants valued AI assistance when teachers retain oversight.",
                provenance_references=["event-theme-1"],
            )
        ],
        disagreements=[
            ReportDisagreement(
                summary="Participants disagreed over how much automated feedback to trust.",
                competing_positions=["Use it as a draft.", "Require human review."],
                provenance_references=["argument-001", "argument-002"],
            )
        ],
        minority_viewpoints=[
            MinorityViewpoint(
                summary="One participant opposed classroom use until independent audits exist.",
                stance=-0.4,
                participant_count=1,
                provenance_references=["initial-opinion-1"],
            )
        ],
        opinion_outcomes=[
            OpinionOutcome(
                agent_id=uuid4(),
                initial_stance=-0.4,
                final_stance=-0.2,
                stance_changed=True,
                reason="The oversight proposal addressed the main concern.",
                provenance_references=["argument-001"],
            ),
            OpinionOutcome(
                agent_id=uuid4(),
                initial_stance=0.1,
                final_stance=0.1,
                stance_changed=False,
                reason="No argument changed the participant's uncertainty.",
            ),
        ],
        model_identifiers=["provider:model-version"],
        provenance_references=["snapshot-abc", "event-report-1"],
        limitations=["The output describes fictional AI personas, not human opinion."],
    )


@pytest.mark.parametrize("stance", [-1.01, 1.01])
def test_initial_opinion_rejects_out_of_range_stance(stance: float) -> None:
    """Initial stance stays inside the documented closed interval."""
    payload = initial_opinion_payload()
    payload["stance"] = stance

    with pytest.raises(ValidationError):
        InitialOpinion.model_validate(payload)


@pytest.mark.parametrize("certainty", [-0.01, 1.01])
def test_initial_opinion_rejects_out_of_range_certainty(certainty: float) -> None:
    """Initial certainty remains a probability."""
    payload = initial_opinion_payload()
    payload["certainty"] = certainty

    with pytest.raises(ValidationError):
        InitialOpinion.model_validate(payload)


def test_initial_opinion_enforces_argument_count_and_nonempty_text() -> None:
    """Independent opinions need one to four meaningful supporting arguments."""
    no_arguments = initial_opinion_payload()
    no_arguments["arguments"] = []
    too_many_arguments = initial_opinion_payload()
    too_many_arguments["arguments"] = ["one", "two", "three", "four", "five"]
    blank_language = initial_opinion_payload()
    blank_language["language"] = " "
    too_long_summary = initial_opinion_payload()
    too_long_summary["position_summary"] = "x" * 501

    for payload in (no_arguments, too_many_arguments, blank_language, too_long_summary):
        with pytest.raises(ValidationError):
            InitialOpinion.model_validate(payload)


@pytest.mark.parametrize(
    "field_name", ["relevance", "persuasiveness", "evidence_quality", "perceived_hostility"]
)
@pytest.mark.parametrize("value", [-0.01, 1.01])
def test_argument_assessment_rejects_out_of_range_probabilities(
    field_name: str, value: float
) -> None:
    """All evaluator score fields use the same closed probability interval."""
    payload = assessment_payload()
    payload[field_name] = value

    with pytest.raises(ValidationError):
        ArgumentAssessment.model_validate(payload)


def test_argument_assessment_rejects_whitespace_identifier_and_explanation() -> None:
    """Structured assessments retain meaningful IDs and explanations."""
    blank_id = assessment_payload()
    blank_id["argument_id"] = " "
    blank_explanation = assessment_payload()
    blank_explanation["explanation"] = " "
    too_long_explanation = assessment_payload()
    too_long_explanation["explanation"] = "x" * 501

    for payload in (blank_id, blank_explanation, too_long_explanation):
        with pytest.raises(ValidationError):
            ArgumentAssessment.model_validate(payload)


@pytest.mark.parametrize("participant_count", [2, 100])
@pytest.mark.parametrize("debate_rounds", [0, 3])
def test_simulation_config_accepts_documented_edge_values(
    participant_count: int, debate_rounds: int
) -> None:
    """The initial application caps include both endpoints."""
    config = SimulationConfig(
        participant_count=participant_count,
        debate_rounds=debate_rounds,
        max_budget_usd=5.0,
        rng_seed=42,
    )

    assert config.participant_count == participant_count
    assert config.debate_rounds == debate_rounds


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("participant_count", 1),
        ("participant_count", 101),
        ("debate_rounds", -1),
        ("debate_rounds", 4),
        ("max_budget_usd", 0.0),
        ("max_budget_usd", 5.01),
    ],
)
def test_simulation_config_rejects_values_outside_initial_limits(
    field_name: str, value: int | float
) -> None:
    """Phase-0 limits cannot be bypassed by input validation."""
    payload: dict[str, object] = {
        "participant_count": 10,
        "debate_rounds": 1,
        "max_budget_usd": 0.25,
        "rng_seed": 42,
    }
    payload[field_name] = value

    with pytest.raises(ValidationError):
        SimulationConfig.model_validate(payload)


def test_simulation_config_defaults_and_environment_validation() -> None:
    """The private-lab and minority-preservation defaults remain explicit."""
    config = SimulationConfig(
        participant_count=10,
        debate_rounds=1,
        max_budget_usd=0.25,
        rng_seed=42,
    )

    assert config.preserve_minority_views is True
    assert config.environment_mode == "private_lab_snapshot"
    with pytest.raises(ValidationError):
        SimulationConfig.model_validate(
            {
                "participant_count": 10,
                "debate_rounds": 1,
                "max_budget_usd": 0.25,
                "rng_seed": 42,
                "environment_mode": "arbitrary_world",
            }
        )


def test_report_supports_nested_structures_and_opaque_provenance() -> None:
    """A report can represent the requested inspectable output without a database."""
    report = valid_report()

    assert report.synthetic_data_disclosure is True
    assert report.provenance_references == ["snapshot-abc", "event-report-1"]
    assert report.opinion_outcomes[0].stance_changed is True
    assert report.opinion_outcomes[1].stance_changed is False


def test_report_rejects_false_synthetic_disclosure_and_count_mismatch() -> None:
    """Synthetic disclosure and distribution consistency are contract invariants."""
    payload = valid_report().model_dump()
    payload["synthetic_data_disclosure"] = False

    with pytest.raises(ValidationError):
        SimulationReport.model_validate(payload)

    mismatched = valid_report().model_dump()
    mismatched["participant_count"] = 2
    with pytest.raises(ValidationError):
        SimulationReport.model_validate(mismatched)


def test_opinion_outcome_change_flag_must_match_stances() -> None:
    """A report cannot label an unchanged stance as a change, or vice versa."""
    with pytest.raises(ValidationError):
        OpinionOutcome(
            agent_id=uuid4(),
            initial_stance=0.2,
            final_stance=0.2,
            stance_changed=True,
            reason="Inconsistent record.",
        )
