"""End-to-end integration tests for V2 intent gating, privacy, mentions, and zero-cost SSE."""

import json
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ProviderCallResult,
    ProviderStatusSnapshot,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class ScriptedV2FakeRouter:
    """Fake TextModelGateway verifying V2 JSON contracts, Phase 1 isolation, and PASS behavior."""

    def __init__(self, *, pass_handles: set[str] | None = None) -> None:
        self.pass_handles = pass_handles or set()
        self.requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.requests.append(request)
        if request.task_type == "initial_opinion":
            text = f"PHASE1[{request.agent_handle}]: independent take."
        elif request.task_type == "social_turn":
            if request.agent_handle in self.pass_handles:
                text = json.dumps(
                    {
                        "action": "PASS",
                        "reason": "SECRET_INTERNAL_REASON_PASS",
                        "message": "",
                    }
                )
            else:
                text = json.dumps(
                    {
                        "action": "CHALLENGE",
                        "reason": "SECRET_INTERNAL_REASON_CHALLENGE",
                        "message": f"Follow-up pushback from {request.agent_handle}.",
                    }
                )
        else:
            text = json.dumps(
                {
                    "action": "REPLY",
                    "reason": "SECRET_INTERNAL_REASON_MENTION",
                    "message": f"Direct answer from {request.agent_handle} for u/you.",
                }
            )

        return ProviderCallResult(
            text=text,
            provider="ollama",
            model="gemma3:4b",
            latency_ms=3.5,
            input_tokens=100,
            output_tokens=20,
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=build_local_fallback_notice("gemma3:4b"),
        )

    async def get_status(self) -> ProviderStatusSnapshot:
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
    timeout: float = 4.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] == "completed":
            return data
        time.sleep(0.02)
    raise AssertionError(f"Discussion {discussion_id} did not complete in time")


def test_light_social_intent_skips_wikipedia_and_phase2_and_keeps_phase1_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Light intros select 2-3 inhabitants, skip Wikipedia & Phase 2, and isolate Phase 1."""
    wiki_calls: list[str] = []

    async def fake_wiki(question: str, *, visibility: str) -> None:
        wiki_calls.append(f"{visibility}:{question}")
        return None

    monkeypatch.setattr(
        "virtual_society.orchestration.discussion.fetch_public_wikipedia_context",
        fake_wiki,
    )

    repo = SQLiteSocietyRepository(":memory:")
    fake_router = ScriptedV2FakeRouter()
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=True)

    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "hey guys, i am new and hoping to meet new people here",
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        doc = _wait_completed(client, resp.json()["id"], viewer_id="alice")

    assert wiki_calls == []
    initial_msgs = [m for m in doc["messages"] if m["phase"] == "initial"]
    social_msgs = [m for m in doc["messages"] if m["phase"] == "social"]
    assert 2 <= len(initial_msgs) <= 3
    assert len(social_msgs) == 0

    for req in fake_router.requests:
        assert req.task_type == "initial_opinion"
        assert req.response_format_json is False
        assert req.max_tokens <= 95
        prompt_blob = "\n".join(m.content for m in req.messages)
        assert "PHASE1[" not in prompt_blob


def test_structured_phase2_hides_internal_reason_respects_pass_and_routes_mentions() -> None:
    """Phase 2 JSON hides internal reason, honors PASS, and routes direct @mentions."""
    repo = SQLiteSocietyRepository(":memory:")
    # Have all inhabitants PASS in Phase 2 unless explicitly mentioned via human comment.
    from virtual_society.cognition.population import AVAILABLE_HANDLES

    fake_router = ScriptedV2FakeRouter(pass_handles=set(AVAILABLE_HANDLES))
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Standup meetings and sprint velocity tracking are pure theater.",
                "visibility": "public",
            },
        )
        assert create_resp.status_code == 201
        disc_id = create_resp.json()["id"]
        doc = _wait_completed(client, disc_id, viewer_id="alice")

        # All Phase 2 turns returned PASS -> zero Phase 2 social messages posted.
        assert [m for m in doc["messages"] if m["phase"] == "social"] == []

        social_reqs = [r for r in fake_router.requests if r.task_type == "social_turn"]
        assert len(social_reqs) >= 1
        assert all(r.response_format_json is True for r in social_reqs)

        # Direct @mention to tessa_k_ops routes directly and never exposes JSON reason.
        ping_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@tessa_k_ops what is your direct take on deploy freezes?"},
        )
        assert ping_resp.status_code == 201
        after_ping = _wait_completed(client, disc_id, viewer_id="alice")

        tessa_replies = [
            m
            for m in after_ping["messages"]
            if m["author_handle"] == "tessa_k_ops" and m["phase"] == "social"
        ]
        assert len(tessa_replies) == 1
        assert "Direct answer from tessa_k_ops" in tessa_replies[0]["content"]

        sse_text = client.get(
            f"/api/v1/discussions/{disc_id}/stream",
            params={"viewer_id": "alice"},
        ).text
        all_msg_text = " ".join(m["content"] for m in after_ping["messages"])
        assert "SECRET_INTERNAL_REASON" not in all_msg_text
        assert "SECRET_INTERNAL_REASON" not in sse_text


def test_private_discussion_blocks_wikipedia_consolidation_cross_leak_and_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Private discussions block Wikipedia, leave public cognitive DB untouched, and enforce 403."""
    wiki_calls: list[str] = []

    async def fake_wiki(question: str, *, visibility: str) -> None:
        wiki_calls.append(f"{visibility}:{question}")
        return None

    monkeypatch.setattr(
        "virtual_society.orchestration.discussion.fetch_public_wikipedia_context",
        fake_wiki,
    )

    repo = SQLiteSocietyRepository(":memory:")
    baseline_counts = repo.count_public_cognitive_records()
    fake_router = ScriptedV2FakeRouter()
    service = DiscussionService(repository=repo, model_router=fake_router, research_enabled=True)

    with TestClient(create_app(discussion_service=service)) as client:
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Private FastAPI database timeout incident: secret-vault-token-99",
                "visibility": "private",
            },
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        _wait_completed(client, priv_id, viewer_id="alice")

        # Follow-up @mention in private still does not leak or consolidate.
        assert (
            client.post(
                f"/api/v1/discussions/{priv_id}/comments",
                headers={"X-Viewer-Id": "alice"},
                json={"content": "@tessa_k_ops secret-followup-marker-42"},
            ).status_code
            == 201
        )
        _wait_completed(client, priv_id, viewer_id="alice")

        assert wiki_calls == []
        assert repo.count_public_cognitive_records() == baseline_counts

        # Bob is rejected with 403 across every endpoint and sees no private history.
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
                json={"content": "probe"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/discussions/{priv_id}/stop",
                headers={"X-Viewer-Id": "bob"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/discussions/{priv_id}/resume",
                headers={"X-Viewer-Id": "bob"},
            ).status_code
            == 403
        )

        # Subsequent public discussion sees ZERO leakage from the earlier private thread.
        before_pub_reqs = len(fake_router.requests)
        pub_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "bob"},
            json={
                "question": "How should teams debug FastAPI timeouts?",
                "visibility": "public",
            },
        )
        assert pub_resp.status_code == 201
        _wait_completed(client, pub_resp.json()["id"], viewer_id="bob")

        pub_reqs = fake_router.requests[before_pub_reqs:]
        assert len(pub_reqs) >= 3
        for req in pub_reqs:
            blob = "\n".join(m.content for m in req.messages)
            assert "secret-vault-token-99" not in blob
            assert "secret-followup-marker-42" not in blob


