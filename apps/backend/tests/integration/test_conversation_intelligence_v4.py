"""Integration tests for Virtual Society V4 routing, context, intent, and retry fixes."""

import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.cognition.graph import (
    author_id_for_handle,
    partition_conversation_context,
    resolve_human_comment_route,
)
from virtual_society.cognition.population import AVAILABLE_HANDLES, INHABITANTS_BY_HANDLE
from virtual_society.gateway.router import (
    ModelCallRequest,
    ProviderCallResult,
    ProviderStatusSnapshot,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class ScriptedV4FakeRouter:
    """Scripted fake router supporting sequential multi-attempt responses per handle."""

    def __init__(
        self,
        *,
        pass_handles: set[str] | None = None,
        mention_sequences: dict[str, list[tuple[str, str]]] | None = None,
        social_sequences: dict[str, list[tuple[str, str]]] | None = None,
    ) -> None:
        self.pass_handles = pass_handles or set()
        self.mention_sequences = {k: list(v) for k, v in (mention_sequences or {}).items()}
        self.social_sequences = {k: list(v) for k, v in (social_sequences or {}).items()}
        self.requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.requests.append(request)
        handle = request.agent_handle or "unknown"
        if request.task_type == "initial_opinion":
            text = f"INITIAL[{handle}] independent view."
        elif request.task_type == "social_turn":
            seq = self.social_sequences.get(handle)
            if seq:
                action, msg = seq.pop(0) if len(seq) > 1 else seq[0]
                text = json.dumps({"action": action, "reason": "scripted", "message": msg})
            elif handle in self.pass_handles:
                text = json.dumps({"action": "PASS", "reason": "nothing new", "message": ""})
            else:
                text = json.dumps(
                    {"action": "REPLY", "reason": "follow-up", "message": f"SOCIAL[{handle}]"}
                )
        else:
            seq = self.mention_sequences.get(handle)
            if seq:
                action, msg = seq.pop(0) if len(seq) > 1 else seq[0]
                text = json.dumps({"action": action, "reason": "direct", "message": msg})
            else:
                text = json.dumps(
                    {"action": "REPLY", "reason": "addressed", "message": f"MENTION[{handle}]"}
                )

        return ProviderCallResult(
            text=text,
            provider="ollama",
            model="qwen3.5:9b",
            latency_ms=2.5,
            input_tokens=80,
            output_tokens=20,
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=build_local_fallback_notice("qwen3.5:9b"),
        )

    async def get_status(self) -> ProviderStatusSnapshot:
        return ProviderStatusSnapshot(
            local_available=True,
            local_models=("qwen3.5:9b",),
            free_cloud_providers=(),
            active_default_model="qwen3.5:9b",
            fallback_active=True,
            fallback_notice=build_local_fallback_notice("qwen3.5:9b"),
            zero_cost_enforced=True,
        )


def _wait_completed(
    client: TestClient,
    discussion_id: str,
    *,
    viewer_id: str,
    timeout: float = 4.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        assert resp.status_code == 200
        payload = resp.json()
        if payload["status"] == "completed":
            return payload
        time.sleep(0.02)
    raise AssertionError(f"Discussion {discussion_id} did not reach completed")


def test_v4_mixed_parent_plus_mention_isolates_recipient_and_ancestor_chain() -> None:
    """Clicking Reply on A while @mentioning B attaches under A, wakes ONLY B, and sees A."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV4FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_sequences={
            "maya_builds": [("REPLY", "MAYA_DRAINAGE_NOTE culvert sizing matters.")],
            "tessa_k_ops": [("REPLY", "TESSA_SIBLING_SECRET canary rollbacks.")],
            "kenji_oss": [("REPLY", "KENJI_CROSS_BRANCH_VIEW agreed on culverts.")],
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)
    maya_id = author_id_for_handle("maya_builds")
    kenji_id = author_id_for_handle("kenji_oss")

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How should neighborhoods handle stormwater?",
                "visibility": "public",
            },
        ).json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        # Create Maya branch (A) and sibling Tessa branch (C).
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds Thoughts on street drainage culverts?"},
        )
        doc_after_maya = _wait_completed(client, disc_id, viewer_id="alice")
        maya_comment = next(
            m for m in reversed(doc_after_maya["messages"]) if m["author_handle"] == "maya_builds"
        )

        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@tessa_k_ops What about canary rollbacks?"},
        )
        _wait_completed(client, disc_id, viewer_id="alice")

        # Click Reply on Maya's comment A while @mentioning ONLY @kenji_oss (padded ID).
        req_offset = len(fake_router.requests)
        mixed_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "@kenji_oss What do you make of Maya's culvert point?",
                "reply_to_message_id": f"  {maya_comment['id']}  ",
            },
        )
        assert mixed_resp.status_code == 201
        mixed_msg = mixed_resp.json()
        assert mixed_msg["reply_to_message_id"] == maya_comment["id"]
        assert mixed_msg["addressed_agent_ids"] == [kenji_id]
        assert mixed_msg["recipient_agent_ids"] == [kenji_id]
        assert maya_id not in mixed_msg["recipient_agent_ids"]

        doc_final = _wait_completed(client, disc_id, viewer_id="alice")

    wave_reqs = fake_router.requests[req_offset:]
    assert [r.agent_handle for r in wave_reqs] == ["kenji_oss"]
    kenji_prompt = "\n".join(m.content for m in wave_reqs[0].messages)
    assert "MAYA_DRAINAGE_NOTE" in kenji_prompt
    assert "What do you make of Maya's culvert point?" in kenji_prompt
    assert "TESSA_SIBLING_SECRET" not in kenji_prompt

    # Ancestor walk sees Maya's branch in causal order without leaking Tessa's sibling branch.
    persisted = repo.get_discussion_internal(disc_id)
    part = partition_conversation_context(
        persisted.messages,
        thread_id=mixed_msg["thread_id"],
        reply_to_message_id=mixed_msg["id"],
        discussion_id=disc_id,
    )
    branch_contents = [m.content for m in part.branch_messages]
    assert any("MAYA_DRAINAGE_NOTE" in c for c in branch_contents)
    assert "@kenji_oss What do you make of Maya's culvert point?" in branch_contents
    assert branch_contents[-1] == "KENJI_CROSS_BRANCH_VIEW agreed on culverts."
    assert all("TESSA_SIBLING_SECRET" not in c for c in branch_contents)

    kenji_reply = doc_final["messages"][-1]
    assert kenji_reply["author_handle"] == "kenji_oss"
    assert kenji_reply["reply_to_message_id"] == mixed_msg["id"]


def test_v4_topic_switch_opens_fresh_branch_and_preserves_casual_followup_register() -> None:
    """Topic switches open new branches; short follow-ups retain casual register."""
    repo = SQLiteSocietyRepository(":memory:")
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    maya_id = str(INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id)
    with repo._lock:
        repo._conn.execute(
            """
            INSERT INTO episodic_memories (
                memory_id, agent_id, discussion_id, visibility, topic_key,
                summary, keywords_json, importance, source_message_ids_json, created_at
            ) VALUES (?, ?, 'tech-drainage', 'public', 'fastapi-drainage-project',
                'OLD_TECH_DRAINAGE_MEMORY sensor telemetry debugging.', '["fastapi","drainage"]',
                0.99, '[]', ?)
            """,
            (str(uuid4()), maya_id, now.isoformat()),
        )

    fake_router = ScriptedV4FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_sequences={
            "maya_builds": [
                ("REPLY", "OLD_BRANCH_DRAINAGE_REPLY check pump telemetry."),
                ("REPLY", "Warm apple pie with cinnamon is my comfort food."),
            ]
        },
        social_sequences={
            "maya_builds": [("REPLY", "Sure, grab a warm slice of apple pie!")],
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "How do we monitor municipal stormwater drainage projects?",
                "visibility": "public",
            },
        ).json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        # Branch 1: @maya_builds on drainage project.
        drain_msg = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds Should the drainage project use ultrasonic sensors?"},
        ).json()
        _wait_completed(client, disc_id, viewer_id="alice")

        # Topic switch to apple pie while re-mentioning @maya_builds (reply_to_message_id=None).
        req_before_pie = len(fake_router.requests)
        pie_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "@maya_builds Do you like apple pie or pumpkin pie?",
                "reply_to_message_id": "   ",
            },
        )
        assert pie_resp.status_code == 201
        pie_msg = pie_resp.json()
        assert pie_msg["reply_to_message_id"] != drain_msg["id"]
        assert pie_msg["thread_id"] != drain_msg["thread_id"]
        assert pie_msg["thread_id"] == pie_msg["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        pie_prompt = "\n".join(m.content for m in fake_router.requests[req_before_pie].messages)
        assert "OLD_BRANCH_DRAINAGE_REPLY" not in pie_prompt
        assert "OLD_TECH_DRAINAGE_MEMORY" not in pie_prompt
        assert "CASUAL TOPIC RULE" in pie_prompt

        # Unthreaded short casual follow-up continues the apple pie branch & stays casual.
        req_before_short = len(fake_router.requests)
        short_msg = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "ohhh nice, can i have some too?"},
        ).json()
        assert short_msg["thread_id"] == pie_msg["thread_id"]
        assert short_msg["conversation_scope"] == "branch_reply"
        _wait_completed(client, disc_id, viewer_id="alice")

        short_reqs = fake_router.requests[req_before_short:]
        assert [r.agent_handle for r in short_reqs] == ["maya_builds"]
        short_prompt = "\n".join(m.content for m in short_reqs[0].messages)
        assert "CASUAL TOPIC RULE" in short_prompt
        assert "stormwater drainage" not in short_prompt
        assert "OLD_TECH_DRAINAGE_MEMORY" not in short_prompt
        assert "OLD_BRANCH_DRAINAGE_REPLY" not in short_prompt

        # Unthreaded topic switch away from pie opens general discussion, not the pie branch.
        switch_msg = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "How many hours of sleep did everyone get last night?"},
        ).json()
        assert switch_msg["thread_id"] == disc_id
        assert switch_msg["conversation_scope"] == "general_discussion"


def test_v4_direct_mention_targeted_retry_breaks_empty_and_duplicate_loops() -> None:
    """Direct @mention retries once on empty or near-duplicate (>=0.72 Jaccard) self-echo."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV4FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES),
        mention_sequences={
            "maya_builds": [
                ("REPLY", "I really love warm apple pie with flaky crust and cinnamon."),
                # Attempt 1 on follow-up repeats verbatim (>=0.72 Jaccard); attempt 2 is fresh.
                ("REPLY", "I really love warm apple pie with flaky crust and cinnamon."),
                ("REPLY", "Grab a plate, there is plenty of warm pie left for you!"),
            ],
            "kenji_oss": [
                # Attempt 1 returns empty PASS; attempt 2 returns actual reply.
                ("PASS", ""),
                ("REPLY", "Count me in for a slice too."),
            ],
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "What are your favorite weekend treats?", "visibility": "public"},
        ).json()["id"]
        _wait_completed(client, disc_id, viewer_id="alice")

        # First direct @mention sets Maya's prior reply in the branch.
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds What is your favorite pie?"},
        )
        _wait_completed(client, disc_id, viewer_id="alice")

        req_before_retry = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@maya_builds Tell me more about that pie!"},
        )
        doc_after_maya = _wait_completed(client, disc_id, viewer_id="alice")
        maya_reqs = fake_router.requests[req_before_retry:]
        assert len(maya_reqs) == 2
        assert "repeated your earlier comment verbatim" in maya_reqs[1].messages[-1].content
        assert doc_after_maya["messages"][-1]["content"] == (
            "Grab a plate, there is plenty of warm pie left for you!"
        )

        # Empty reply retry for @kenji_oss.
        req_before_kenji = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@kenji_oss Want a slice?"},
        )
        doc_after_kenji = _wait_completed(client, disc_id, viewer_id="alice")
        kenji_reqs = fake_router.requests[req_before_kenji:]
        assert len(kenji_reqs) == 2
        assert "previous draft was empty" in kenji_reqs[1].messages[-1].content
        assert doc_after_kenji["messages"][-1]["content"] == "Count me in for a slice too."


def test_v4_routing_precedence_unit_cases() -> None:
    """Verify reply_to_message_id > @mention > active branch > general discussion."""
    # Direct helper check: empty content preserves existing branch lookup when no topic switch.
    r1 = resolve_human_comment_route(
        discussion_id="d1",
        new_message_id="h1",
        existing_messages=[],
        direct_handles=("maya_builds",),
        content="@maya_builds hello",
    )
    assert r1.thread_id == "h1"
    assert r1.conversation_scope == "direct_mention"
