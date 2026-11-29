"""Part 12 unit tests for Conversation Naturalness V2, isolation, Gemma 3, and Day 6 math."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError
from tests.fixtures.agents import AGENT_FIXTURES, TEST_TOPIC_KEY, TEST_WORLD_ID

from virtual_society.agents.opinion_math import AssessedPeerArgument, compute_opinion_update
from virtual_society.cognition.intent import (
    assess_domain_familiarity,
    classify_social_intent,
    generation_params_for,
)
from virtual_society.cognition.memory import (
    ConsolidationMessage,
    PrivateConsolidationForbiddenError,
    consolidate_public_discussion,
    format_relationship_cues,
    retrieve_relevant_belief,
)
from virtual_society.cognition.population import (
    COMMUNICATION_PROFILES_BY_HANDLE,
    DEFAULT_TOPIC_KEY,
    INHABITANTS,
    INHABITANTS_BY_HANDLE,
    build_initial_cognitive_states,
)
from virtual_society.cognition.schemas import (
    BeliefRecord,
    CommunicationProfile,
    SocialRelationship,
)
from virtual_society.gateway.prompts import (
    MENTION_DECISION_JSON_SCHEMA,
    SOCIAL_DECISION_JSON_SCHEMA,
    ThreadContextMessage,
    build_initial_opinion_prompt,
    build_social_context,
    build_social_turn_prompt,
    parse_social_decision,
    social_decision_schema_for,
)
from virtual_society.gateway.router import (
    ChatMessage,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    PaidEndpointForbiddenError,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import (
    compute_generation_budget,
    select_participants,
    should_skip_redundant_turn,
)
from virtual_society.persistence.repository import SQLiteSocietyRepository
from virtual_society.simulation.schemas import ArgumentAssessment, OpinionHistory


def test_communication_profile_validation_and_distinctness_across_all_inhabitants() -> None:
    """All 10 inhabitants have valid, distinct CommunicationProfiles with fixture parity."""
    assert len(COMMUNICATION_PROFILES_BY_HANDLE) == 10
    assert len(INHABITANTS) == 10

    serialized_profiles: set[str] = set()
    rhythm_notes: set[str] = set()
    length_bands: set[str] = set()
    example_prefs: set[str] = set()

    states = build_initial_cognitive_states()
    repo = SQLiteSocietyRepository(":memory:")
    try:
        repo_states = repo.load_cognitive_states()
    finally:
        repo.close()

    for fixture in AGENT_FIXTURES:
        handle = fixture.profile.handle
        defn = INHABITANTS_BY_HANDLE[handle]
        comm = defn.communication
        assert isinstance(comm, CommunicationProfile)
        assert CommunicationProfile.model_validate(comm.model_dump()) == comm

        assert defn.profile == fixture.profile
        assert defn.personality == fixture.personality
        assert defn.initial_opinion == fixture.initial_opinion

        assert states[defn.profile.agent_id].communication == comm
        assert repo_states[defn.profile.agent_id].communication == comm

        serialized_profiles.add(comm.model_dump_json())
        rhythm_notes.add(comm.rhythm_note.lower())
        length_bands.add(comm.typical_length_band)
        example_prefs.add(comm.example_preference)

    assert len(serialized_profiles) == 10
    assert len(rhythm_notes) == 10
    assert length_bands == {"terse", "short", "medium", "detailed"}
    assert len(example_prefs) >= 4

    with pytest.raises(ValidationError):
        CommunicationProfile(
            directness=1.2,
            humor_tendency=0.5,
            initiative=0.5,
            questioning_tendency=0.5,
            emotional_expressiveness=0.5,
            analytical_depth=0.5,
            disagreement_comfort=0.5,
            typical_length_band="short",
            example_preference="everyday",
            rhythm_note="Out of range float.",
        )

    with pytest.raises(ValidationError):
        CommunicationProfile.model_validate(
            {
                **COMMUNICATION_PROFILES_BY_HANDLE["maya_builds"].model_dump(),
                "unexpected_extra": True,
            }
        )


def test_social_intent_classification_and_familiarity_gating() -> None:
    """Intent classifier separates social, humorous, technical, and outside-expertise inputs."""
    intro = classify_social_intent(
        "hey guys, i am new and hoping to meet new people in this virtual society"
    )
    assert intro.intent == "social_introduction"
    assert intro.is_light_social is True
    assert intro.allow_wikipedia is False
    assert intro.allow_social_phase is False
    assert intro.participant_max == 3

    greeting = classify_social_intent(
        "morning everyone, slow Friday here — how is your week wrapping up?"
    )
    assert greeting.intent == "casual_greeting"
    assert greeting.allow_wikipedia is False
    assert greeting.allow_social_phase is False

    humor = classify_social_intent(
        "Just spent forty minutes debugging a bug because I kept editing a copy of the file "
        "in the wrong folder."
    )
    assert humor.intent == "humorous_remark"
    assert humor.allow_wikipedia is False
    assert humor.max_social_turns == 1

    concern = classify_social_intent(
        "Honestly feeling burned out lately — feels like everyone keeps learning faster "
        "than I can keep up."
    )
    assert concern.intent == "personal_concern"
    assert concern.allow_wikipedia is False
    assert concern.is_light_social is False

    everyday = classify_social_intent(
        "Is listening to music while debugging actually helpful or just distracting?"
    )
    assert everyday.intent == "everyday_question"
    assert everyday.allow_wikipedia is False

    tech = classify_social_intent(
        "Our FastAPI endpoint stalls randomly when connection pool saturation meets 50ms "
        "upstream timeouts — where would you look first?"
    )
    assert tech.intent == "technical_question"
    assert tech.allow_wikipedia is True
    assert tech.allow_social_phase is True
    assert tech.max_social_turns == 5

    controversial = classify_social_intent(
        "Standup meetings and sprint velocity tracking are pure theater that punish "
        "thoughtful engineering."
    )
    assert controversial.intent == "controversial_opinion"
    assert controversial.allow_wikipedia is True
    assert controversial.participant_min == 4

    outside = classify_social_intent(
        "What is the strongest legal precedent for interstate river water-sharing tribunals "
        "in South Asia?"
    )
    assert outside.intent == "outside_expertise"
    assert outside.allow_wikipedia is False
    assert outside.participant_max == 3

    states = build_initial_cognitive_states()
    tessa = states[INHABITANTS_BY_HANDLE["tessa_k_ops"].profile.agent_id]
    devon = states[INHABITANTS_BY_HANDLE["devon_sophomore"].profile.agent_id]

    tessa_tech_score, tessa_tech_outside = assess_domain_familiarity(
        tessa,
        "Our FastAPI endpoint stalls randomly when connection pool saturation meets 50ms "
        "upstream timeouts — where would you look first?",
        topic_key="fastapi-pool-saturation-timeouts",
    )
    assert tessa_tech_outside is False
    assert tessa_tech_score > 0.0

    devon_legal_score, devon_legal_outside = assess_domain_familiarity(
        devon,
        "What is the strongest legal precedent for interstate river water-sharing tribunals "
        "in South Asia?",
        topic_key="south-asia-water-tribunal-precedent",
    )
    assert devon_legal_outside is True
    assert devon_legal_score == 0.0


def test_token_budget_and_participant_selection_adapt_to_intent_and_length_band() -> None:
    """Budgets scale by intent and length band; light intros stay small and focused."""
    states = build_initial_cognitive_states()
    tessa = states[INHABITANTS_BY_HANDLE["tessa_k_ops"].profile.agent_id]
    maya = states[INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id]
    henrik = states[INHABITANTS_BY_HANDLE["hlindqvist_cs"].profile.agent_id]

    intro = classify_social_intent("hey guys, i am new here")
    tech = classify_social_intent(
        "Our FastAPI endpoint stalls randomly when connection pool saturation meets 50ms "
        "upstream timeouts — where would you look first?"
    )

    tessa_intro = generation_params_for(tessa, intent=intro, mode="initial")
    henrik_intro = generation_params_for(henrik, intent=intro, mode="initial")
    tessa_tech = compute_generation_budget(tessa, intent=tech, mode="initial")
    maya_tech = compute_generation_budget(maya, intent=tech, mode="initial")
    henrik_tech = compute_generation_budget(henrik, intent=tech, mode="initial")

    assert tessa_intro.max_tokens <= 70
    assert henrik_intro.max_tokens <= 95
    assert tessa_tech.max_tokens < maya_tech.max_tokens < henrik_tech.max_tokens
    assert henrik_tech.max_tokens >= 235

    social_budget = compute_generation_budget(
        tessa, intent=tech, mode="social", explicitly_mentioned=False
    )
    mention_budget = compute_generation_budget(
        tessa, intent=tech, mode="social", explicitly_mentioned=True
    )
    assert 135 <= social_budget.max_tokens <= 285
    assert mention_budget.max_tokens >= social_budget.max_tokens

    intro_participants = select_participants(
        "hey guys, i am new and hoping to meet new people in this virtual society",
        states,
        topic_key="new-member-intro",
        visibility="public",
    )
    debate_participants = select_participants(
        "Standup meetings and sprint velocity tracking are pure theater that punish "
        "thoughtful engineering.",
        states,
        topic_key="standups-sprint-velocity-theater",
        visibility="public",
    )
    assert 2 <= len(intro_participants) <= 3
    assert 4 <= len(debate_participants) <= 5


def test_structured_social_decision_parsing_handles_v2_legacy_and_truncated_json() -> None:
    """Parser handles V2 actions, PASS variants, mention enforcement, and 4B JSON edge cases."""
    pass_json = parse_social_decision(
        '{"action":"PASS","reason":"Peers already covered this point.","message":""}',
        author_handle="carlos_mendez",
    )
    assert pass_json.should_respond is False
    assert pass_json.action == "PASS"
    assert pass_json.reply is None
    assert pass_json.reason == "Peers already covered this point."

    challenge_json = parse_social_decision(
        json.dumps(
            {
                "action": "CHALLENGE",
                "reason": "Alt text affects screen readers on mobile too.",
                "message": "u/amara_a11y: Mobile touch still needs alt text and focus order.",
            }
        ),
        author_handle="amara_a11y",
    )
    assert challenge_json.should_respond is True
    assert challenge_json.action == "CHALLENGE"
    assert challenge_json.reply == "Mobile touch still needs alt text and focus order."
    assert challenge_json.reason == "Alt text affects screen readers on mobile too."

    disagree_json = parse_social_decision(
        '{"action":"DISAGREE","reason":"Mocks miss DB locks.","message":"Mocks miss locks."}',
        author_handle="tessa_k_ops",
    )
    assert disagree_json.should_respond is True
    assert disagree_json.action == "DISAGREE"
    assert disagree_json.reply == "Mocks miss locks."

    for marker in ("PASS", "PASS.", "NO_REPLY", "[SKIP]", "NONE"):
        parsed_pass = parse_social_decision(marker, author_handle="kenji_oss")
        assert parsed_pass.should_respond is False
        assert parsed_pass.action == "PASS"

    curly_spillover = parse_social_decision(
        '{"action":"CHALLENGE","reason":"Design builds models.",'
        '"message":"Tracing alone is not enough.\u201d} Extra trailing text. 136 words.',
        author_handle="hlindqvist_cs",
    )
    assert curly_spillover.should_respond is True
    assert curly_spillover.action == "CHALLENGE"
    assert curly_spillover.reply == "Tracing alone is not enough."

    mention_pass_empty = parse_social_decision(
        '{"action":"PASS","reason":"outside area","message":""}',
        author_handle="devon_sophomore",
        force_respond_on_mention=True,
    )
    assert mention_pass_empty.should_respond is False

    mention_forced_nonempty = parse_social_decision(
        '{"action":"PASS","reason":"direct ping","message":"Not my area honestly."}',
        author_handle="devon_sophomore",
        force_respond_on_mention=True,
    )
    assert mention_forced_nonempty.should_respond is True
    assert mention_forced_nonempty.reply == "Not my area honestly."


def test_level0_deduplication_and_bounded_social_context_assembly() -> None:
    """Level 0 pre-screen skips echoes/out-of-scope turns and builds bounded social context."""
    states = build_initial_cognitive_states()
    hannah = states[INHABITANTS_BY_HANDLE["hannah_qa_lead"].profile.agent_id]
    carlos = states[INHABITANTS_BY_HANDLE["carlos_mendez"].profile.agent_id]

    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    hannah.relationships["maya_builds"] = SocialRelationship(
        source_agent_id=hannah.profile.agent_id,
        target_handle="maya_builds",
        familiarity=0.45,
        trust=0.78,
        respect=0.82,
        affinity=0.72,
        interaction_count=3,
        last_interaction_at=now,
        notes=["Constructive exchange on regression verification."],
    )
    hannah.beliefs["ai-code-review-ci"] = BeliefRecord(
        agent_id=hannah.profile.agent_id,
        topic_key="ai-code-review-ci",
        stance=0.45,
        anchor_stance=0.40,
        certainty=0.68,
        rationale="Require automated integration tests before merging generated diffs.",
        evidence_references=[],
        updated_at=now,
    )

    related = retrieve_relevant_belief(
        hannah.beliefs,
        topic_key="ci-generated-diffs-review",
        query_text="Should teams require integration tests for AI code diffs?",
    )
    assert related is not None
    assert related.topic_key == "ai-code-review-ci"
    assert (
        retrieve_relevant_belief(
            hannah.beliefs,
            topic_key="sourdough-fermentation",
            query_text="How long should dough proof in winter?",
        )
        is None
    )

    cues = format_relationship_cues(hannah, ["maya_builds", "hannah_qa_lead"])
    assert len(cues) == 1
    assert "u/maya_builds" in cues[0]
    assert "high respect" in cues[0]
    assert "warm rapport" in cues[0]

    echo_thread = [
        ThreadContextMessage(
            author_handle="hannah_qa_lead",
            author_type="inhabitant",
            content="Require integration tests before merging AI diffs in CI pipelines.",
        ),
        ThreadContextMessage(
            author_handle="priya_recruits",
            author_type="inhabitant",
            content="Merging AI diffs in CI pipelines requires integration tests first.",
        ),
    ]
    assert (
        should_skip_redundant_turn(
            state=hannah,
            handle="hannah_qa_lead",
            question="How should teams review AI generated diffs in CI?",
            topic_key="ai-diffs-ci",
            thread_messages=echo_thread,
        )
        is True
    )
    assert (
        should_skip_redundant_turn(
            state=hannah,
            handle="hannah_qa_lead",
            question="How should teams review AI generated diffs in CI?",
            topic_key="ai-diffs-ci",
            thread_messages=echo_thread,
            explicitly_mentioned=True,
        )
        is False
    )

    contrast_thread = [
        echo_thread[0],
        ThreadContextMessage(
            author_handle="carlos_mendez",
            author_type="inhabitant",
            content="I disagree; slow CI suites stall tiny bug fixes.",
        ),
    ]
    assert (
        should_skip_redundant_turn(
            state=hannah,
            handle="hannah_qa_lead",
            question="How should teams review AI generated diffs in CI?",
            topic_key="ai-diffs-ci",
            thread_messages=contrast_thread,
        )
        is False
    )

    ast_thread = [
        ThreadContextMessage(
            author_handle="hlindqvist_cs",
            author_type="inhabitant",
            content="Pratt parsing handles operator precedence cleanly via binding power.",
        ),
        ThreadContextMessage(
            author_handle="kenji_oss",
            author_type="inhabitant",
            content="Recursive descent with precedence climbing simplifies AST spans.",
        ),
    ]
    assert (
        should_skip_redundant_turn(
            state=carlos,
            handle="carlos_mendez",
            question="How does Pratt parsing handle operator precedence in a compiler AST?",
            topic_key="pratt-parsing-ast",
            thread_messages=ast_thread,
        )
        is True
    )

    long_thread = [
        ThreadContextMessage(
            author_handle="maya_builds",
            author_type="inhabitant",
            content="Check error traces before assuming regression tests caught edge inputs.",
        ),
        ThreadContextMessage(
            author_handle="hannah_qa_lead",
            author_type="inhabitant",
            content="My earlier stance: require negative tests on boundary cases.",
        ),
        ThreadContextMessage(
            author_handle="kenji_oss",
            author_type="inhabitant",
            content="CI deterministic seeds prevent flaky snapshot comparisons.",
        ),
        ThreadContextMessage(
            author_handle="tessa_k_ops",
            author_type="inhabitant",
            content="Run ephemeral DB migrations during smoke checks.",
        ),
        ThreadContextMessage(
            author_handle="devon_sophomore",
            author_type="inhabitant",
            content="Mocks hid a pool timeout in our lab API.",
        ),
        ThreadContextMessage(
            author_handle="amara_a11y",
            author_type="inhabitant",
            content="Automated audits still miss keyboard focus traps.",
        ),
    ]
    ctx = build_social_context(
        question="Should teams rely on integration tests?",
        topic_key="integration-tests",
        state=hannah,
        thread_messages=long_thread,
    )
    assert ctx.own_prior_comment == "My earlier stance: require negative tests on boundary cases."
    assert len(ctx.recent_exchanges) == 4
    assert all("My earlier stance" not in pt for pt in ctx.covered_points)
    assert len(ctx.relationship_cues) == 1

    social_prompt = build_social_turn_prompt(
        question="Should teams rely on integration tests?",
        topic_key="integration-tests",
        state=hannah,
        memories=(),
        thread_messages=long_thread,
        social_context=ctx,
    )
    user_blob = social_prompt[1].content
    assert "Points already made in thread" in user_blob
    assert "Your earlier comment" in user_blob
    assert "Public relationship context" in user_blob
    assert '"action":"PASS|REACT|ASK|CHALLENGE|DISAGREE|REPLY"' in user_blob

    mention_prompt = build_social_turn_prompt(
        question="Should teams rely on integration tests?",
        topic_key="integration-tests",
        state=hannah,
        memories=(),
        thread_messages=long_thread,
        explicitly_mentioned=True,
        social_context=ctx,
    )
    mention_blob = mention_prompt[1].content
    assert '"action":"REACT|ASK|CHALLENGE|DISAGREE|REPLY"' in mention_blob
    assert "or empty string if PASS" not in mention_blob
    assert "PASS" not in MENTION_DECISION_JSON_SCHEMA["properties"]["action"]["enum"]
    assert MENTION_DECISION_JSON_SCHEMA["properties"]["message"]["minLength"] == 4
    assert social_decision_schema_for(explicitly_mentioned=False) == SOCIAL_DECISION_JSON_SCHEMA
    assert social_decision_schema_for(explicitly_mentioned=True) == MENTION_DECISION_JSON_SCHEMA


def test_phase1_prompt_isolation_and_rhythm_grounding_across_topics() -> None:
    """Phase 1 prompts expose zero peers across all 10 agents and ground style without copying."""
    states = build_initial_cognitive_states()
    handles = list(INHABITANTS_BY_HANDLE)

    for handle in handles:
        defn = INHABITANTS_BY_HANDLE[handle]
        state = states[defn.profile.agent_id]
        prompt = build_initial_opinion_prompt(
            question="Should small teams adopt four-day workweeks?",
            topic_key="four-day-workweeks",
            state=state,
            memories=(),
        )
        blob = "\n".join(msg.content for msg in prompt)
        assert f"u/{handle}" in blob
        assert defn.communication.rhythm_note in blob
        assert defn.profile.voice.rhetorical_habits[0] in blob
        assert defn.profile.voice.voice_examples[0] not in blob
        for other_handle in handles:
            if other_handle != handle:
                assert other_handle not in blob


@pytest.mark.anyio
async def test_gemma3_ollama_parameters_zero_cost_and_paid_rejection() -> None:
    """Ollama requests include tuned Gemma 3 parameters, cost=0.0, and reject paid targets."""
    captured_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(payload)
        fmt = payload.get("format")
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"action":"REPLY","reason":"ok","message":"Look at pool."}'}
                if fmt == "json" or isinstance(fmt, dict)
                else {"content": "Check connection pool saturation first."},
                "prompt_eval_count": 90,
                "eval_count": 18,
            },
        )

    router = ModelRouter(
        ModelRouterConfig(ollama_model="gemma3:4b"),
        transport=httpx.MockTransport(handler),
    )

    res_prose = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Pool stalls?"),),
            visibility="public",
            task_type="initial_opinion",
            agent_handle="tessa_k_ops",
            temperature=0.6,
            max_tokens=95,
            response_format_json=False,
        )
    )
    res_json = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Follow up?"),),
            visibility="private",
            task_type="social_turn",
            agent_handle="tessa_k_ops",
            temperature=0.56,
            max_tokens=150,
            response_format_json=True,
        )
    )
    res_schema = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Follow up with schema?"),),
            visibility="public",
            task_type="social_turn",
            agent_handle="tessa_k_ops",
            temperature=0.56,
            max_tokens=150,
            response_format_json=True,
            response_json_schema=SOCIAL_DECISION_JSON_SCHEMA,
        )
    )

    assert len(captured_payloads) == 3
    prose_payload, json_payload, schema_payload = captured_payloads
    assert prose_payload["model"] == "gemma3:4b"
    assert prose_payload["stream"] is False
    assert prose_payload["keep_alive"] == "15m"
    assert "format" not in prose_payload
    assert prose_payload["options"] == {
        "num_ctx": 4096,
        "temperature": 0.6,
        "top_p": 0.92,
        "top_k": 40,
        "min_p": 0.05,
        "repeat_penalty": 1.16,
        "num_predict": 95,
    }
    assert json_payload["format"] == "json"
    assert json_payload["options"] == {
        "num_ctx": 4096,
        "temperature": 0.56,
        "top_p": 0.92,
        "top_k": 40,
        "min_p": 0.05,
        "repeat_penalty": 1.16,
        "num_predict": 150,
    }
    assert schema_payload["format"] == SOCIAL_DECISION_JSON_SCHEMA

    for res in (res_prose, res_json, res_schema):
        assert res.provider == "ollama"
        assert res.cost_usd == 0.0
        assert res.fallback_used is True
        assert res.fallback_notice == build_local_fallback_notice("gemma3:4b")

    with pytest.raises(PaidEndpointForbiddenError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Hi"),),
                visibility="public",
                preferred_provider="openai",
                preferred_model="gpt-4o",
            )
        )
    with pytest.raises(PaidEndpointForbiddenError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Hi"),),
                visibility="public",
                preferred_model="anthropic/claude-sonnet-4",
            )
        )


def test_day6_opinion_math_and_sqlite_privacy_cost_constraints_preserved() -> None:
    """Day 6 opinion math, OpinionHistory, private blocks, and SQL CHECK guards remain intact."""
    states = build_initial_cognitive_states()
    devon = INHABITANTS_BY_HANDLE["devon_sophomore"]
    henrik = INHABITANTS_BY_HANDLE["hlindqvist_cs"]
    now = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)

    arg_id = uuid4()
    direct_math = compute_opinion_update(
        current_stance=devon.initial_opinion.stance,
        anchor_stance=devon.initial_opinion.stance,
        certainty=devon.initial_opinion.certainty,
        personality=devon.personality,
        assessed_arguments=(
            AssessedPeerArgument(
                argument_id=arg_id,
                author_agent_id=henrik.profile.agent_id,
                peer_stance=henrik.initial_opinion.stance,
                trust=0.9,
                assessment=ArgumentAssessment(
                    argument_id=str(arg_id),
                    relevance=0.9,
                    persuasiveness=0.85,
                    novel_evidence=True,
                    evidence_quality=0.88,
                    perceived_hostility=0.0,
                    explanation="Empirical study evidence.",
                ),
            ),
        ),
    )
    assert direct_math.stance_changed is True
    assert abs(direct_math.stance_delta) <= 0.15 + 1e-12

    sub_states = {
        devon.profile.agent_id: states[devon.profile.agent_id],
        henrik.profile.agent_id: states[henrik.profile.agent_id],
    }
    public_out = consolidate_public_discussion(
        discussion_id="pub-math-1",
        discussion_visibility="public",
        question="Should universities allow AI in intro programming?",
        topic_key=DEFAULT_TOPIC_KEY,
        messages=[
            ConsolidationMessage(
                message_id="m1",
                author_handle="hlindqvist_cs",
                author_agent_id=henrik.profile.agent_id,
                author_type="inhabitant",
                content="Study data shows tracing bugs builds stronger mental models.",
                created_at=now,
            ),
            ConsolidationMessage(
                message_id="m2",
                author_handle="devon_sophomore",
                author_agent_id=devon.profile.agent_id,
                author_type="inhabitant",
                content="In lab tests, hints helped only when students traced code afterwards.",
                created_at=now + timedelta(seconds=5),
            ),
        ],
        participant_states=sub_states,
        now=now,
    )
    assert all(isinstance(h, OpinionHistory) for h in public_out.opinion_histories)
    assert all(h.topic_key == TEST_TOPIC_KEY for h in public_out.opinion_histories)
    assert TEST_WORLD_ID == devon.profile.world_id

    with pytest.raises(PrivateConsolidationForbiddenError):
        consolidate_public_discussion(
            discussion_id="priv-block-1",
            discussion_visibility="private",
            question="Private",
            topic_key="private",
            messages=[],
            participant_states=sub_states,
            now=now,
        )

    repo = SQLiteSocietyRepository(":memory:")
    try:
        with pytest.raises(ValueError):
            repo.apply_public_consolidation(visibility="private", consolidation=public_out)
        with pytest.raises(sqlite3.IntegrityError):
            repo._conn.execute(
                """
                INSERT INTO semantic_memories (
                    semantic_id, agent_id, visibility, topic_key, conclusion,
                    confidence, supporting_episode_ids_json, importance, updated_at
                ) VALUES (?, ?, 'private', 'k', 'secret', 0.5, '[]', 0.5, ?)
                """,
                (str(UUID(int=2)), str(devon.profile.agent_id), "2026-11-28T00:00:00Z"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            repo._conn.execute(
                """
                INSERT INTO model_usage_ledger (
                    id, discussion_id, agent_handle, task_type, provider, model,
                    input_tokens, output_tokens, latency_ms, cost_usd, fallback_used,
                    status, created_at
                ) VALUES ('u1', 'd1', 'maya_builds', 'initial', 'openai', 'gpt-4o',
                    10, 10, 5.0, 0.01, 0, 'ok', '2026-11-28T00:00:00Z')
                """
            )
    finally:
        repo.close()
