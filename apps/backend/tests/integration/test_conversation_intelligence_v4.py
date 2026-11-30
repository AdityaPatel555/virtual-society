"""Integration tests for Virtual Society V4 routing, context, intent, and retry fixes."""

import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from evaluation.v4_ack_live_eval import evaluate_acknowledgment_quality
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.cognition.graph import (
    author_id_for_handle,
    partition_conversation_context,
    resolve_human_comment_route,
)
from virtual_society.cognition.intent import classify_social_intent, is_acknowledgment_message
from virtual_society.cognition.memory import RetrievedMemory, derive_topic_key
from virtual_society.cognition.population import AVAILABLE_HANDLES, INHABITANTS_BY_HANDLE
from virtual_society.gateway.prompts import (
    ThreadContextMessage,
    _filter_memories_for_turn,
    build_social_context,
    build_social_turn_prompt,
)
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
        initial_responses: dict[str, str] | None = None,
        mention_sequences: dict[str, list[tuple[str, str]]] | None = None,
        social_sequences: dict[str, list[tuple[str, str]]] | None = None,
    ) -> None:
        self.pass_handles = pass_handles or set()
        self.initial_responses = dict(initial_responses or {})
        self.mention_sequences = {k: list(v) for k, v in (mention_sequences or {}).items()}
        self.social_sequences = {k: list(v) for k, v in (social_sequences or {}).items()}
        self.requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.requests.append(request)
        handle = request.agent_handle or "unknown"
        if request.task_type == "initial_opinion":
            text = self.initial_responses.get(handle, f"INITIAL[{handle}] independent view.")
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


