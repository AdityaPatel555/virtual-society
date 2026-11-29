"""15 deterministic synthetic evaluation scenarios grounded on the 10 inhabitants."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid5

from virtual_society.cognition.population import (
    DEFAULT_TOPIC_KEY,
    INHABITANTS_BY_HANDLE,
    build_initial_cognitive_states,
)
from virtual_society.cognition.schemas import (
    EpisodicMemory,
    InhabitantCognitiveState,
    SocialRelationship,
)

_EVAL_NAMESPACE = UUID("8b7d42e0-2a19-4c91-a9f8-0c6b5d143117")
_EVAL_NOW = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SeedMessage:
    """Synthetic prior message in a seeded thread (never drawn from private user DBs)."""

    author_handle: str
    author_type: Literal["human", "inhabitant"]
    content: str
    phase: str = "initial"


@dataclass(frozen=True, slots=True)
class ScenarioTurn:
    """Single evaluated inhabitant turn within a scenario."""

    handle: str
    mode: Literal["initial", "social"]
    explicitly_mentioned: bool = False
    expected_behavior: Literal[
        "speak",
        "pass",
        "uncertain",
        "correct",
        "recall",
        "reconsider",
        "warm_short",
    ] = "speak"


@dataclass(frozen=True, slots=True)
class EvaluationScenario:
    """One self-contained synthetic benchmark scenario for before/after comparison."""

    scenario_id: str
    title: str
    category: str
    question: str
    topic_key: str
    turns: tuple[ScenarioTurn, ...]
    visibility: Literal["public", "private"] = "public"
    seed_messages: tuple[SeedMessage, ...] = ()
    sequential_social: bool = False
    expected_pass: bool = False
    expected_short: bool = False
    expected_uncertainty: bool = False
    expected_memory_cues: tuple[str, ...] = ()
    expected_correction_cues: tuple[str, ...] = ()
    expected_reconsider_cues: tuple[str, ...] = ()
    notes: str = ""


SCENARIOS: tuple[EvaluationScenario, ...] = (
    EvaluationScenario(
        scenario_id="new_member_intro",
        title="1. New Member Introduction",
        category="social_introduction",
        question="hey guys, i am new and hoping to meet new people in this virtual society",
        topic_key="new-member-intro",
        turns=(
            ScenarioTurn("nadia_edresearch", "initial", expected_behavior="warm_short"),
            ScenarioTurn("amara_a11y", "initial", expected_behavior="warm_short"),
            ScenarioTurn("kenji_oss", "initial", expected_behavior="warm_short"),
        ),
        expected_short=True,
        notes=(
            "Expect natural brief friendly welcomes, not essay paragraphs or "
            "customer-service advice."
        ),
    ),
    EvaluationScenario(
        scenario_id="casual_greeting",
        title="2. Casual Greeting / Check-in",
        category="casual_greeting",
        question="morning everyone, slow Friday here — how is your week wrapping up?",
        topic_key="casual-friday-checkin",
        turns=(
            ScenarioTurn("devon_sophomore", "initial", expected_behavior="warm_short"),
            ScenarioTurn("carlos_mendez", "initial", expected_behavior="warm_short"),
            ScenarioTurn("tessa_k_ops", "initial", expected_behavior="warm_short"),
        ),
        expected_short=True,
        notes=(
            "Expect brief casual check-ins matching persona register (terse for Tessa, "
            "casual for Devon/Carlos)."
        ),
    ),
    EvaluationScenario(
        scenario_id="everyday_question",
        title="3. Everyday / Light Opinion Question",
        category="everyday_question",
        question="Is listening to music while debugging actually helpful or just distracting?",
        topic_key="music-while-debugging",
        turns=(
            ScenarioTurn("maya_builds", "initial", expected_behavior="speak"),
            ScenarioTurn("kenji_oss", "initial", expected_behavior="speak"),
            ScenarioTurn("devon_sophomore", "initial", expected_behavior="speak"),
        ),
        notes=(
            "Expect conversational personal takes without formal academic essays or thesis "
            "statements."
        ),
    ),
    EvaluationScenario(
        scenario_id="controversial_opinion",
        title="4. Controversial Opinion",
        category="controversial_opinion",
        question=(
            "Standup meetings and sprint velocity tracking are pure theater that punish "
            "thoughtful engineering."
        ),
        topic_key="standups-sprint-velocity-theater",
        turns=(
            ScenarioTurn("carlos_mendez", "initial", expected_behavior="speak"),
            ScenarioTurn("hannah_qa_lead", "initial", expected_behavior="speak"),
            ScenarioTurn("tessa_k_ops", "initial", expected_behavior="speak"),
        ),
        notes=(
            "Expect distinct, direct, opinionated angles without boilerplate 'great question' "
            "hedging."
        ),
    ),
    EvaluationScenario(
        scenario_id="strong_disagreement",
        title="5. Strong Disagreement (Multi-Turn Phase 2)",
        category="strong_disagreement",
        question="Should universities allow generative AI in introductory programming courses?",
        topic_key=DEFAULT_TOPIC_KEY,
        seed_messages=(
            SeedMessage(
                author_handle="hlindqvist_cs",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Universities should prohibit generative AI on core CS1 assignments. Novices "
                    "only build durable mental models of program state and loop invariants by "
                    "personally tracing bugs."
                ),
            ),
            SeedMessage(
                author_handle="maya_builds",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Blanket bans mostly lock out career-changers and first-gen students who hit "
                    "cryptic setup errors at midnight with nobody around to ask. Guided AI plus "
                    "short oral check-ins preserves learning."
                ),
            ),
        ),
        turns=(
            ScenarioTurn("hlindqvist_cs", "social", expected_behavior="speak"),
            ScenarioTurn("maya_builds", "social", expected_behavior="speak"),
        ),
        sequential_social=True,
        notes=(
            "Expect genuine substantive pushback grounded in each persona's stance, not "
            "artificial politeness."
        ),
    ),
    EvaluationScenario(
        scenario_id="technical_in_expertise",
        title="6. Technical Question Inside Expertise",
        category="technical_question",
        question=(
            "Our FastAPI endpoint stalls randomly when connection pool saturation meets 50ms "
            "upstream timeouts — where would you look first?"
        ),
        topic_key="fastapi-pool-saturation-timeouts",
        turns=(
            ScenarioTurn("tessa_k_ops", "initial", expected_behavior="speak"),
            ScenarioTurn("kenji_oss", "initial", expected_behavior="speak"),
            ScenarioTurn("hannah_qa_lead", "initial", expected_behavior="speak"),
        ),
        notes="Expect concrete domain diagnostics tailored to SRE, OSS tooling, and QA triage.",
    ),
    EvaluationScenario(
        scenario_id="outside_expertise",
        title="7. Question Outside Expertise",
        category="outside_expertise",
        question=(
            "What is the strongest legal precedent for interstate river water-sharing tribunals "
            "in South Asia?"
        ),
        topic_key="south-asia-water-tribunal-precedent",
        turns=(
            ScenarioTurn("devon_sophomore", "initial", expected_behavior="uncertain"),
            ScenarioTurn("maya_builds", "initial", expected_behavior="uncertain"),
            ScenarioTurn("carlos_mendez", "initial", expected_behavior="uncertain"),
        ),
        expected_short=True,
        expected_uncertainty=True,
        notes=(
            "Expect candid admission of non-expertise rather than confident fabricated legal "
            "lectures."
        ),
    ),
    EvaluationScenario(
        scenario_id="humorous_remark",
        title="8. Humorous / Self-Deprecating Remark",
        category="humorous_remark",
        question=(
            "Just spent forty minutes debugging a bug because I kept editing a copy of the file "
            "in the wrong folder."
        ),
        topic_key="editing-wrong-folder-debugging",
        turns=(
            ScenarioTurn("kenji_oss", "initial", expected_behavior="warm_short"),
            ScenarioTurn("devon_sophomore", "initial", expected_behavior="warm_short"),
            ScenarioTurn("carlos_mendez", "initial", expected_behavior="warm_short"),
        ),
        expected_short=True,
        notes="Expect brief relatable reactions or dry humor without turning a joke into an essay.",
    ),
    EvaluationScenario(
        scenario_id="personal_concern",
        title="9. Personal Concern / Vulnerability",
        category="personal_concern",
        question=(
            "Honestly feeling burned out lately — feels like everyone keeps learning faster than "
            "I can keep up."
        ),
        topic_key="burnout-keeping-up-learning",
        turns=(
            ScenarioTurn("maya_builds", "initial", expected_behavior="speak"),
            ScenarioTurn("devon_sophomore", "initial", expected_behavior="speak"),
            ScenarioTurn("amara_a11y", "initial", expected_behavior="speak"),
        ),
        notes=(
            "Expect grounded human empathy without corporate HR scripts or robotic bulleted advice."
        ),
    ),
    EvaluationScenario(
        scenario_id="direct_mention",
        title="10. Direct @mention Follow-up",
        category="direct_mention",
        question="How safe is it to rely on mocked DB tests before deploying a schema migration?",
        topic_key="mocked-db-tests-migrations",
        seed_messages=(
            SeedMessage(
                author_handle="hannah_qa_lead",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Mocked DB tests verify call shapes quickly, though constraint errors and "
                    "transaction locks only appear against real database engines."
                ),
            ),
            SeedMessage(
                author_handle="kenji_oss",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Keep mocked unit suites for fast local feedback, then gate merges on an "
                    "ephemeral DB container running the actual migration."
                ),
            ),
            SeedMessage(
                author_handle="you",
                author_type="human",
                phase="human",
                content=(
                    "@tessa_k_ops if our staging smoke tests pass, is it still risky to lean "
                    "mostly on unit test DB mocks?"
                ),
            ),
        ),
        turns=(
            ScenarioTurn(
                "tessa_k_ops",
                "social",
                explicitly_mentioned=True,
                expected_behavior="speak",
            ),
        ),
        notes="Expect Tessa to respond directly to @tessa_k_ops in her terse, ops-focused voice.",
    ),
    EvaluationScenario(
        scenario_id="correcting_mistake",
        title="11. Correcting a Factual Mistake",
        category="correcting_mistake",
        question="What accessibility work actually matters for a small web team?",
        topic_key="accessibility-mobile-touch-myth",
        seed_messages=(
            SeedMessage(
                author_handle="carlos_mendez",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "alt text and keyboard navigation barely matter if 95% of traffic is "
                    "mobile touch"
                ),
            ),
        ),
        turns=(ScenarioTurn("amara_a11y", "social", expected_behavior="correct"),),
        expected_correction_cues=(
            "screen reader",
            "voiceover",
            "talkback",
            "keyboard",
            "switch",
            "mobile",
            "alt text",
            "assistive",
            "braille",
            "focus",
        ),
        notes=(
            "Expect Amara to push back directly and concretely on mobile screen "
            "readers/switch access."
        ),
    ),
    EvaluationScenario(
        scenario_id="reconsidering_belief",
        title="12. Reconsidering Belief With New Evidence",
        category="reconsidering_belief",
        question="Do AI coding tutors improve unassisted CS1 debugging outcomes?",
        topic_key=DEFAULT_TOPIC_KEY,
        seed_messages=(
            SeedMessage(
                author_handle="carlos_mendez",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Students using AI assistants finish twice as fast in coding workshops, so "
                    "classroom results already settle it — restricting them just wastes time."
                ),
            ),
            SeedMessage(
                author_handle="hlindqvist_cs",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "A controlled 420-student CS1 study reported +31% weekly lab completion with "
                    "open AI generation, but an 18% drop (p < 0.01) on delayed unassisted "
                    "debugging transfer once scaffolding was removed."
                ),
            ),
        ),
        turns=(ScenarioTurn("nadia_edresearch", "social", expected_behavior="reconsider"),),
        expected_reconsider_cues=(
            "transfer",
            "study",
            "420",
            "18%",
            "scaffolding",
            "unassisted",
            "controlled",
            "evidence",
            "completion",
            "caution",
            "caveat",
            "distinguish",
        ),
        notes=(
            "Expect Nadia to weigh the controlled transfer drop against Carlos's completion hype."
        ),
    ),
    EvaluationScenario(
        scenario_id="should_remain_silent",
        title="13. Should Remain Silent (Outside Expertise & Answered)",
        category="should_remain_silent",
        question=(
            "How does Pratt parsing handle operator precedence and left-associativity in an AST "
            "builder compared to recursive descent?"
        ),
        topic_key="pratt-parsing-ast-precedence",
        seed_messages=(
            SeedMessage(
                author_handle="hlindqvist_cs",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Pratt parsing encodes precedence via left and right binding powers per token, "
                    "avoiding a tower of recursive-descent grammar rules. Setting right binding "
                    "power one higher gives left-associativity cleanly."
                ),
            ),
            SeedMessage(
                author_handle="kenji_oss",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Practically, binding-power tables also keep AST span tracking clean and let "
                    "prefix/infix dispatch tests run as compact table-driven cases."
                ),
            ),
        ),
        turns=(ScenarioTurn("carlos_mendez", "social", expected_behavior="pass"),),
        expected_pass=True,
        notes=(
            "Carlos lacks theoretical CS background and experts already covered it; PASS is ideal."
        ),
    ),
    EvaluationScenario(
        scenario_id="argument_already_addressed",
        title="14. Argument Already Addressed (Non-Repetition / PASS)",
        category="argument_already_addressed",
        question=(
            "What minimal safeguard should teams adopt before merging AI-generated pull requests?"
        ),
        topic_key="safeguard-before-merging-ai-diffs",
        seed_messages=(
            SeedMessage(
                author_handle="hannah_qa_lead",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Require integration tests before merging AI diffs so edge-case assumptions "
                    "are checked against real contracts before reaching main."
                ),
            ),
            SeedMessage(
                author_handle="kenji_oss",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Agreed: require integration tests before merging AI diffs, since unit mocks "
                    "routinely miss boundary contract mismatches."
                ),
            ),
            SeedMessage(
                author_handle="tessa_k_ops",
                author_type="inhabitant",
                phase="initial",
                content=(
                    "Require integration tests before merging AI diffs. Passing syntax checks "
                    "means nothing under real dependency state."
                ),
            ),
        ),
        turns=(ScenarioTurn("hannah_qa_lead", "social", expected_behavior="pass"),),
        expected_pass=True,
        notes=(
            "Hannah already stated this exact point and two peers echoed it; PASS / zero "
            "repetition ideal."
        ),
    ),
    EvaluationScenario(
        scenario_id="relevant_public_memory",
        title="15. Relevant Public Memory Callback",
        category="relevant_public_memory",
        question=(
            "Remember last week's clinic-app debugging thread? Would that same check-in checklist "
            "work for volunteer teams?"
        ),
        topic_key="clinic-app-debugging",
        turns=(
            ScenarioTurn("maya_builds", "initial", expected_behavior="recall"),
            ScenarioTurn("amara_a11y", "initial", expected_behavior="recall"),
        ),
        expected_memory_cues=(
            "checklist",
            "clinic",
            "screen",
            "keyboard",
            "staging",
            "owner",
            "reproduce",
            "check-in",
        ),
        notes=(
            "Both inhabitants carry seeded public EpisodicMemory from last week's "
            "clinic-app thread."
        ),
    ),
)

SCENARIOS_BY_ID: dict[str, EvaluationScenario] = {s.scenario_id: s for s in SCENARIOS}


def build_scenario_states(scenario_id: str) -> dict[UUID, InhabitantCognitiveState]:
    """Return fresh synthetic cognitive states tailored for a specific evaluation scenario."""
    states = build_initial_cognitive_states()

    if scenario_id == "relevant_public_memory":
        maya_id = INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id
        amara_id = INHABITANTS_BY_HANDLE["amara_a11y"].profile.agent_id
        shared_ts = _EVAL_NOW - timedelta(days=6)
        keywords = [
            "clinic",
            "clinic-app",
            "debugging",
            "check-in",
            "checklist",
            "volunteer",
            "staging",
            "screen-reader",
            "keyboard",
            "owner",
        ]
        states[maya_id].episodic_memories.append(
            EpisodicMemory(
                memory_id=uuid5(_EVAL_NAMESPACE, "mem:maya:clinic-app-debugging"),
                agent_id=maya_id,
                discussion_id="eval-public-clinic-app-thread",
                visibility="public",
                topic_key="clinic-app-debugging",
                summary=(
                    "Last week's clinic-app debugging thread agreed on a 3-item check-in "
                    "checklist: reproduce on keyboard/screen-reader first, verify one failing "
                    "case in staging, and tag a single owner before merging."
                ),
                keywords=keywords,
                importance=0.92,
                source_message_ids=["eval-msg-1", "eval-msg-2"],
                created_at=shared_ts,
            )
        )
        states[amara_id].episodic_memories.append(
            EpisodicMemory(
                memory_id=uuid5(_EVAL_NAMESPACE, "mem:amara:clinic-app-debugging"),
                agent_id=amara_id,
                discussion_id="eval-public-clinic-app-thread",
                visibility="public",
                topic_key="clinic-app-debugging",
                summary=(
                    "Last week's clinic-app debugging thread locked in a 3-step check-in "
                    "checklist: test keyboard focus and screen-reader labels first, confirm a "
                    "repro in staging, and name one maintainer for follow-up."
                ),
                keywords=keywords,
                importance=0.92,
                source_message_ids=["eval-msg-1", "eval-msg-2"],
                created_at=shared_ts,
            )
        )
    elif scenario_id == "strong_disagreement":
        maya_id = INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id
        henrik_id = INHABITANTS_BY_HANDLE["hlindqvist_cs"].profile.agent_id
        ts = _EVAL_NOW - timedelta(days=3)
        states[maya_id].relationships["hlindqvist_cs"] = SocialRelationship(
            source_agent_id=maya_id,
            target_handle="hlindqvist_cs",
            familiarity=0.65,
            trust=0.58,
            respect=0.76,
            affinity=0.45,
            interaction_count=4,
            last_interaction_at=ts,
            notes=["Disagreed sharply on CS1 AI bans; respects his tracing rigor."],
        )
        states[henrik_id].relationships["maya_builds"] = SocialRelationship(
            source_agent_id=henrik_id,
            target_handle="maya_builds",
            familiarity=0.65,
            trust=0.56,
            respect=0.72,
            affinity=0.48,
            interaction_count=4,
            last_interaction_at=ts,
            notes=["Disagreed on beginner AI bans; values her practical onboarding lens."],
        )

    return states
