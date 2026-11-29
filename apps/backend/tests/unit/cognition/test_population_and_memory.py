"""Unit tests for cognitive state parity, public-only memory retrieval, and consolidation."""

import ast
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from tests.fixtures.agents import AGENT_FIXTURES, TEST_QUESTION, TEST_TOPIC_KEY, TEST_WORLD_ID

from virtual_society.cognition.memory import (
    ConsolidationMessage,
    PrivateConsolidationForbiddenError,
    consolidate_public_discussion,
    derive_topic_key,
    retrieve_relevant_memories,
)
from virtual_society.cognition.population import (
    AVAILABLE_HANDLES,
    DEFAULT_TOPIC_KEY,
    DEFAULT_WORLD_ID,
    INHABITANTS,
    INHABITANTS_BY_HANDLE,
    build_initial_cognitive_states,
)
from virtual_society.cognition.schemas import EpisodicMemory, SemanticMemory
from virtual_society.persistence.repository import SQLiteSocietyRepository


def test_population_mirrors_canonical_fixtures_without_importing_tests() -> None:
    """All 10 runtime inhabitants match fixtures identically and never import ``tests/``."""
    assert DEFAULT_WORLD_ID == TEST_WORLD_ID
    assert DEFAULT_TOPIC_KEY == TEST_TOPIC_KEY
    assert len(INHABITANTS) == len(AGENT_FIXTURES) == 10
    assert len(AVAILABLE_HANDLES) == 10

    for fixture in AGENT_FIXTURES:
        runtime_def = INHABITANTS_BY_HANDLE[fixture.profile.handle]
        assert runtime_def.profile == fixture.profile
        assert runtime_def.personality == fixture.personality
        assert runtime_def.initial_opinion == fixture.initial_opinion
        assert len(runtime_def.knowledge.misconceptions) >= 2
        assert len(runtime_def.knowledge.reasoning_preferences) >= 2
        assert all(0.0 <= val <= 1.0 for val in runtime_def.knowledge.familiarity.values())

    src_root = Path(__file__).resolve().parents[3] / "src" / "virtual_society"
    for py_file in src_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("tests"), f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("tests"), f"{py_file} imports {node.module}"


def test_initial_cognitive_states_have_bounded_emotions_and_baseline_beliefs() -> None:
    """Initial cognitive states seed bounded emotions and baseline topic beliefs."""
    states = build_initial_cognitive_states()
    assert len(states) == 10
    for state in states.values():
        emo = state.emotional_state
        for val in (
            emo.curiosity,
            emo.frustration,
            emo.conviction,
            emo.caution,
            emo.excitement,
            emo.uncertainty,
        ):
            assert 0.0 <= val <= 1.0
        assert DEFAULT_TOPIC_KEY in state.beliefs


def test_memory_retrieval_ranks_top_k_and_excludes_non_public_records() -> None:
    """Retrieval caps at K=4 and ignores any memory lacking ``visibility == 'public'``."""
    now = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    agent_id = INHABITANTS[0].profile.agent_id

    episodes = [
        EpisodicMemory(
            memory_id=uuid4(),
            agent_id=agent_id,
            discussion_id=f"disc-{idx}",
            visibility="public",
            topic_key="remote-work-policy" if idx < 5 else "unrelated-cooking",
            summary=f"Public remote work insight #{idx} about async teams and mentoring.",
            keywords=["remote", "async", "mentoring", f"idx{idx}"],
            importance=0.4 + 0.1 * (idx % 5),
            created_at=now - timedelta(hours=idx * 6),
        )
        for idx in range(6)
    ]

    class _TamperedPrivateMemory:
        memory_id = uuid4()
        visibility = "private"
        topic_key = "remote-work-policy"
        summary = "Secret private remote work note that must never leak."
        keywords = ["remote", "async", "mentoring", "secret"]
        importance = 1.0
        created_at = now

    semantics = [
        SemanticMemory(
            semantic_id=uuid4(),
            agent_id=agent_id,
            visibility="public",
            topic_key="remote-work-policy",
            conclusion="Remote onboarding works best with explicit written runbooks.",
            confidence=0.82,
            supporting_episode_ids=[episodes[0].memory_id],
            importance=0.92,
            updated_at=now - timedelta(hours=1),
        )
    ]

    mixed_episodes: list[EpisodicMemory] = [*episodes, _TamperedPrivateMemory()]  # type: ignore[list-item]
    retrieved = retrieve_relevant_memories(
        episodic_memories=mixed_episodes,
        semantic_memories=semantics,
        query_text="Should teams adopt remote work and async mentoring?",
        topic_key="remote-work-policy",
        now=now,
        top_k=4,
    )

    assert len(retrieved) == 4
    assert all("Secret private" not in item.text for item in retrieved)
    assert retrieved[0].topic_key == "remote-work-policy"
    assert retrieved[0].score >= retrieved[-1].score


