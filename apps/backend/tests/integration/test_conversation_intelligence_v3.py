"""Part 13 critical integration tests for Conversation Intelligence V3."""

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.cognition.graph import (
    author_id_for_handle,
    partition_conversation_context,
    resolve_human_comment_route,
    resolve_inhabitant_reply_route,
)
from virtual_society.cognition.intent import classify_social_intent
from virtual_society.cognition.memory import retrieve_relevant_memories
from virtual_society.cognition.population import (
    AVAILABLE_HANDLES,
    INHABITANTS_BY_HANDLE,
    PERSONAL_PROFILES_BY_HANDLE,
    build_initial_cognitive_states,
)
from virtual_society.cognition.schemas import EpisodicMemory, PersonalProfile, SemanticMemory
from virtual_society.gateway.prompts import parse_social_decision, social_decision_schema_for
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ModelUnavailableError,
    PaidEndpointForbiddenError,
    ProviderCallResult,
    ProviderStatusSnapshot,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import (
    DiscussionService,
    parse_mention_routing,
    should_skip_redundant_turn,
)
from virtual_society.persistence.repository import SQLiteSocietyRepository


class ScriptedV3FakeRouter:
    """Deterministic fake router capturing full prompts and supporting scripted V3 flows."""

    def __init__(
        self,
        *,
        fail_with_unavailable: bool = False,
        pass_handles: set[str] | None = None,
        initial_replies: dict[str, str] | None = None,
        social_replies: dict[str, tuple[str, str]] | None = None,
        mention_replies: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.fail_with_unavailable = fail_with_unavailable
        self.pass_handles = pass_handles or set()
        self.initial_replies = initial_replies or {}
        self.social_replies = social_replies or {}
        self.mention_replies = mention_replies or {}
        self.requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.requests.append(request)
        if self.fail_with_unavailable:
            raise ModelUnavailableError("Simulated local/cloud outage")

        handle = request.agent_handle or "unknown"
        if request.task_type == "initial_opinion":
            text = self.initial_replies.get(
                handle,
                f"INITIAL[{handle}] independent perspective.",
            )
        elif request.task_type == "social_turn":
            if handle in self.social_replies:
                action, msg = self.social_replies[handle]
                text = json.dumps({"action": action, "reason": "scripted", "message": msg})
            elif handle in self.pass_handles:
                text = json.dumps({"action": "PASS", "reason": "nothing new", "message": ""})
            else:
                text = json.dumps(
                    {
                        "action": "REPLY",
                        "reason": "follow-up",
                        "message": f"SOCIAL[{handle}] follow-up contribution.",
                    }
                )
        else:
            if handle in self.mention_replies:
                action, msg = self.mention_replies[handle]
                text = json.dumps({"action": action, "reason": "direct", "message": msg})
            else:
                text = json.dumps(
                    {
                        "action": "REPLY",
                        "reason": "addressed",
                        "message": f"MENTION[{handle}] direct response.",
                    }
                )

        return ProviderCallResult(
            text=text,
            provider="ollama",
            model="gemma3:4b",
            latency_ms=3.0,
            input_tokens=95,
            output_tokens=22,
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=build_local_fallback_notice("gemma3:4b"),
        )

    async def get_status(self) -> ProviderStatusSnapshot:
        if self.fail_with_unavailable:
            return ProviderStatusSnapshot(
                local_available=False,
                local_models=(),
                free_cloud_providers=(),
                active_default_model=None,
                fallback_active=False,
                fallback_notice=None,
                zero_cost_enforced=True,
            )
        return ProviderStatusSnapshot(
            local_available=True,
            local_models=("gemma3:4b",),
            free_cloud_providers=(),
            active_default_model="gemma3:4b",
            fallback_active=True,
            fallback_notice=build_local_fallback_notice("gemma3:4b"),
            zero_cost_enforced=True,
        )


def _wait_completed(
    client: TestClient,
    discussion_id: str,
    *,
    viewer_id: str,
    targets: set[str] | None = None,
    timeout: float = 4.0,
) -> dict[str, Any]:
    target_set = targets or {"completed"}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        assert resp.status_code == 200
        payload = resp.json()
        if payload["status"] in target_set:
            return payload
        time.sleep(0.02)
    raise AssertionError(f"Discussion {discussion_id} did not reach {target_set}")


def _parse_sse_frames(raw_text: str) -> list[dict[str, str | None]]:
    frames: list[dict[str, str | None]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue
        event_name: str | None = None
        event_id: str | None = None
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :]
            elif line.startswith("id: "):
                event_id = line[len("id: ") :]
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        if event_name is not None or data_lines:
            frames.append({"event": event_name, "id": event_id, "data": "\n".join(data_lines)})
    return frames


def test_v3_01_exclusive_direct_mention_maya_builds() -> None:
    """Test 1: Direct @maya_builds mentions wake ONLY Maya with zero uninvited peer replies."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter(pass_handles=set(AVAILABLE_HANDLES))
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)
    maya_id = author_id_for_handle("maya_builds")

    with TestClient(create_app(discussion_service=service)) as client:
        # 1A: Opening discussion with @maya_builds directly.
        open_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "@maya_builds Hey Maya, how are things going?",
                "visibility": "public",
            },
        )
        assert open_resp.status_code == 201
        open_id = open_resp.json()["id"]
        open_doc = _wait_completed(client, open_id, viewer_id="alice")

        assert len(fake_router.requests) == 1
        assert fake_router.requests[0].agent_handle == "maya_builds"
        assert [m["author_handle"] for m in open_doc["messages"]] == ["you", "maya_builds"]
        root_msg, maya_msg = open_doc["messages"]
        assert root_msg["addressed_agent_ids"] == [maya_id]
        assert root_msg["recipient_agent_ids"] == [maya_id]
        assert root_msg["conversation_scope"] == "direct_mention"
        assert maya_msg["author_id"] == maya_id
        assert maya_msg["reply_to_message_id"] == root_msg["id"]
        assert maya_msg["thread_id"] == open_id
        assert maya_msg["conversation_scope"] == "direct_mention"
        assert maya_msg["event_type"] == "direct_reply"

        # 1B: Direct @maya_builds comment inside an ongoing multi-participant discussion.
        disc_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How should small teams structure onboarding docs?",
                "visibility": "public",
            },
        )
        assert disc_resp.status_code == 201
        disc_id = disc_resp.json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        before_comment_reqs = len(fake_router.requests)
        comment_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds quick follow-up just for you."},
        )
        assert comment_resp.status_code == 201
        comment_out = comment_resp.json()
        assert comment_out["addressed_agent_ids"] == [maya_id]
        assert comment_out["recipient_agent_ids"] == [maya_id]
        assert comment_out["conversation_scope"] == "direct_mention"
        assert comment_out["thread_id"] == comment_out["id"]

        after_doc = _wait_completed(client, disc_id, viewer_id="alice")
        wave_reqs = fake_router.requests[before_comment_reqs:]
        assert [r.agent_handle for r in wave_reqs] == ["maya_builds"]

        wave_replies = [
            m
            for m in after_doc["messages"]
            if m["sequence_number"] > comment_out["sequence_number"]
        ]
        assert len(wave_replies) == 1
        reply = wave_replies[0]
        assert reply["author_handle"] == "maya_builds"
        assert reply["author_id"] == maya_id
        assert reply["reply_to_message_id"] == comment_out["id"]
        assert reply["thread_id"] == comment_out["id"]
        assert reply["conversation_scope"] == "direct_mention"
        assert reply["event_type"] == "direct_reply"

        sse_frames = _parse_sse_frames(
            client.get(f"/api/v1/discussions/{disc_id}/stream", params={"viewer_id": "alice"}).text
        )
        routing_frames = [
            json.loads(f["data"] or "{}") for f in sse_frames if f["event"] == "routing"
        ]
        assert any(
            rf.get("message_id") == comment_out["id"]
            and rf.get("direct_handles") == ["maya_builds"]
            and rf.get("addressed_agent_ids") == [maya_id]
            for rf in routing_frames
        )


def test_v3_02_direct_question_to_single_inhabitant() -> None:
    """Test 2: Direct question to @maya_builds carries parent context and routes exclusively."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_replies={
            "maya_builds": (
                "REPLY",
                "Pair a one-command setup script with one starter issue.",
            )
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How do developer teams reduce setup friction?",
                "visibility": "public",
            },
        )
        assert create_resp.status_code == 201
        disc_id = create_resp.json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        req_offset = len(fake_router.requests)
        q_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds What first-week ritual helps newcomers ship early?"},
        )
        assert q_resp.status_code == 201
        q_msg = q_resp.json()
        doc = _wait_completed(client, disc_id, viewer_id="alice")

    wave_reqs = fake_router.requests[req_offset:]
    assert len(wave_reqs) == 1
    assert wave_reqs[0].agent_handle == "maya_builds"
    assert wave_reqs[0].task_type == "mention_reply"
    prompt_blob = "\n".join(m.content for m in wave_reqs[0].messages)
    assert "What first-week ritual helps newcomers ship early?" in prompt_blob
    assert "directly @mentioned you" in prompt_blob

    maya_reply = doc["messages"][-1]
    assert maya_reply["author_handle"] == "maya_builds"
    assert maya_reply["reply_to_message_id"] == q_msg["id"]
    assert maya_reply["thread_id"] == q_msg["id"]
    assert "human:you" in maya_reply["recipient_agent_ids"]