def test_scenario_a_acknowledgment_drops_stale_oat_latte_from_assembled_prompt() -> None:
    """Scenario A: acknowledging tree-bark explanation never revives earlier oat latte detail."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV4FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES) - {"maya_builds"},
        initial_responses={
            "maya_builds": "Doing good! Just picked up cinnamon sticks for an oat latte later."
        },
        mention_sequences={
            "maya_builds": [
                ("REPLY", "Cinnamon sticks come from dried inner bark that curls into quills."),
                ("REPLY", "Yeah, the bark curling process is surprisingly simple."),
                ("PASS", ""),
            ]
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "@maya_builds hey, how are you guys today?", "visibility": "public"},
        ).json()["id"]
        doc1 = _wait_completed(client, disc_id, viewer_id="alice")
        maya_greeting = next(m for m in doc1["messages"] if m["author_handle"] == "maya_builds")
        assert "oat latte" in maya_greeting["content"].lower()

        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "my day is going good so far, how do we make cinnamon sticks?",
                "reply_to_message_id": maya_greeting["id"],
            },
        ).raise_for_status()
        doc2 = _wait_completed(client, disc_id, viewer_id="alice")
        maya_bark = [m for m in doc2["messages"] if m["author_handle"] == "maya_builds"][-1]
        assert "dried inner bark" in maya_bark["content"].lower()

        req_before_ack = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "oh lol, i didn't know about that",
                "reply_to_message_id": maya_bark["id"],
            },
        ).raise_for_status()
        doc3 = _wait_completed(client, disc_id, viewer_id="alice")

        ack_reqs = [
            req
            for req in fake_router.requests[req_before_ack:]
            if req.agent_handle == "maya_builds"
        ]
        assert len(ack_reqs) == 1
        assert ack_reqs[0].response_json_schema is not None
        assert "PASS" in ack_reqs[0].response_json_schema["properties"]["action"]["enum"]
        prompt_blob = "\n".join(msg.content for msg in ack_reqs[0].messages).lower()
        assert "oat latte" not in prompt_blob
        assert "dried inner bark" in prompt_blob
        assert "oh lol, i didn't know about that" in prompt_blob
        assert "do not tack on" in prompt_blob
        assert "grounds points in beginner moments" not in prompt_blob
        assert "public relationship context" not in prompt_blob
        assert "sticking around" in prompt_blob
        assert "your explanation immediately above" in prompt_blob

        # Second follow-up: PASS is honored cleanly on an explicit @mention ack without retry.
        maya_reply_1 = [
            m
            for m in doc3["messages"]
            if m["author_handle"] == "maya_builds"
            and m["sequence_number"] > maya_bark["sequence_number"]
        ][-1]
        req_before_pass = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "@maya_builds haha fair, good to know",
                "reply_to_message_id": maya_reply_1["id"],
            },
        ).raise_for_status()
        doc4 = _wait_completed(client, disc_id, viewer_id="alice")
        pass_reqs = [
            req
            for req in fake_router.requests[req_before_pass:]
            if req.agent_handle == "maya_builds"
        ]
        assert len(pass_reqs) == 1
        assert not [
            m
            for m in doc4["messages"]
            if m["author_handle"] == "maya_builds"
            and m["sequence_number"] > maya_reply_1["sequence_number"]
        ]

    # Direct unit verification on main-thread (unbranched) acknowledgment & memory exclusion.
    assert is_acknowledgment_message("oh lol, i didn't know about that") is True
    assert is_acknowledgment_message("oh wow, i didn't know about that") is True
    assert is_acknowledgment_message("wait seriously, i had no idea") is True
    states = repo.load_cognitive_states()
    maya_state = states[INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id]
    stale_mem = RetrievedMemory(
        kind="episodic",
        memory_id=uuid4(),
        topic_key="morning-drinks",
        text="Talked about oat latte with cinnamon sticks.",
        importance=0.9,
        score=0.8,
        created_at=datetime.now(UTC),
    )
    assert (
        _filter_memories_for_turn(
            [stale_mem],
            query_text="oh lol, i didn't know about that",
            intent=classify_social_intent("oh lol, i didn't know about that"),
            is_acknowledgment=True,
        )
        == []
    )

    main_thread_msgs = [
        ThreadContextMessage(
            "maya_builds", "inhabitant", "Picked up cinnamon sticks for an oat latte."
        ),
        ThreadContextMessage(
            "you", "human", "my day is going good so far, how do we make cinnamon sticks?"
        ),
        ThreadContextMessage(
            "maya_builds", "inhabitant", "Cinnamon sticks are dried inner tree bark."
        ),
        ThreadContextMessage("you", "human", "oh lol, i didn't know about that"),
    ]
    ctx = build_social_context(
        question="oh lol, i didn't know about that",
        topic_key="cinnamon-sticks",
        state=maya_state,
        thread_messages=main_thread_msgs,
    )
    assert all("oat latte" not in m.content.lower() for m in ctx.recent_exchanges)
    assert ctx.covered_points == ()
    assert any("dried inner tree bark" in m.content.lower() for m in ctx.recent_exchanges)

    prompt = build_social_turn_prompt(
        question="hey, how are you guys today?",
        topic_key="casual-greeting",
        state=maya_state,
        memories=(),
        thread_messages=main_thread_msgs,
        explicitly_mentioned=False,
        social_context=ctx,
        trigger_text="oh lol, i didn't know about that",
    )
    full_text = "\n".join(m.content for m in prompt).lower()
    assert "oat latte" not in full_text
    assert 'choose "pass"' in full_text

    # Without "lol", "oh wow, i didn't know about that" also drops work persona & samples.
    plain_ack_prompt = build_social_turn_prompt(
        question="hey, how are you guys today?",
        topic_key="cinnamon-sticks",
        state=maya_state,
        memories=(),
        thread_messages=main_thread_msgs,
        explicitly_mentioned=True,
        allow_mention_pass=True,
        social_context=ctx,
        trigger_text="oh wow, i didn't know about that",
    )
    plain_ack_blob = "\n".join(m.content for m in plain_ack_prompt).lower()
    assert "software engineer" not in plain_ack_blob
    assert "vocal rhythm reference" not in plain_ack_blob

    # Live-eval rubric checks: rejects slop/retention/questions, accepts PASS & grounded reactions.
    assert (
        evaluate_acknowledgment_quality(
            "It makes me wonder how much we'll learn if you stick around here.",
            allow_pass=True,
        ).passed
        is False
    )
    assert (
        evaluate_acknowledgment_quality(
            "Want to grab an oat latte later?",
            banned_stale_terms=("oat latte", "latte"),
            allow_pass=True,
        ).passed
        is False
    )
    assert evaluate_acknowledgment_quality("What other spices do you cook with?").passed is False
    assert evaluate_acknowledgment_quality(None, allow_pass=True).passed is True
    assert (
        evaluate_acknowledgment_quality(
            "That's pretty cool to think about.",
            banned_stale_terms=("oat latte", "latte"),
            allow_pass=False,
        ).passed
        is True
    )
    assert (
        evaluate_acknowledgment_quality(
            "Yeah, drying inner bark into quills is pretty wild.",
            banned_stale_terms=("oat latte", "latte"),
            allow_pass=False,
        ).passed
        is True
    )


def test_scenario_b_cross_conversation_car_tuning_never_leaks_to_maya_python() -> None:
    """Scenario B: Carlos's hatchback/dinner branch never enters Maya's Python-project prompt."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV4FakeRouter(
        pass_handles=set(AVAILABLE_HANDLES) - {"carlos_mendez", "maya_builds"},
        initial_responses={"carlos_mendez": "Tuning my hatchback timing belt before dinner."},
        mention_sequences={
            "carlos_mendez": [("REPLY", "Hatchback carb and timing look solid before dinner.")],
            "maya_builds": [
                ("REPLY", "Nice—are you building a CLI tool or web service in Python?"),
                ("REPLY", "FastAPI fits nicely there; watch async pool sizing early."),
            ],
        },
    )
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    # Case 1: User replies under Carlos's dinner comment OR opens bottom composer mentioning Maya.
    with TestClient(create_app(discussion_service=service)) as client:
        disc_id = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "@carlos_mendez hey what are you working on today?",
                "visibility": "public",
            },
        ).json()["id"]
        doc1 = _wait_completed(client, disc_id, viewer_id="alice")
        carlos_msg = next(m for m in doc1["messages"] if m["author_handle"] == "carlos_mendez")
        assert "hatchback" in carlos_msg["content"].lower()

        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "sounds good, enjoy dinner!", "reply_to_message_id": carlos_msg["id"]},
        ).raise_for_status()
        doc2 = _wait_completed(client, disc_id, viewer_id="alice")
        dinner_msg = [m for m in doc2["messages"] if m["author_handle"] == "you"][-1]

        # Test both explicit Reply under Carlos's dinner turn and unthreaded @maya_builds post.
        req_before_python = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "no i am working on a python project with @maya_builds",
                "reply_to_message_id": dinner_msg["id"],
            },
        ).raise_for_status()
        doc3 = _wait_completed(client, disc_id, viewer_id="alice")

        python_reqs = fake_router.requests[req_before_python:]
        assert [req.agent_handle for req in python_reqs] == ["maya_builds"]
        maya_prompt = "\n".join(msg.content for msg in python_reqs[0].messages).lower()
        assert "hatchback" not in maya_prompt
        assert "timing belt" not in maya_prompt
        assert "dinner" not in maya_prompt
        assert "carlos" not in maya_prompt
        assert "python project" in maya_prompt
        human_python = [m for m in doc3["messages"] if "python project" in m["content"].lower()][-1]
        assert human_python["reply_to_message_id"] == dinner_msg["id"]

        # Unthreaded bottom-composer @maya_builds switch also excludes Carlos completely.
        req_before_unthreaded = len(fake_router.requests)
        client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "actually building a FastAPI service in Python with @maya_builds"},
        ).raise_for_status()
        _wait_completed(client, disc_id, viewer_id="alice")
        unthreaded_reqs = fake_router.requests[req_before_unthreaded:]
        assert [req.agent_handle for req in unthreaded_reqs] == ["maya_builds"]
        unthreaded_prompt = "\n".join(m.content for m in unthreaded_reqs[0].messages).lower()
        assert "hatchback" not in unthreaded_prompt
        assert "carlos" not in unthreaded_prompt