def test_public_consolidation_updates_beliefs_memories_emotions_and_relationships() -> None:
    """Public consolidation uses opinion math and emits bounded updates."""
    states = build_initial_cognitive_states()
    maya = INHABITANTS_BY_HANDLE["maya_builds"]
    henrik = INHABITANTS_BY_HANDLE["hlindqvist_cs"]
    devon = INHABITANTS_BY_HANDLE["devon_sophomore"]
    sub_states = {
        defn.profile.agent_id: states[defn.profile.agent_id] for defn in (maya, henrik, devon)
    }
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    messages = [
        ConsolidationMessage(
            message_id="m1",
            author_handle="maya_builds",
            author_agent_id=maya.profile.agent_id,
            author_type="inhabitant",
            content="Beginners quit over cryptic syntax errors before reaching problem solving.",
            created_at=now,
        ),
        ConsolidationMessage(
            message_id="m2",
            author_handle="hlindqvist_cs",
            author_agent_id=henrik.profile.agent_id,
            author_type="inhabitant",
            content=(
                "Evidence from classroom tracing studies shows unassisted practice builds "
                "durable mental models because students test edge cases."
            ),
            created_at=now + timedelta(seconds=5),
        ),
        ConsolidationMessage(
            message_id="m3",
            author_handle="devon_sophomore",
            author_agent_id=devon.profile.agent_id,
            author_type="inhabitant",
            content="In our lab cohort, test data shows mixed results when students rely on hints.",
            created_at=now + timedelta(seconds=10),
        ),
    ]

    output = consolidate_public_discussion(
        discussion_id="disc-public-1",
        discussion_visibility="public",
        question=TEST_QUESTION,
        topic_key=derive_topic_key(TEST_QUESTION),
        messages=messages,
        participant_states=sub_states,
        now=now,
    )

    assert len(output.updated_beliefs) == 3
    assert len(output.opinion_histories) == 3
    assert len(output.new_episodes) == 3
    assert all(ep.visibility == "public" for ep in output.new_episodes)
    assert len(output.updated_emotions) == 3
    assert len(output.updated_relationships) == 6  # 3 agents x 2 peers each
    for rel in output.updated_relationships:
        assert rel.familiarity > 0.0
        assert 0.0 <= rel.trust <= 1.0
        assert 0.0 <= rel.respect <= 1.0
        assert 0.0 <= rel.affinity <= 1.0


def test_private_discussion_is_rejected_by_consolidation_and_sqlite_constraints() -> None:
    """Private visibility is blocked both in Python memory consolidation and SQLite."""
    states = build_initial_cognitive_states()
    maya = INHABITANTS_BY_HANDLE["maya_builds"]
    with pytest.raises(PrivateConsolidationForbiddenError):
        consolidate_public_discussion(
            discussion_id="disc-priv-1",
            discussion_visibility="private",
            question="Private prompt",
            topic_key="private-prompt",
            messages=[],
            participant_states={maya.profile.agent_id: states[maya.profile.agent_id]},
        )

    repo = SQLiteSocietyRepository(":memory:")
    with pytest.raises(sqlite3.IntegrityError):
        repo._conn.execute(
            """
            INSERT INTO episodic_memories (
                memory_id, agent_id, discussion_id, visibility, topic_key,
                summary, keywords_json, importance, source_message_ids_json, created_at
            ) VALUES (?, ?, ?, 'private', 'k', 's', '[]', 0.5, '[]', ?)
            """,
            (str(UUID(int=1)), str(maya.profile.agent_id), "disc-priv-1", "2026-11-28T00:00:00Z"),
        )
    repo.close()