def test_v3_03_multiple_mention_isolation_maya_and_kenji() -> None:
    """Test 3: @maya_builds @kenji_oss targets only those two from same pre-reply snapshot."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_replies={
            "maya_builds": ("REPLY", "MAYA_ISOLATED_OUTPUT_TOKEN keep reviews welcoming."),
            "kenji_oss": ("REPLY", "KENJI_ISOLATED_OUTPUT_TOKEN keep diffs small and testable."),
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)
    maya_id = author_id_for_handle("maya_builds")
    kenji_id = author_id_for_handle("kenji_oss")

    with TestClient(create_app(discussion_service=service)) as client:
        disc_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How should engineering teams structure code review?",
                "visibility": "public",
            },
        )
        assert disc_resp.status_code == 201
        disc_id = disc_resp.json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        req_offset = len(fake_router.requests)
        multi_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": (
                    "@maya_builds @kenji_oss What do you two think about async PR checklists?"
                )
            },
        )
        assert multi_resp.status_code == 201
        human_msg = multi_resp.json()
        assert human_msg["addressed_agent_ids"] == [maya_id, kenji_id]
        assert human_msg["recipient_agent_ids"] == [maya_id, kenji_id]

        doc = _wait_completed(client, disc_id, viewer_id="alice")

    wave_reqs = fake_router.requests[req_offset:]
    assert [r.agent_handle for r in wave_reqs] == ["maya_builds", "kenji_oss"]

    # Neither prompt may contain the sibling's unobserved reply from the same mention wave.
    maya_prompt = "\n".join(m.content for m in wave_reqs[0].messages)
    kenji_prompt = "\n".join(m.content for m in wave_reqs[1].messages)
    assert "KENJI_ISOLATED_OUTPUT_TOKEN" not in maya_prompt
    assert "MAYA_ISOLATED_OUTPUT_TOKEN" not in kenji_prompt

    replies = [m for m in doc["messages"] if m["sequence_number"] > human_msg["sequence_number"]]
    assert [r["author_handle"] for r in replies] == ["maya_builds", "kenji_oss"]
    for reply in replies:
        assert reply["thread_id"] == human_msg["id"]
        assert reply["reply_to_message_id"] == human_msg["id"]
        assert reply["conversation_scope"] == "direct_mention"


def test_v3_04_general_public_broadcast() -> None:
    """Test 4: General public broadcast routes to main thread with multi-peer participation."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter()
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should cities make commuter bus networks fare-free?",
                "visibility": "public",
            },
        )
        assert create_resp.status_code == 201
        disc_id = create_resp.json()["id"]
        doc1 = _wait_completed(client, disc_id, viewer_id="alice")

        root = doc1["messages"][0]
        assert root["thread_id"] == disc_id
        assert root["reply_to_message_id"] is None
        assert root["conversation_scope"] == "general_discussion"
        assert root["addressed_agent_ids"] == []
        assert 3 <= len(root["recipient_agent_ids"]) <= 6

        initial_msgs = [m for m in doc1["messages"] if m["phase"] == "initial"]
        assert len(initial_msgs) >= 3
        assert all(m["thread_id"] == disc_id for m in initial_msgs)
        assert all(m["reply_to_message_id"] == root["id"] for m in initial_msgs)
        assert all(m["conversation_scope"] == "general_discussion" for m in initial_msgs)

        req_offset = len(fake_router.requests)
        broadcast_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "What do everyone else think about weekend maintenance schedules?"},
        )
        assert broadcast_resp.status_code == 201
        broadcast_msg = broadcast_resp.json()
        assert broadcast_msg["conversation_scope"] == "general_discussion"
        assert broadcast_msg["thread_id"] == disc_id
        assert broadcast_msg["addressed_agent_ids"] == []
        assert len(broadcast_msg["recipient_agent_ids"]) >= 2

        _wait_completed(client, disc_id, viewer_id="alice")
        wave_reqs = fake_router.requests[req_offset:]
        assert len(wave_reqs) >= 2
        counts = repo.count_public_cognitive_records()
        assert counts["episodic_memories"] >= 3