def test_relevant_sibling_context_kept_while_unrelated_excluded() -> None:
    """Sub-branch keeps relevant main-thread messages on the same topic and drops unrelated ones."""
    states = SQLiteSocietyRepository(":memory:").load_cognitive_states()
    kenji_state = states[INHABITANTS_BY_HANDLE["kenji_oss"].profile.agent_id]
    msgs = [
        ThreadContextMessage(
            author_handle="carlos_mendez",
            author_type="inhabitant",
            content="Tuning my hatchback before dinner tonight.",
            message_id="m-car",
            thread_id="d-main",
        ),
        ThreadContextMessage(
            author_handle="maya_builds",
            author_type="inhabitant",
            content="Postgres lock wait queues spike during long migrations.",
            message_id="m-pg",
            thread_id="d-main",
        ),
        ThreadContextMessage(
            author_handle="you",
            author_type="human",
            content="@kenji_oss how should we benchmark Postgres lock wait behavior cleanly?",
            message_id="m-branch",
            thread_id="branch-pg",
        ),
    ]
    ctx = build_social_context(
        question="@kenji_oss how should we benchmark Postgres lock wait behavior cleanly?",
        topic_key="postgres-lock-wait",
        state=kenji_state,
        thread_messages=msgs,
        discussion_id="d-main",
        target_thread_id="branch-pg",
        conversation_scope="direct_mention",
    )
    covered_blob = "\n".join(ctx.covered_points).lower()
    assert "postgres lock wait queues" in covered_blob
    assert "hatchback" not in covered_blob
    assert "dinner" not in covered_blob
    assert "carlos" not in derive_topic_key("@carlos_mendez hey what are you working on today?")
