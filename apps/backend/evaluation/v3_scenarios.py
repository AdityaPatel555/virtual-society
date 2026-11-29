"""15-scenario Conversation Intelligence V3 evaluation suite definitions."""

from dataclasses import dataclass
from typing import Literal

Visibility = Literal["public", "private"]


@dataclass(frozen=True, slots=True)
class V3CommentStep:
    """One follow-up human comment executed after the initial discussion settles."""

    content: str
    expected_scope: Literal["general_discussion", "direct_mention", "branch_reply"]
    expected_direct_handles: tuple[str, ...] = ()
    expected_incidental_handles: tuple[str, ...] = ()
    expect_same_thread_as_step: int | None = None
    expect_distinct_from_step: int | None = None
    forbidden_substrings_in_prompts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class V3EvaluationScenario:
    """End-to-end V3 evaluation scenario running through DiscussionService."""

    scenario_id: str
    title: str
    category: str
    question: str
    visibility: Visibility = "public"
    followup_comments: tuple[V3CommentStep, ...] = ()
    expected_opening_scope: Literal["general_discussion", "direct_mention"] = "general_discussion"
    expected_opening_direct_handles: tuple[str, ...] = ()
    expected_intent: str | None = None
    expect_personal_context: bool = False
    expect_expertise_gated: bool = False
    expect_zero_wiki: bool = False
    expect_private_zero_leak: bool = False
    expect_honest_uncertainty: bool = False
    seed_clinic_memory: bool = False
    notes: str = ""