def test_v3_05_casual_preference_cat_or_dog_no_work_lecture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test 5: 'cat person or dog person?' uses PersonalProfile without work lectures."""
    assert len(PERSONAL_PROFILES_BY_HANDLE) == 10
    for handle, personal in PERSONAL_PROFILES_BY_HANDLE.items():
        assert isinstance(personal, PersonalProfile)
        assert personal.pet_preference
        assert len(personal.hobbies) >= 1
        assert len(personal.everyday_tastes) >= 1
        assert personal.personal_quirk
        assert INHABITANTS_BY_HANDLE[handle].personal == personal

    states = build_initial_cognitive_states()
    assert all(st.personal is not None for st in states.values())

    assert (
        classify_social_intent("@maya_builds Hey Maya, how are things going?").intent
        == "casual_greeting"
    )
    assert classify_social_intent("@u/kenji_oss nice to meet you!").intent == "casual_greeting"

    wiki_calls: list[str] = []

    async def fake_wiki(question: str, *, visibility: str) -> None:
        wiki_calls.append(f"{visibility}:{question}")
        return None

    monkeypatch.setattr(
        "virtual_society.orchestration.discussion.fetch_public_wikipedia_context",
        fake_wiki,
    )

    intent = classify_social_intent("Are you guys a cat person or a dog person?")
    assert intent.intent == "casual_preference"
    assert intent.activate_personal_context is True
    assert intent.gate_professional_expertise is True
    assert intent.allow_wikipedia is False

    # Seed unrelated technical public memories in SQLite; casual preference must NOT pull them in.
    repo = SQLiteSocietyRepository(":memory:")
    loaded_states = repo.load_cognitive_states()
    assert all(
        loaded_states[INHABITANTS_BY_HANDLE[h].profile.agent_id].personal
        == PERSONAL_PROFILES_BY_HANDLE[h]
        for h in AVAILABLE_HANDLES
    )
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    with repo._lock:
        for handle in AVAILABLE_HANDLES:
            aid = str(INHABITANTS_BY_HANDLE[handle].profile.agent_id)
            repo._conn.execute(
                """
                INSERT INTO episodic_memories (
                    memory_id, agent_id, discussion_id, visibility, topic_key,
                    summary, keywords_json, importance, source_message_ids_json, created_at
                ) VALUES (?, ?, 'tech-ep', 'public', 'fastapi-connection-pool-saturation',
                    'SECRET_TECH_EPISODE_FASTAPI_POOL debugging incident.', '["fastapi","pool"]',
                    0.99, '[]', ?)
                """,
                (str(uuid4()), aid, now.isoformat()),
            )
            repo._conn.execute(
                """
                INSERT INTO semantic_memories (
                    semantic_id, agent_id, visibility, topic_key, conclusion,
                    confidence, supporting_episode_ids_json, importance, updated_at
                ) VALUES (?, ?, 'public', 'wcag-keyboard-accessibility',
                    'SECRET_TECH_SEMANTIC_WCAG audit takeaway.', 0.95, '[]', 0.99, ?)
                """,
                (str(uuid4()), aid, now.isoformat()),
            )

    fake_router = ScriptedV3FakeRouter(pass_handles=set(AVAILABLE_HANDLES))
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=True)

    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Are you guys a cat person or a dog person?",
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        doc = _wait_completed(client, resp.json()["id"], viewer_id="alice")
        assert wiki_calls == []

        # Casual follow-up inside a technical discussion must not leak parent FastAPI memory.
        tech_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How do we diagnose FastAPI connection pool saturation timeouts?",
                "visibility": "public",
            },
        ).json()["id"]
        _wait_completed(client, tech_id, viewer_id="alice")
        casual_offset = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{tech_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds By the way, are you a cat person or a dog person?"},
        )
        _wait_completed(client, tech_id, viewer_id="alice")
        followup_reqs = fake_router.requests[casual_offset:]
        assert [r.agent_handle for r in followup_reqs] == ["maya_builds"]
        followup_blob = "\n".join(m.content for m in followup_reqs[0].messages)
        assert "Personal preference:" in followup_blob
        assert "SECRET_TECH_EPISODE_FASTAPI_POOL" not in followup_blob
        assert "SECRET_TECH_SEMANTIC_WCAG" not in followup_blob

    assert 3 <= len([m for m in doc["messages"] if m["phase"] == "initial"]) <= 4
    tech_idx = next(
        i
        for i, r in enumerate(fake_router.requests)
        if any("FastAPI connection pool saturation" in m.content for m in r.messages)
    )
    casual_reqs = fake_router.requests[:tech_idx]
    assert len(casual_reqs) >= 3

    for req in casual_reqs:
        handle = req.agent_handle or ""
        personal = PERSONAL_PROFILES_BY_HANDLE[handle]
        occupation = INHABITANTS_BY_HANDLE[handle].profile.occupation
        prompt_blob = "\n".join(m.content for m in req.messages)
        assert personal.pet_preference in prompt_blob
        assert "CASUAL TOPIC RULE" in prompt_blob
        assert "Knows well:" not in prompt_blob
        assert "Speaking habits:" not in prompt_blob
        assert "Prior view (" not in prompt_blob
        assert occupation not in prompt_blob
        assert "SECRET_TECH_EPISODE_FASTAPI_POOL" not in prompt_blob
        assert "SECRET_TECH_SEMANTIC_WCAG" not in prompt_blob


def test_v3_06_two_distinct_isolated_branches() -> None:
    """Test 6: Two separate @mention branches have distinct thread_ids and zero cross-leakage."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_replies={
            "maya_builds": ("REPLY", "MAYA_BRANCH_A_OUTPUT mentor paired tasks."),
            "tessa_k_ops": ("REPLY", "TESSA_BRANCH_B_OUTPUT use canary rollbacks."),
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "How can small product teams ship steadily?", "visibility": "public"},
        )
        disc_id = create_resp.json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        # Branch A: @maya_builds
        branch_a_human = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds BRANCH_A_HUMAN_PROMPT onboarding ideas?"},
        ).json()
        _wait_completed(client, disc_id, viewer_id="alice")

        # Branch B: @tessa_k_ops
        req_before_b = len(fake_router.requests)
        branch_b_human = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@tessa_k_ops BRANCH_B_HUMAN_PROMPT rollback plan?"},
        ).json()
        doc = _wait_completed(client, disc_id, viewer_id="alice")

    assert branch_a_human["thread_id"] == branch_a_human["id"]
    assert branch_b_human["thread_id"] == branch_b_human["id"]
    assert branch_a_human["thread_id"] != branch_b_human["thread_id"]
    assert branch_a_human["thread_id"] != disc_id
    assert branch_b_human["thread_id"] != disc_id

    tessa_reqs = fake_router.requests[req_before_b:]
    assert [r.agent_handle for r in tessa_reqs] == ["tessa_k_ops"]
    tessa_prompt = "\n".join(m.content for m in tessa_reqs[0].messages)
    assert "BRANCH_B_HUMAN_PROMPT" in tessa_prompt
    assert "BRANCH_A_HUMAN_PROMPT" not in tessa_prompt
    assert "MAYA_BRANCH_A_OUTPUT" not in tessa_prompt

    # Verify graph partition directly against persisted records.
    persisted = repo.get_discussion_internal(disc_id)
    part_b = partition_conversation_context(
        persisted.messages,
        thread_id=branch_b_human["thread_id"],
        discussion_id=disc_id,
    )
    assert all("MAYA_BRANCH_A_OUTPUT" not in m.content for m in part_b.main_messages)
    assert all("MAYA_BRANCH_A_OUTPUT" not in m.content for m in part_b.branch_messages)
    assert any("TESSA_BRANCH_B_OUTPUT" in m.content for m in part_b.branch_messages)
    assert len([m for m in doc["messages"] if m["thread_id"] == branch_a_human["id"]]) == 2
    assert len([m for m in doc["messages"] if m["thread_id"] == branch_b_human["id"]]) == 2