def test_openrouter_429_zero_cost_ollama_fallback_end_to_end() -> None:
    """Cloud 429 falls back to Ollama gemma3:4b at cost_usd=0.0 and emits SSE notice."""

    def transport_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "openrouter.ai" in url:
            return httpx.Response(429, json={"error": "rate_limited"})
        if url.endswith("/api/chat"):
            body = json.loads(request.content.decode("utf-8"))
            if body.get("format") == "json":
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {"action": "PASS", "reason": "done", "message": ""}
                            )
                        },
                        "prompt_eval_count": 70,
                        "eval_count": 12,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "message": {"content": "Welcome, glad you joined us."},
                    "prompt_eval_count": 65,
                    "eval_count": 9,
                },
            )
        return httpx.Response(404)

    repo = SQLiteSocietyRepository(":memory:")
    router = ModelRouter(
        ModelRouterConfig(openrouter_api_key="or-key", ollama_model="gemma3:4b"),
        transport=httpx.MockTransport(transport_handler),
    )
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "hey guys, i am new here",
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        doc = _wait_completed(client, resp.json()["id"], viewer_id="alice")
        assert doc["notice"] == build_local_fallback_notice("gemma3:4b")

        ledger_rows = repo._conn.execute(
            "SELECT provider, model, cost_usd, fallback_used FROM model_usage_ledger"
        ).fetchall()
        assert len(ledger_rows) >= 2
        assert all(row["provider"] == "ollama" for row in ledger_rows)
        assert all(float(row["cost_usd"]) == 0.0 for row in ledger_rows)
        assert all(int(row["fallback_used"]) == 1 for row in ledger_rows)


def test_level0_pre_screen_skips_redundant_phase2_call_in_service() -> None:
    """When all Phase 1 comments echo the same claim, Level 0 skips Phase 2 LLM calls."""

    class EchoRouter(ScriptedV2FakeRouter):
        async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
            self.requests.append(request)
            if request.task_type == "initial_opinion":
                text = (
                    "Require automated integration tests before merging generated diffs "
                    "into shared CI pipelines."
                )
            else:
                text = json.dumps({"action": "PASS", "reason": "echo", "message": ""})
            return ProviderCallResult(
                text=text,
                provider="ollama",
                model="gemma3:4b",
                latency_ms=2.0,
                input_tokens=80,
                output_tokens=16,
                cost_usd=0.0,
                fallback_used=True,
                fallback_notice=build_local_fallback_notice("gemma3:4b"),
            )

    repo = SQLiteSocietyRepository(":memory:")
    echo_router = EchoRouter()
    service = DiscussionService(repository=repo, model_router=echo_router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": (
                    "Should teams require integration tests before merging generated diffs?"
                ),
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        doc = _wait_completed(client, resp.json()["id"], viewer_id="alice")

    phase1_reqs = [r for r in echo_router.requests if r.task_type == "initial_opinion"]
    phase2_reqs = [r for r in echo_router.requests if r.task_type == "social_turn"]
    assert len(phase1_reqs) >= 4
    # Every Phase 2 candidate echoed the exact same claim -> skipped without LLM calls!
    assert len(phase2_reqs) == 0
    assert [m for m in doc["messages"] if m["phase"] == "social"] == []