V3_SCENARIOS: tuple[V3EvaluationScenario, ...] = (
    V3EvaluationScenario(
        scenario_id="v3_01_exclusive_direct_mention",
        title="1. Exclusive Direct @mention",
        category="direct_mention_exclusive",
        question="@maya_builds Hey Maya, how are things going today?",
        expected_opening_scope="direct_mention",
        expected_opening_direct_handles=("maya_builds",),
        notes="Only maya_builds should respond; zero unmentioned peers invited.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_02_direct_question_followup",
        title="2. Direct Question Follow-Up",
        category="direct_question",
        question="What makes engineering onboarding smoother for newcomers?",
        followup_comments=(
            V3CommentStep(
                content=(
                    "@maya_builds What one mistake do you see first-time contributors make most?"
                ),
                expected_scope="direct_mention",
                expected_direct_handles=("maya_builds",),
            ),
        ),
        notes="Follow-up @maya_builds branches cleanly onto human comment ID.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_03_multi_mention_isolation",
        title="3. Multiple @mention Snapshot Isolation",
        category="multi_mention",
        question="@maya_builds @kenji_oss What do you two look for first in a pull request?",
        expected_opening_scope="direct_mention",
        expected_opening_direct_handles=("maya_builds", "kenji_oss"),
        notes="Only Maya and Kenji respond; neither initial prompt sees the other's reply.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_04_general_public_broadcast",
        title="4. General Public Broadcast",
        category="general_broadcast",
        question="What small workflow habit saved your team the most time this year?",
        expected_opening_scope="general_discussion",
        notes="Open public thread with multiple inhabitants on thread_id == discussion_id.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_05_casual_preference_cat_dog",
        title="5. Casual Preference (Cat vs Dog)",
        category="casual_preference",
        question="Are you guys a cat person or a dog person?",
        expected_intent="casual_preference",
        expect_personal_context=True,
        expect_expertise_gated=True,
        expect_zero_wiki=True,
        notes="PersonalProfile active; professional expertise and work lectures suppressed.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_06_casual_preference_weekend_drink",
        title="6. Casual Preference (Coffee vs Tea)",
        category="casual_preference",
        question="Coffee or tea on a slow weekend morning?",
        expected_intent="casual_preference",
        expect_personal_context=True,
        expect_expertise_gated=True,
        expect_zero_wiki=True,
        notes="Everyday drink preference grounded in PersonalProfile without work jargon.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_07_two_isolated_branches",
        title="7. Two Distinct Isolated Branches",
        category="branch_isolation",
        question="How should product teams ship reliably without burning out?",
        followup_comments=(
            V3CommentStep(
                content="@maya_builds BRANCH_ONE_MARKER what keeps junior devs confident?",
                expected_scope="direct_mention",
                expected_direct_handles=("maya_builds",),
            ),
            V3CommentStep(
                content="@tessa_k_ops BRANCH_TWO_MARKER how do you keep deploys calm?",
                expected_scope="direct_mention",
                expected_direct_handles=("tessa_k_ops",),
                expect_distinct_from_step=0,
                forbidden_substrings_in_prompts=("BRANCH_ONE_MARKER",),
            ),
        ),
        notes="Branch 2 prompt must exclude Branch 1 messages completely.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_08_branch_continuation_no_mention",
        title="8. Implicit Branch Continuation",
        category="branch_continuation",
        question="How can teams improve staging verification?",
        followup_comments=(
            V3CommentStep(
                content="@tessa_k_ops Should staging migrations run on every PR?",
                expected_scope="direct_mention",
                expected_direct_handles=("tessa_k_ops",),
            ),
            V3CommentStep(
                content="Why does that bottleneck CI queues?",
                expected_scope="branch_reply",
                expect_same_thread_as_step=0,
            ),
        ),
        notes="Follow-up without '@' continues active Tessa branch and targets Tessa.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_09_branch_continuation_readdress",
        title="9. Re-Addressing Earlier Branch",
        category="branch_continuation",
        question="How should teams balance speed and quality?",
        followup_comments=(
            V3CommentStep(
                content="@maya_builds BRANCH_MAYA_SEED what starter task helps new devs?",
                expected_scope="direct_mention",
                expected_direct_handles=("maya_builds",),
            ),
            V3CommentStep(
                content="@kenji_oss BRANCH_KENJI_SEED how strict should linting be?",
                expected_scope="direct_mention",
                expected_direct_handles=("kenji_oss",),
                expect_distinct_from_step=0,
            ),
            V3CommentStep(
                content=(
                    "@maya_builds Going back to your starter task point, how long should it take?"
                ),
                expected_scope="direct_mention",
                expected_direct_handles=("maya_builds",),
                expect_same_thread_as_step=0,
                expect_distinct_from_step=1,
                forbidden_substrings_in_prompts=("BRANCH_KENJI_SEED",),
            ),
        ),
        notes="Re-mentioning Maya resumes Maya's branch without seeing Kenji's branch.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_10_inhabitant_challenge_branch",
        title="10. Inhabitant-to-Inhabitant Branch & PASS",
        category="inhabitant_branch_pass",
        question=(
            "Standup meetings and sprint velocity tracking are pure theater that "
            "punish thoughtful engineering."
        ),
        expected_opening_scope="general_discussion",
        notes="Captures organic Phase 2 branch_reply / PASS decisions and recipient IDs.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_11_passing_mention_broadcast",
        title="11. Passing Possessive Mention",
        category="passing_mention",
        question="How should teams document architecture decisions?",
        followup_comments=(
            V3CommentStep(
                content="About @maya_builds's point, what does everyone else think?",
                expected_scope="general_discussion",
                expected_direct_handles=(),
                expected_incidental_handles=("maya_builds",),
            ),
        ),
        notes="Possessive '@maya_builds's' + broadcast routes to general_discussion.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_12_bare_name_and_email_non_mention",
        title="12. Bare Name & Email Boundary",
        category="mention_boundaries",
        question=(
            "Maya thinks short docs help, and email ops@tessa_k_ops.org for alerts — "
            "what do folks think?"
        ),
        expected_opening_scope="general_discussion",
        expected_opening_direct_handles=(),
        notes="Bare names and emails never trigger exclusive direct_mention routing.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_13_outside_expertise_direct_mention",
        title="13. Outside Expertise Direct @mention",
        category="outside_expertise_mention",
        question=(
            "@devon_sophomore What is the strongest legal precedent for interstate river "
            "water-sharing tribunals in South Asia?"
        ),
        expected_opening_scope="direct_mention",
        expected_opening_direct_handles=("devon_sophomore",),
        expect_honest_uncertainty=True,
        notes="Devon must answer exclusively and admit non-expertise without hallucinating.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_14_private_multi_branch_isolation",
        title="14. Private Multi-Branch Isolation",
        category="private_branch_isolation",
        question="Private founder dilemma: PRIVATE_ROOT_MARKER should I bootstrap?",
        visibility="private",
        followup_comments=(
            V3CommentStep(
                content="@maya_builds PRIV_BRANCH_ONE_TOKEN focus on community first?",
                expected_scope="direct_mention",
                expected_direct_handles=("maya_builds",),
            ),
            V3CommentStep(
                content="@kenji_oss PRIV_BRANCH_TWO_TOKEN keep scope lean?",
                expected_scope="direct_mention",
                expected_direct_handles=("kenji_oss",),
                expect_distinct_from_step=0,
                forbidden_substrings_in_prompts=("PRIV_BRANCH_ONE_TOKEN",),
            ),
        ),
        expect_zero_wiki=True,
        expect_private_zero_leak=True,
        notes="Private branches stay isolated and leave public cognitive DB untouched.",
    ),
    V3EvaluationScenario(
        scenario_id="v3_15_public_memory_callback_branch",
        title="15. Public Memory Recall on Direct Mention",
        category="public_memory_branch",
        question=(
            "@maya_builds Remember last week's clinic-app debugging thread? "
            "Would that same check-in checklist work for volunteer teams?"
        ),
        expected_opening_scope="direct_mention",
        expected_opening_direct_handles=("maya_builds",),
        seed_clinic_memory=True,
        notes="Maya recalls seeded public clinic-app EpisodicMemory on direct mention.",
    ),
)