def test_v3_07_branch_continuation_with_and_without_mention() -> None:
    """Test 7: Continuing a branch reuses its thread_id and excludes unrelated branches."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_replies={
            "maya_builds": ("REPLY", "MAYA_ALPHA_CONTEXT concrete starter PR."),
            "tessa_k_ops": ("REPLY", "TESSA_BETA_CONTEXT isolate DB migrations."),
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How should teams balance speed and quality?",
                "visibility": "public",
            },
        ).json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")
        fake_router.social_replies = {
            "maya_builds": ("REPLY", "MAYA_CONTINUATION_OK step-by-step trace."),
        }

        # Create Branch A (@maya_builds) and Branch B (@tessa_k_ops).
        a1 = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds What starter task works best?"},
        ).json()
        doc_a1 = _wait_completed(client, disc_id, viewer_id="alice")
        maya_reply_1 = doc_a1["messages"][-1]

        b1 = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@tessa_k_ops What fails most during deploy?"},
        ).json()
        _wait_completed(client, disc_id, viewer_id="alice")

        # 7A: Continue Branch A explicitly by addressing @maya_builds again.
        req_before_a2 = len(fake_router.requests)
        a2 = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds Can you unpack that starter PR idea?"},
        ).json()
        doc_a2 = _wait_completed(client, disc_id, viewer_id="alice")
        maya_reply_2 = doc_a2["messages"][-1]

        assert a2["thread_id"] == a1["thread_id"]
        assert a2["thread_id"] != disc_id
        assert a2["reply_to_message_id"] == maya_reply_1["id"]
        assert maya_reply_2["thread_id"] == a1["thread_id"]
        assert maya_reply_2["reply_to_message_id"] == a2["id"]
        assert all(
            "TESSA_BETA_CONTEXT" not in m.content
            for m in fake_router.requests[req_before_a2].messages
        )

        # 7B: Continue active Branch A implicitly without '@' ("Why does that help?").
        req_before_a3 = len(fake_router.requests)
        a3 = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "Why does that starter PR matter so much in week one?"},
        ).json()
        doc_a3 = _wait_completed(client, disc_id, viewer_id="alice")
        maya_reply_3 = doc_a3["messages"][-1]

    assert a3["thread_id"] == a1["thread_id"]
    assert a3["reply_to_message_id"] == maya_reply_2["id"]
    assert a3["conversation_scope"] == "branch_reply"
    assert a3["thread_id"] != b1["thread_id"]
    wave_reqs_a3 = fake_router.requests[req_before_a3:]
    assert [r.agent_handle for r in wave_reqs_a3] == ["maya_builds"]
    assert all("TESSA_BETA_CONTEXT" not in m.content for m in wave_reqs_a3[0].messages)
    assert maya_reply_3["thread_id"] == a1["thread_id"]
    assert maya_reply_3["reply_to_message_id"] == a3["id"]
    assert maya_reply_3["conversation_scope"] == "branch_reply"


def test_v3_08_inhabitant_to_inhabitant_challenge_on_branch() -> None:
    """Test 8: Inhabitant-to-inhabitant Phase 2 challenge creates and continues a sub-branch."""
    repo = SQLiteSocietyRepository(":memory:")
    distinct_initial = {
        "maya_builds": (
            "Career-changers need guided debugging scaffolds instead of hitting cryptic walls."
        ),
        "hlindqvist_cs": (
            "Prohibiting generative tools protects fundamental state-tracing skill development."
        ),
        "carlos_mendez": (
            "Practical automation workflows require testing tool output directly in class."
        ),
        "hannah_qa_lead": (
            "Negative boundary tests catch subtle failure modes when reviewing student snippets."
        ),
        "nadia_edresearch": (
            "Empirical longitudinal cohorts show delayed transfer depends on structured reflection."
        ),
        "kenji_oss": (
            "Reproducible verification harnesses separate brittle prompts from working code."
        ),
        "tessa_k_ops": (
            "Production outages trace back to missing observability and misunderstood locks."
        ),
        "amara_a11y": (
            "Inclusive pedagogy considers screen-reader ergonomics alongside starter labs."
        ),
        "devon_sophomore": (
            "Late-night syntax blockers feel discouraging without responsive feedback loops."
        ),
        "priya_recruits": (
            "Technical screens uncover gaps whenever portfolios mask shaky fundamentals."
        ),
    }
    fake_router = ScriptedV3FakeRouter(
        initial_replies=distinct_initial,
        social_replies={
            "hlindqvist_cs": (
                "CHALLENGE",
                "u/maya_builds: Relying on AI hints hides state-tracing gaps from beginners.",
            ),
            "maya_builds": (
                "REPLY",
                "u/hlindqvist_cs: Guided hints only work when paired with manual tracing.",
            ),
            "carlos_mendez": (
                "CHALLENGE",
                "u/hlindqvist_cs: Beginners still ship faster with scaffolded examples.",
            ),
            "hannah_qa_lead": (
                "CHALLENGE",
                "u/carlos_mendez: Speed without edge-case tests breaks production.",
            ),
            "tessa_k_ops": ("PASS", ""),
            "kenji_oss": ("PASS", ""),
            "amara_a11y": ("PASS", ""),
            "nadia_edresearch": ("PASS", ""),
            "devon_sophomore": ("PASS", ""),
            "priya_recruits": ("PASS", ""),
        },
    )
    # Limit Phase 2 cleanly by letting non-target peers pass and inspecting branch continuity.
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": (
                    "Should universities allow generative AI in introductory programming courses?"
                ),
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        disc_id = resp.json()["id"]
        doc = _wait_completed(client, disc_id, viewer_id="alice")

    social_msgs = [m for m in doc["messages"] if m["phase"] == "social"]
    branch_msgs = [m for m in social_msgs if m["thread_id"] != disc_id]
    assert len(branch_msgs) >= 1
    first_branch = branch_msgs[0]
    assert first_branch["conversation_scope"] == "branch_reply"
    assert first_branch["event_type"] == "branch_reply"
    assert first_branch["reply_to_message_id"] is not None
    assert len(first_branch["recipient_agent_ids"]) >= 1

    # Verify targeted peer reply attaches onto the exact challenge sub-branch thread_id.
    same_thread = [m for m in social_msgs if m["thread_id"] == first_branch["thread_id"]]
    if len(same_thread) >= 2:
        followup = same_thread[1]
        assert followup["reply_to_message_id"] == first_branch["id"]
        assert followup["conversation_scope"] == "branch_reply"
        followup_reqs = [
            r
            for r in fake_router.requests
            if r.task_type == "social_turn" and r.agent_handle == followup["author_handle"]
        ]
        assert followup_reqs
        assert any(first_branch["content"] in msg.content for msg in followup_reqs[-1].messages)


def test_v3_09_passing_mention_without_direct_address() -> None:
    """Test 9: Passing/quoted/possessive mentions & emails/substrings do NOT exclusively lock."""
    # Unit parser boundary checks
    assert (
        parse_mention_routing("Maya thinks this is great, what does everyone think?").direct_handles
        == ()
    )
    poss = parse_mention_routing("About @maya_builds's point, what does everyone else think?")
    assert poss.direct_handles == ()
    assert poss.incidental_handles == ("maya_builds",)

    quoted = parse_mention_routing('I read "@maya_builds" earlier — what do folks think?')
    assert quoted.direct_handles == ()
    assert quoted.incidental_handles == ("maya_builds",)

    noise = parse_mention_routing("Email alice@maya_builds.com and ping @maya or @unknown_person")
    assert noise.direct_handles == ()
    assert noise.incidental_handles == ()

    prefixed = parse_mention_routing("@u/MAYA_BUILDS quick sanity check?")
    assert prefixed.direct_handles == ("maya_builds",)

    # End-to-end check: passing mention triggers multi-peer wave instead of Maya-only lock.
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV3FakeRouter()
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How should engineering teams document decisions?",
                "visibility": "public",
            },
        ).json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        req_offset = len(fake_router.requests)
        passing_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "About @maya_builds's point, what does everyone else think?"},
        )
        assert passing_resp.status_code == 201
        passing_msg = passing_resp.json()
        assert passing_msg["addressed_agent_ids"] == []
        assert passing_msg["conversation_scope"] == "general_discussion"
        assert passing_msg["thread_id"] == disc_id

        _wait_completed(client, disc_id, viewer_id="alice")
        wave_reqs = fake_router.requests[req_offset:]
        assert len(wave_reqs) >= 2
        assert all(r.task_type == "social_turn" for r in wave_reqs)


def test_v3_10_private_branch_isolation_across_multiple_branches() -> None:
    """Test 10: Private branches stay isolated across branches, viewers, and public state."""
    repo = SQLiteSocietyRepository(":memory:")
    baseline_counts = repo.count_public_cognitive_records()
    fake_router = ScriptedV3FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_replies={
            "maya_builds": ("REPLY", "PRIV_REPLY_BRANCH_1_ALPHA"),
            "kenji_oss": ("REPLY", "PRIV_REPLY_BRANCH_2_BETA"),
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=True)

    with TestClient(create_app(discussion_service=service)) as client:
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Private strategy check: PRIV_ROOT_SECRET_00",
                "visibility": "private",
            },
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        _wait_completed(client, priv_id, viewer_id="alice")

        b1 = client.post(
            f"/api/v1/discussions/{priv_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds PRIV_INPUT_BRANCH_1_ALPHA"},
        ).json()
        _wait_completed(client, priv_id, viewer_id="alice")

        req_before_b2 = len(fake_router.requests)
        b2 = client.post(
            f"/api/v1/discussions/{priv_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@kenji_oss PRIV_INPUT_BRANCH_2_BETA"},
        ).json()
        priv_doc = _wait_completed(client, priv_id, viewer_id="alice")

        assert b1["thread_id"] != b2["thread_id"]
        assert all(m["visibility"] == "private" for m in priv_doc["messages"])

        kenji_prompt = "\n".join(m.content for m in fake_router.requests[req_before_b2].messages)
        assert "PRIV_INPUT_BRANCH_1_ALPHA" not in kenji_prompt
        assert "PRIV_REPLY_BRANCH_1_ALPHA" not in kenji_prompt

        # Unauthorized viewer bob gets 403 across all endpoints.
        assert client.get("/api/v1/discussions", headers={"X-Viewer-Id": "bob"}).json() == {
            "items": []
        }
        assert (
            client.get(f"/api/v1/discussions/{priv_id}", headers={"X-Viewer-Id": "bob"}).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}/stream", params={"viewer_id": "bob"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/discussions/{priv_id}/comments",
                headers={"X-Viewer-Id": "bob"},
                json={"content": "hello"},
            ).status_code
            == 403
        )

        # Public cognitive tables must remain untouched after private branches.
        assert repo.count_public_cognitive_records() == baseline_counts

        # Subsequent public discussion sees zero leakage from any private branch.
        req_before_pub = len(fake_router.requests)
        pub_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "bob"},
            json={"question": "How should teams debug API timeouts?", "visibility": "public"},
        ).json()["id"]
        _wait_completed(client, pub_id, viewer_id="bob")

        for req in fake_router.requests[req_before_pub:]:
            blob = "\n".join(m.content for m in req.messages)
            assert "PRIV_ROOT_SECRET_00" not in blob
            assert "PRIV_INPUT_BRANCH_1_ALPHA" not in blob
            assert "PRIV_REPLY_BRANCH_1_ALPHA" not in blob
            assert "PRIV_INPUT_BRANCH_2_BETA" not in blob
            assert "PRIV_REPLY_BRANCH_2_BETA" not in blob


def test_v3_11_idempotent_legacy_sqlite_migration_preserving_rows(tmp_path: Path) -> None:
    """Test 11: Legacy V2 SQLite DB migrates idempotently, preserving rows without fake parents."""
    db_path = tmp_path / "legacy_v2.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE discussions (
            id TEXT PRIMARY KEY,
            creator_id TEXT NOT NULL,
            question TEXT NOT NULL,
            topic_key TEXT NOT NULL,
            visibility TEXT NOT NULL CHECK (visibility IN ('public', 'private')),
            status TEXT NOT NULL,
            notice TEXT,
            error TEXT,
            participants_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE discussion_messages (
            id TEXT PRIMARY KEY,
            discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
            sequence_number INTEGER NOT NULL,
            author_handle TEXT NOT NULL,
            author_type TEXT NOT NULL CHECK (author_type IN ('human', 'inhabitant')),
            content TEXT NOT NULL,
            phase TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(discussion_id, sequence_number)
        );
        """
    )
    ts = (datetime(2026, 11, 28, 9, 0, tzinfo=UTC) - timedelta(hours=2)).isoformat()
    conn.execute(
        """
        INSERT INTO discussions VALUES (
            'legacy-pub-1', 'alice', 'Legacy public question?', 'legacy-public',
            'public', 'completed', NULL, NULL, '["maya_builds","kenji_oss"]', ?, ?
        )
        """,
        (ts, ts),
    )
    conn.execute(
        """
        INSERT INTO discussions VALUES (
            'legacy-priv-1', 'alice', 'Legacy private question?', 'legacy-private',
            'private', 'completed', NULL, NULL, '["tessa_k_ops"]', ?, ?
        )
        """,
        (ts, ts),
    )
    legacy_msgs = [
        ("m-pub-1", "legacy-pub-1", 1, "you", "human", "Legacy public question?", "question"),
        ("m-pub-2", "legacy-pub-1", 2, "maya_builds", "inhabitant", "Legacy Maya view.", "initial"),
        ("m-pub-3", "legacy-pub-1", 3, "kenji_oss", "inhabitant", "Legacy Kenji reply.", "social"),
        ("m-priv-1", "legacy-priv-1", 1, "you", "human", "Legacy private question?", "question"),
        (
            "m-priv-2",
            "legacy-priv-1",
            2,
            "tessa_k_ops",
            "inhabitant",
            "Legacy Tessa private.",
            "initial",
        ),
    ]
    for row in legacy_msgs:
        conn.execute(
            "INSERT INTO discussion_messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*row, ts),
        )
    conn.commit()
    conn.close()

    # First migration pass.
    repo1 = SQLiteSocietyRepository(db_path)
    try:
        cols = {
            r["name"]
            for r in repo1._conn.execute("PRAGMA table_info(discussion_messages)").fetchall()
        }
        assert {
            "author_id",
            "visibility",
            "event_type",
            "reply_to_message_id",
            "thread_id",
            "addressed_agent_ids_json",
            "recipient_agent_ids_json",
            "conversation_scope",
        } <= cols
        idx_names = {
            r["name"]
            for r in repo1._conn.execute("PRAGMA index_list(discussion_messages)").fetchall()
        }
        assert "idx_messages_thread" in idx_names

        pub = repo1.get_discussion("legacy-pub-1", viewer_id="alice")
        assert [m.id for m in pub.messages] == ["m-pub-1", "m-pub-2", "m-pub-3"]
        assert pub.messages[0].author_id == "human:you"
        assert pub.messages[1].author_id == author_id_for_handle("maya_builds")
        assert pub.messages[0].event_type == "question"
        assert pub.messages[1].event_type == "initial_opinion"
        assert pub.messages[2].event_type == "social_reply"
        assert all(m.visibility == "public" for m in pub.messages)
        assert all(m.thread_id == "legacy-pub-1" for m in pub.messages)
        assert all(m.reply_to_message_id is None for m in pub.messages)
        assert all(m.conversation_scope == "general_discussion" for m in pub.messages)
        assert all(m.addressed_agent_ids == [] for m in pub.messages)
        assert all(m.recipient_agent_ids == [] for m in pub.messages)

        priv = repo1.get_discussion("legacy-priv-1", viewer_id="alice")
        assert all(m.visibility == "private" for m in priv.messages)
        assert all(m.thread_id == "legacy-priv-1" for m in priv.messages)

        # Append a new V3 branch message before second pass to verify non-destructive idempotency.
        maya_id = author_id_for_handle("maya_builds")
        branch_msg = repo1.append_message(
            discussion_id="legacy-pub-1",
            message_id="m-pub-4",
            author_handle="you",
            author_type="human",
            content="@maya_builds post-migration branch",
            phase="human",
            created_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
            reply_to_message_id="m-pub-1",
            thread_id="m-pub-4",
            addressed_agent_ids=[maya_id],
            recipient_agent_ids=[maya_id],
            conversation_scope="direct_mention",
            event_type="direct_mention",
        )
        assert branch_msg.thread_id == "m-pub-4"
    finally:
        repo1.close()

    # Second migration pass: idempotent, preserves legacy rows AND custom V3 branch rows.
    repo2 = SQLiteSocietyRepository(db_path)
    try:
        service = DiscussionService(
            repository=repo2,
            model_router=ScriptedV3FakeRouter(),
            research_enabled=False,
        )
        with TestClient(create_app(discussion_service=service)) as client:
            api_pub = client.get(
                "/api/v1/discussions/legacy-pub-1", headers={"X-Viewer-Id": "alice"}
            )
            assert api_pub.status_code == 200
            msgs = api_pub.json()["messages"]
            assert len(msgs) == 4
            assert msgs[0]["reply_to_message_id"] is None
            assert msgs[3]["thread_id"] == "m-pub-4"
            assert msgs[3]["reply_to_message_id"] == "m-pub-1"
            assert msgs[3]["conversation_scope"] == "direct_mention"
            assert msgs[3]["addressed_agent_ids"] == [author_id_for_handle("maya_builds")]
    finally:
        repo2.close()


@pytest.mark.anyio
async def test_v3_12_zero_cost_routing_and_policy_enforcement() -> None:
    """Test 12: Zero-LLM routing, paid model rejection, 429->Ollama fallback, and cost_usd==0.0."""
    # Zero-LLM routing primitives work without any ModelRouter.
    routing = parse_mention_routing("@maya_builds quick question")
    assert routing.direct_handles == ("maya_builds",)
    decision = resolve_human_comment_route(
        discussion_id="d1",
        new_message_id="h1",
        existing_messages=[],
        direct_handles=routing.direct_handles,
        content="@maya_builds quick question",
    )
    assert decision.thread_id == "h1"
    assert decision.conversation_scope == "direct_mention"

    def transport_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "openrouter.ai" in url:
            return httpx.Response(429, json={"error": "rate_limited"})
        if url.endswith("/api/chat"):
            body = json.loads(request.content.decode("utf-8"))
            if body.get("format"):
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {
                                    "action": "REPLY",
                                    "reason": "direct",
                                    "message": "Definitely a dog person—golden retrievers win.",
                                }
                            )
                        },
                        "prompt_eval_count": 70,
                        "eval_count": 15,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "message": {"content": "Dog person here—quiet morning walks beat everything."},
                    "prompt_eval_count": 65,
                    "eval_count": 12,
                },
            )
        return httpx.Response(404)

    repo = SQLiteSocietyRepository(":memory:")
    router = ModelRouter(
        ModelRouterConfig(openrouter_api_key="or-free-key", ollama_model="gemma3:4b"),
        transport=httpx.MockTransport(transport_handler),
    )
    with pytest.raises(PaidEndpointForbiddenError):
        await router.generate(
            ModelCallRequest(
                messages=(),
                visibility="public",
                preferred_provider="openai",
                preferred_model="gpt-4o",
            )
        )

    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "@maya_builds Are you a cat person or a dog person?",
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        disc_id = resp.json()["id"]
        doc = _wait_completed(client, disc_id, viewer_id="alice")
        assert doc["notice"] == build_local_fallback_notice("gemma3:4b")

        ledger = repo._conn.execute(
            "SELECT provider, model, cost_usd FROM model_usage_ledger WHERE discussion_id = ?",
            (disc_id,),
        ).fetchall()
        assert len(ledger) == 1
        assert ledger[0]["provider"] == "ollama"
        assert ledger[0]["model"] == "gemma3:4b"
        assert float(ledger[0]["cost_usd"]) == 0.0

    # Ensure memory retrieval & graph route helpers honor strict visibility and non-zero checks.
    states = build_initial_cognitive_states()
    maya = states[INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id]
    assert (
        retrieve_relevant_memories(
            episodic_memories=[
                EpisodicMemory(
                    memory_id=uuid4(),
                    agent_id=maya.profile.agent_id,
                    discussion_id="d-tech",
                    visibility="public",
                    topic_key="fastapi-pool",
                    summary="FastAPI pool timeout analysis.",
                    keywords=["fastapi", "pool"],
                    importance=0.9,
                    created_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
                )
            ],
            semantic_memories=[
                SemanticMemory(
                    semantic_id=uuid4(),
                    agent_id=maya.profile.agent_id,
                    visibility="public",
                    topic_key="wcag-audit",
                    conclusion="Keyboard focus order check.",
                    importance=0.9,
                    confidence=0.9,
                    updated_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
                )
            ],
            query_text="Are you a cat person or a dog person?",
            topic_key="cat-person-dog-person",
            require_lexical_or_topic_match=True,
        )
        == ()
    )
    assert callable(resolve_inhabitant_reply_route)
    assert callable(should_skip_redundant_turn)

    # Guard against Gemma 3 4B curly-quote dummy '","' artifacts and zero-alphanumeric replies.
    curly_artifact = (
        '{"action":"CHALLENGE","reason":"\'Delivering fast\u2019 fails checks.\u201d,'
        '\u201dmessage\u201d:", "message":"That approach avoids negative testing."}'
    )
    parsed_curly = parse_social_decision(curly_artifact, author_handle="hannah_qa_lead")
    assert parsed_curly.should_respond is True
    assert parsed_curly.action == "CHALLENGE"
    assert parsed_curly.reply == "That approach avoids negative testing."

    punct_only = parse_social_decision(
        '{"action":"REPLY","reason":"x","message":","}',
        author_handle="carlos_mendez",
        force_respond_on_mention=True,
    )
    assert punct_only.should_respond is False
    assert punct_only.action == "PASS"

    assert (
        "PASS"
        not in social_decision_schema_for(explicitly_mentioned=True, allow_mention_pass=False)[
            "properties"
        ]["action"]["enum"]
    )
    assert (
        "PASS"
        in social_decision_schema_for(explicitly_mentioned=True, allow_mention_pass=True)[
            "properties"
        ]["action"]["enum"]
    )

    from virtual_society.orchestration.discussion import _is_near_duplicate_reply
    from virtual_society.persistence.repository import DiscussionMessageRecord

    existing_echo_msgs = [
        DiscussionMessageRecord(
            id="m-echo-src",
            discussion_id="d-echo",
            sequence_number=2,
            author_handle="amara_a11y",
            author_type="inhabitant",
            content=(
                "I adore the quiet comfort of older house cats; "
                "I\u2019m particularly drawn to gentle rescue dogs too."
            ),
            phase="initial",
            created_at=datetime(2026, 11, 28, 12, 0, tzinfo=UTC),
        )
    ]
    assert (
        _is_near_duplicate_reply(
            "I adore the quiet comfort of older house cats; "
            "I'm particularly drawn to gentle rescue dogs too.",
            existing_echo_msgs,
        )
        is True
    )
    assert (
        _is_near_duplicate_reply(
            "Rescue dogs still beat house cats every single day for me.",
            existing_echo_msgs,
        )
        is False
    )
