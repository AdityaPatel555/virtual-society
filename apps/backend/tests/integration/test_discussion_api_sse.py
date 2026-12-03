"""Integration tests for FastAPI discussion endpoints, privacy, mentions, and SSE."""

import asyncio
import json
import time
from typing import Any

import httpx
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.cognition.population import AVAILABLE_HANDLES
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class DeterministicFakeRouter:
    """Configurable deterministic fake router tracking prompts and simulating failures."""

    def __init__(
        self,
        *,
        fail_with_unavailable: bool = False,
        delay_seconds: float = 0.0,
        silent_social_handles: set[str] | None = None,
    ) -> None:
        self.fail_with_unavailable = fail_with_unavailable
        self.delay_seconds = delay_seconds
        self.silent_social_handles = silent_social_handles or set()
        self.recorded_requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.recorded_requests.append(request)
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.fail_with_unavailable:
            raise ModelUnavailableError("Simulated no-model outage")

        if request.task_type == "initial_opinion":
            text = f"Initial independent view from {request.agent_handle} on this topic."
        elif request.task_type == "social_turn":
            if request.agent_handle in self.silent_social_handles:
                text = json.dumps({"should_respond": False, "reply": ""})
            else:
                text = json.dumps(
                    {
                        "should_respond": True,
                        "reply": (
                            f"Follow-up perspective from {request.agent_handle} building on peers."
                        ),
                    }
                )
        else:
            text = json.dumps(
                {
                    "should_respond": True,
                    "reply": f"Direct reply from {request.agent_handle} addressing u/you.",
                }
            )

        return ProviderCallResult(
            text=text,
            provider="ollama",
            model="gemma3:4b",
            latency_ms=4.2,
            input_tokens=80,
            output_tokens=20,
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


def _wait_for_status(
    client: TestClient,
    discussion_id: str,
    *,
    viewer_id: str,
    targets: set[str],
    timeout_seconds: float = 4.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        assert resp.status_code == 200
        payload = resp.json()
        if payload["status"] in targets:
            return payload
        time.sleep(0.02)
    raise AssertionError(f"Discussion {discussion_id} did not reach {targets}")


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


def test_public_discussion_end_to_end_isolation_sse_and_consolidation() -> None:
    """Public discussion runs isolated Phase 1, sparse Phase 2, SSE replay, and memory write."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(silent_social_handles={"devon_sophomore"})
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        status_resp = client.get("/api/v1/providers/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["zero_cost_enforced"] is True
        assert status_resp.json()["active_default_model"] == "gemma3:4b"

        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should cities replace commuter lanes with dedicated bike highways?",
                "visibility": "public",
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        disc_id = created["id"]
        assert created["available_handles"] == list(AVAILABLE_HANDLES)
        assert created["messages"][0]["phase"] == "question"
        assert created["messages"][0]["author_handle"] == "you"

        final_doc = _wait_for_status(
            client,
            disc_id,
            viewer_id="alice",
            targets={"completed"},
        )
        assert final_doc["notice"] == build_local_fallback_notice("gemma3:4b")
        initial_msgs = [m for m in final_doc["messages"] if m["phase"] == "initial"]
        social_msgs = [m for m in final_doc["messages"] if m["phase"] == "social"]
        assert 3 <= len(initial_msgs) <= 6
        assert len(social_msgs) >= 1

        # Verify Phase 1 isolation: NO Phase 1 prompt ever mentions another Phase 1 message!
        phase1_requests = [
            req for req in fake_router.recorded_requests if req.task_type == "initial_opinion"
        ]
        assert len(phase1_requests) == len(initial_msgs)
        for req in phase1_requests:
            prompt_blob = "\n".join(m.content for m in req.messages)
            assert "Initial independent view from" not in prompt_blob

        # Verify SSE replay returns persisted events cleanly & supports Last-Event-ID.
        stream_all = client.get(
            f"/api/v1/discussions/{disc_id}/stream",
            params={"viewer_id": "alice"},
        )
        assert stream_all.status_code == 200
        frames = _parse_sse_frames(stream_all.text)
        event_types = [f["event"] for f in frames]
        assert "notice" in event_types
        assert "message" in event_types
        assert "completed" in event_types
        first_id = next(f["id"] for f in frames if f["id"] is not None)
        assert first_id is not None

        stream_after = client.get(
            f"/api/v1/discussions/{disc_id}/stream",
            headers={"X-Viewer-Id": "alice", "Last-Event-ID": first_id},
        )
        replayed_frames = _parse_sse_frames(stream_after.text)
        assert all(int(f["id"]) > int(first_id) for f in replayed_frames if f["id"] is not None)

        # Verify public consolidation persisted episodes, histories, and zero-cost ledger.
        counts = repo.count_public_cognitive_records()
        assert counts["episodic_memories"] >= 3
        assert counts["opinion_history"] >= 3
        assert counts["social_relationships"] >= 6
        ledger_rows = repo._conn.execute("SELECT cost_usd FROM model_usage_ledger").fetchall()
        assert len(ledger_rows) >= 3
        assert all(float(row["cost_usd"]) == 0.0 for row in ledger_rows)


def test_private_discussion_isolation_and_zero_public_memory_leakage() -> None:
    """Private discussions block unauthorized viewers and never touch public cognitive state."""
    repo = SQLiteSocietyRepository(":memory:")
    baseline_counts = repo.count_public_cognitive_records()
    fake_router = DeterministicFakeRouter()
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "My private dilemma: should I leave my job to bootstrap a product?",
                "visibility": "private",
            },
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]

        pub_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should libraries lend hardware tools alongside books?",
                "visibility": "public",
            },
        )
        assert pub_resp.status_code == 201
        pub_id = pub_resp.json()["id"]

        _wait_for_status(client, priv_id, viewer_id="alice", targets={"completed"})

        # Bob cannot view Alice's history, cannot access Alice's private discussion or stream.
        assert client.get("/api/v1/discussions", headers={"X-Viewer-Id": "bob"}).json() == {
            "items": []
        }
        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}",
                headers={"X-Viewer-Id": "bob"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}/stream",
                params={"viewer_id": "bob"},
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
        assert (
            client.post(
                f"/api/v1/discussions/{priv_id}/stop",
                headers={"X-Viewer-Id": "bob"},
            ).status_code
            == 403
        )

        # Bob can read Alice's public discussion directly, but cannot comment or stop it.
        assert (
            client.get(
                f"/api/v1/discussions/{pub_id}",
                headers={"X-Viewer-Id": "bob"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/discussions/{pub_id}/comments",
                headers={"X-Viewer-Id": "bob"},
                json={"content": "Should be forbidden"},
            ).status_code
            == 403
        )

        # Wait for public discussion too, then check a strictly-private DB had zero leakage.
        _wait_for_status(client, pub_id, viewer_id="alice", targets={"completed"})

    repo_private_only = SQLiteSocietyRepository(":memory:")
    service_priv = DiscussionService(
        repository=repo_private_only,
        model_router=DeterministicFakeRouter(),
        research_enabled=False,
    )
    with TestClient(create_app(discussion_service=service_priv)) as client2:
        r = client2.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Private test isolation", "visibility": "private"},
        )
        _wait_for_status(client2, r.json()["id"], viewer_id="alice", targets={"completed"})
        assert repo_private_only.count_public_cognitive_records() == baseline_counts


def test_human_mention_wakes_inhabitant_and_stop_or_pause_handled_honestly() -> None:
    """Mentions route to @handle, stop halts cleanly, and missing models pause honestly."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(fail_with_unavailable=True)
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        # 1. No models available -> discussion pauses honestly with zero fake inhabitant comments.
        resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Is remote work good for junior engineers?", "visibility": "public"},
        )
        assert resp.status_code == 201
        disc_id = resp.json()["id"]

        paused_doc = _wait_for_status(
            client,
            disc_id,
            viewer_id="alice",
            targets={"paused_no_model"},
        )
        assert paused_doc["error"] is not None
        assert len(paused_doc["messages"]) == 1  # ONLY u/you question; zero fake comments!

        # 2. Recover model and resume -> clears error and completes discussion.
        fake_router.fail_with_unavailable = False
        resume_resp = client.post(
            f"/api/v1/discussions/{disc_id}/resume",
            headers={"X-Viewer-Id": "alice"},
        )
        assert resume_resp.status_code == 200
        assert resume_resp.json()["error"] is None

        completed_doc = _wait_for_status(
            client,
            disc_id,
            viewer_id="alice",
            targets={"completed"},
        )
        assert len(completed_doc["messages"]) >= 4

        # 3. Human comment mentioning @tessa_k_ops triggers response from tessa_k_ops.
        comment_resp = client.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "@tessa_k_ops how does on-call mentoring fit into this?"},
        )
        assert comment_resp.status_code == 201
        assert comment_resp.json()["author_handle"] == "you"
        assert comment_resp.json()["phase"] == "human"

        after_comment = _wait_for_status(
            client,
            disc_id,
            viewer_id="alice",
            targets={"completed"},
        )
        authors_after = [m["author_handle"] for m in after_comment["messages"]]
        assert "tessa_k_ops" in authors_after

        # 4. Stop cancels an active run cleanly.
        fake_router.delay_seconds = 0.25
        slow_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Slow discussion to stop mid-flight", "visibility": "public"},
        )
        slow_id = slow_resp.json()["id"]
        stop_resp = client.post(
            f"/api/v1/discussions/{slow_id}/stop",
            headers={"X-Viewer-Id": "alice"},
        )
        assert stop_resp.status_code == 200
        assert stop_resp.json() == {"id": slow_id, "status": "stopped"}


def test_live_sse_stream_emits_typing_notice_messages_and_completed() -> None:
    """Connecting to SSE while running delivers live typing, notice, messages, and completed."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(delay_seconds=0.02)
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        create_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Should cities adopt four-day workweeks?", "visibility": "public"},
        )
        assert create_resp.status_code == 201
        disc_id = create_resp.json()["id"]

        with client.stream(
            "GET",
            f"/api/v1/discussions/{disc_id}/stream",
            params={"viewer_id": "alice"},
        ) as stream_resp:
            assert stream_resp.status_code == 200
            raw = "".join(stream_resp.iter_text())

        frames = _parse_sse_frames(raw)
        events = [f["event"] for f in frames]
        assert "typing" in events
        assert "notice" in events
        assert "message" in events
        assert "completed" in events
        typing_payloads = [json.loads(f["data"] or "{}") for f in frames if f["event"] == "typing"]
        assert any(p.get("is_typing") is True for p in typing_payloads)
        assert any(p.get("is_typing") is False for p in typing_payloads)


def test_recent_public_discussions_filtering_counts_sorting_and_isolation() -> None:
    """Verify /discussions/recent filtering, counts, viewer isolation, limit, and history."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(delay_seconds=0.0)
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        # Empty state for caller with zero discussions
        assert client.get(
            "/api/v1/discussions/recent", headers={"X-Viewer-Id": "alice"}
        ).json() == {"items": []}

        # Create 6 public discussions and 1 newer private discussion for alice
        public_ids: list[str] = []
        for idx in range(6):
            resp = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": "alice"},
                json={"question": f"Public topic {idx}", "visibility": "public"},
            )
            assert resp.status_code == 201
            pub_id = resp.json()["id"]
            public_ids.append(pub_id)
            _wait_for_status(client, pub_id, viewer_id="alice", targets={"completed"})

        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Private journal entry", "visibility": "private"},
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        _wait_for_status(client, priv_id, viewer_id="alice", targets={"completed"})

        # Viewer isolation: bob must not see alice's public or private discussions
        assert client.get("/api/v1/discussions/recent", headers={"X-Viewer-Id": "bob"}).json() == {
            "items": []
        }

        # Bumping oldest public discussion (index 0) via follow-up pushes its updated_at to #1
        oldest_id = public_ids[0]
        follow_resp = client.post(
            f"/api/v1/discussions/{oldest_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "Adding a follow-up question"},
        )
        assert follow_resp.status_code == 201
        _wait_for_status(client, oldest_id, viewer_id="alice", targets={"completed"})

        # Enforces server-side 5-item cap even when limit=20 is requested
        recent_resp = client.get(
            "/api/v1/discussions/recent?limit=20",
            headers={"X-Viewer-Id": "alice"},
        )
        assert recent_resp.status_code == 200
        items = recent_resp.json()["items"]
        assert len(items) == 5
        assert all(item["visibility"] == "public" for item in items)
        assert priv_id not in {item["id"] for item in items}
        assert items[0]["id"] == oldest_id
        assert "creator_id" not in items[0] and "viewer_id" not in items[0]

        # Real comment count matches total non-question comments in SQLite
        expected_comments = sum(
            1 for m in repo.get_discussion_internal(oldest_id).messages if m.phase != "question"
        )
        assert items[0]["comment_count"] == expected_comments
        assert items[0]["comment_count"] > 0

        # Discussion with only a root question reports 0 comments
        zero_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "charlie"},
            json={"question": "Brand new empty discussion", "visibility": "public"},
        )
        assert zero_resp.status_code == 201
        zero_id = zero_resp.json()["id"]
        client.post(
            f"/api/v1/discussions/{zero_id}/stop",
            headers={"X-Viewer-Id": "charlie"},
        )
        # Ensure pure root-only discussion in DB has zero comments cleanly
        with repo._lock:
            repo._conn.execute(
                "DELETE FROM discussion_messages WHERE discussion_id = ? AND phase != 'question'",
                (zero_id,),
            )
            repo._conn.commit()
        charlie_recent = client.get(
            "/api/v1/discussions/recent",
            headers={"X-Viewer-Id": "charlie"},
        ).json()["items"]
        assert len(charlie_recent) == 1
        assert charlie_recent[0]["id"] == zero_id
        assert charlie_recent[0]["comment_count"] == 0

        # Existing history endpoint still returns all public + private discussions for alice
        history_items = client.get(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
        ).json()["items"]
        history_ids = {item["id"] for item in history_items}
        assert len(history_items) == 7
        assert priv_id in history_ids
        assert all(pid in history_ids for pid in public_ids)


def test_private_discussion_end_to_end_never_contacts_cloud_adapters() -> None:
    """Private discussions with real ModelRouter send zero HTTP requests to cloud providers."""
    called_urls: list[str] = []
    ollama_available = True
    reply_counter = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal reply_counter
        url = str(request.url)
        called_urls.append(url)
        if not url.endswith("/api/chat"):
            raise AssertionError(f"Private discussion contacted forbidden cloud URL: {url}")
        if not ollama_available:
            return httpx.Response(503, json={"error": "ollama offline"})
        reply_counter += 1
        body = json.loads(request.content.decode("utf-8"))
        if "format" in body:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "should_respond": True,
                                "reply": f"Local follow-up #{reply_counter} on private topic.",
                            }
                        )
                    }
                },
            )
        return httpx.Response(
            200,
            json={"message": {"content": f"Local private perspective #{reply_counter} from Maya."}},
        )

    router = ModelRouter(
        ModelRouterConfig(
            openrouter_api_key="or-secret",
            groq_api_key="groq-secret",
            gemini_api_key="gem-secret",
            enable_gemini_free=True,
            allow_cloud_private=False,
            ollama_model="qwen3.5:9b",
        ),
        transport=httpx.MockTransport(handler),
    )
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "private-owner"},
            json={
                "question": "@maya_builds Keep this architecture brainstorm private.",
                "visibility": "private",
            },
        )
        assert created.status_code == 201
        discussion_id = created.json()["id"]

        done = _wait_for_status(
            client,
            discussion_id,
            viewer_id="private-owner",
            targets={"completed"},
        )
        assert len(done["messages"]) >= 2

        followup = client.post(
            f"/api/v1/discussions/{discussion_id}/comments",
            headers={"X-Viewer-Id": "private-owner"},
            json={"content": "@maya_builds What about local backups?"},
        )
        assert followup.status_code == 201

        _wait_for_status(
            client,
            discussion_id,
            viewer_id="private-owner",
            targets={"completed"},
        )
        assert called_urls
        assert all(url == "http://127.0.0.1:11434/api/chat" for url in called_urls)

        called_urls.clear()
        ollama_available = False
        paused_create = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "private-owner"},
            json={
                "question": "@maya_builds Second private prompt when Ollama is down.",
                "visibility": "private",
            },
        )
        assert paused_create.status_code == 201
        paused = _wait_for_status(
            client,
            paused_create.json()["id"],
            viewer_id="private-owner",
            targets={"paused_no_model"},
        )
        assert paused["status"] == "paused_no_model"
        assert all(url == "http://127.0.0.1:11434/api/chat" for url in called_urls)


def test_providers_status_endpoint_reports_exact_local_model_readiness_without_secrets() -> None:
    """GET /api/v1/providers/status exposes model readiness and privacy flags without secrets."""

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b"}]})
        return httpx.Response(404)

    router = ModelRouter(
        ModelRouterConfig(
            openrouter_api_key="or-super-secret-value",
            groq_api_key="groq-super-secret-value",
            allow_cloud_private=False,
            ollama_model="qwen3.5:9b",
        ),
        transport=httpx.MockTransport(handler),
    )
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        resp = client.get("/api/v1/providers/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ollama_reachable"] is True
        assert body["configured_local_model"] == "qwen3.5:9b"
        assert body["configured_local_model_available"] is False
        assert body["local_available"] is False
        assert body["local_models"] == ["gemma3:4b"]
        assert body["free_cloud_providers"] == ["openrouter", "groq"]
        assert body["cloud_private_allowed"] is False
        assert body["zero_cost_enforced"] is True
        assert "super-secret" not in resp.text


def test_inhabitants_directory_returns_all_ten_public_profiles_without_internal_leakage() -> None:
    """GET /api/v1/inhabitants exposes all 10 canonical public profiles without prompts/secrets."""
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(
        repository=repo,
        model_router=DeterministicFakeRouter(),
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        resp = client.get("/api/v1/inhabitants")
        assert resp.status_code == 200
        body = resp.json()
        assert list(body.keys()) == ["items"]
        items = body["items"]
        assert len(items) == 10

        handles = [item["handle"] for item in items]
        assert len(set(handles)) == 10
        assert handles == list(AVAILABLE_HANDLES)

        expected_keys = {
            "handle",
            "display_name",
            "occupation",
            "is_synthetic_ai",
            "expertise",
            "interests",
            "core_values",
            "knowledge_gaps",
            "communication_style",
        }
        forbidden_keys = {
            "agent_id",
            "world_id",
            "voice_examples",
            "rhetorical_habits",
            "misconceptions",
            "initial_opinion",
            "beliefs",
            "episodic_memories",
            "semantic_memories",
            "relationships",
            "baseline_emotion",
            "stubbornness",
            "reactance",
            "system_prompt",
        }

        for item in items:
            assert set(item.keys()) == expected_keys
            assert forbidden_keys.isdisjoint(item.keys())
            assert item["is_synthetic_ai"] is True
            assert isinstance(item["display_name"], str) and item["display_name"]
            assert isinstance(item["occupation"], str) and item["occupation"]
            assert len(item["expertise"]) >= 1
            assert len(item["interests"]) >= 1
            assert len(item["core_values"]) >= 1
            assert len(item["knowledge_gaps"]) >= 1
            comm = item["communication_style"]
            assert set(comm.keys()) == {
                "formality",
                "typical_length",
                "rhythm_note",
                "epistemic_style",
            }
            assert comm["rhythm_note"]

        # Verify distinct canonical data for Maya and Tessa.
        by_handle = {item["handle"]: item for item in items}
        assert by_handle["maya_builds"]["display_name"] == "Maya Deshmukh"
        assert by_handle["tessa_k_ops"]["communication_style"]["typical_length"] == "terse"


def test_delete_discussion_authorization_cascade_and_active_cancellation() -> None:
    """DELETE enforces owner auth, removes dependent rows, and cancels running workers."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(delay_seconds=0.02)
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        # 1. Missing discussion returns 404.
        missing_resp = client.delete(
            "/api/v1/discussions/does-not-exist",
            headers={"X-Viewer-Id": "alice"},
        )
        assert missing_resp.status_code == 404

        # 2. Completed private and public discussions owned by alice.
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Private draft to delete", "visibility": "private"},
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        _wait_for_status(client, priv_id, viewer_id="alice", targets={"completed"})

        pub_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Public topic to delete", "visibility": "public"},
        )
        assert pub_resp.status_code == 201
        pub_id = pub_resp.json()["id"]
        _wait_for_status(client, pub_id, viewer_id="alice", targets={"completed"})

        # Non-owner cannot delete either private or public discussions.
        for target_id in (priv_id, pub_id):
            forbidden = client.delete(
                f"/api/v1/discussions/{target_id}",
                headers={"X-Viewer-Id": "bob"},
            )
            assert forbidden.status_code == 403
            still_there = client.get(
                f"/api/v1/discussions/{target_id}",
                headers={"X-Viewer-Id": "alice"},
            )
            assert still_there.status_code == 200

        # Owner deletes completed private discussion -> 204, dependent rows gone, repeat -> 404.
        del_priv = client.delete(
            f"/api/v1/discussions/{priv_id}",
            headers={"X-Viewer-Id": "alice"},
        )
        assert del_priv.status_code == 204
        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}",
                headers={"X-Viewer-Id": "alice"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/v1/discussions/{priv_id}",
                headers={"X-Viewer-Id": "alice"},
            ).status_code
            == 404
        )
        for table in (
            "discussions",
            "discussion_messages",
            "discussion_events",
            "model_usage_ledger",
        ):
            col = "id" if table == "discussions" else "discussion_id"
            count = repo._conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {col} = ?",
                (priv_id,),
            ).fetchone()[0]
            assert count == 0

        # Owner deletes completed public discussion -> removed from list & recent endpoints too.
        del_pub = client.delete(
            f"/api/v1/discussions/{pub_id}",
            headers={"X-Viewer-Id": "alice"},
        )
        assert del_pub.status_code == 204
        alice_list = client.get("/api/v1/discussions", headers={"X-Viewer-Id": "alice"}).json()[
            "items"
        ]
        assert all(item["id"] != pub_id for item in alice_list)
        recent_list = client.get(
            "/api/v1/discussions/recent?limit=5",
            headers={"X-Viewer-Id": "alice"},
        ).json()["items"]
        assert all(item["id"] != pub_id for item in recent_list)

        # 3. Active discussion: non-owner gets 403 intact; owner deletes and cancels cleanly.
        fake_router.delay_seconds = 0.25
        active_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Slow active discussion to delete mid-run", "visibility": "public"},
        )
        assert active_resp.status_code == 201
        active_id = active_resp.json()["id"]

        # Non-owner delete fails 403 and leaves active task intact.
        bob_active_del = client.delete(
            f"/api/v1/discussions/{active_id}",
            headers={"X-Viewer-Id": "bob"},
        )
        assert bob_active_del.status_code == 403
        assert (
            client.get(
                f"/api/v1/discussions/{active_id}",
                headers={"X-Viewer-Id": "alice"},
            ).status_code
            == 200
        )

        # Owner delete cancels task immediately and prevents post-delete writes.
        owner_active_del = client.delete(
            f"/api/v1/discussions/{active_id}",
            headers={"X-Viewer-Id": "alice"},
        )
        assert owner_active_del.status_code == 204

        # Wait past delayed router call to verify background worker cannot write post-delete rows.
        time.sleep(0.35)
        assert (
            client.get(
                f"/api/v1/discussions/{active_id}",
                headers={"X-Viewer-Id": "alice"},
            ).status_code
            == 404
        )
        for table in (
            "discussions",
            "discussion_messages",
            "discussion_events",
            "model_usage_ledger",
        ):
            col = "id" if table == "discussions" else "discussion_id"
            count = repo._conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {col} = ?",
                (active_id,),
            ).fetchone()[0]
            assert count == 0
        assert active_id not in service._tasks
        assert active_id not in service._stop_events
        assert active_id not in service._subscribers
        assert active_id not in service._active_typing


def test_viewer_identity_restoration_preserves_private_and_public_boundaries() -> None:
    """Restoring original viewer ID regains private access while other keys stay isolated."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter()
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)

    with TestClient(app) as client:
        priv = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "identity-v1-alpha"},
            json={"question": "Personal journal note", "visibility": "private"},
        )
        assert priv.status_code == 201
        priv_id = priv.json()["id"]

        pub = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "identity-v1-alpha"},
            json={"question": "Shared public question", "visibility": "public"},
        )
        assert pub.status_code == 201
        pub_id = pub.json()["id"]

        _wait_for_status(client, priv_id, viewer_id="identity-v1-alpha", targets={"completed"})
        _wait_for_status(client, pub_id, viewer_id="identity-v1-alpha", targets={"completed"})

        # A fresh/different identity cannot read private discussion or see owner's lists.
        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}",
                headers={"X-Viewer-Id": "identity-v1-other"},
            ).status_code
            == 403
        )
        assert client.get(
            "/api/v1/discussions", headers={"X-Viewer-Id": "identity-v1-other"}
        ).json() == {"items": []}

        # Restoring original identity regains full private + history + write access.
        restored_priv = client.get(
            f"/api/v1/discussions/{priv_id}",
            headers={"X-Viewer-Id": "identity-v1-alpha"},
        )
        assert restored_priv.status_code == 200
        restored_history = client.get(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "identity-v1-alpha"},
        ).json()["items"]
        assert {item["id"] for item in restored_history} == {priv_id, pub_id}


def test_export_discussion_markdown_json_threading_unicode_and_privacy() -> None:
    """Export returns clean Markdown/JSON, preserves nesting & Unicode, and enforces auth."""
    repo = SQLiteSocietyRepository(":memory:")
    fake_router = DeterministicFakeRouter(delay_seconds=0.0)
    service = DiscussionService(
        repository=repo,
        model_router=fake_router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service)
    secret_owner_id = "secret-owner-key-991"

    with TestClient(app) as client:
        # 1. Missing discussion and invalid format handling.
        assert (
            client.get(
                "/api/v1/discussions/missing-disc/export?format=md",
                headers={"X-Viewer-Id": secret_owner_id},
            ).status_code
            == 404
        )

        # 2. Private discussion with Unicode and special characters + nested human reply.
        unicode_question = "Café & ñ — α/β > <script>alert(1)</script>?"
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": secret_owner_id},
            json={"question": unicode_question, "visibility": "private"},
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        completed = _wait_for_status(
            client,
            priv_id,
            viewer_id=secret_owner_id,
            targets={"completed"},
        )

        assert (
            client.get(
                f"/api/v1/discussions/{priv_id}/export?format=xml",
                headers={"X-Viewer-Id": secret_owner_id},
            ).status_code
            == 422
        )

        # Unauthorized viewer receives 403 for private export (both md and json).
        for fmt in ("md", "json"):
            denied = client.get(
                f"/api/v1/discussions/{priv_id}/export?format={fmt}",
                headers={"X-Viewer-Id": "intruder-bob"},
            )
            assert denied.status_code == 403

        # Add a nested reply targeting the first inhabitant message.
        first_inhabitant = next(
            m for m in completed["messages"] if m["author_type"] == "inhabitant"
        )
        reply_resp = client.post(
            f"/api/v1/discussions/{priv_id}/comments",
            headers={"X-Viewer-Id": secret_owner_id},
            json={
                "content": "@maya_builds Nested follow-up with Ünicode 💡",
                "reply_to_message_id": first_inhabitant["id"],
            },
        )
        assert reply_resp.status_code == 201
        nested_reply_id = reply_resp.json()["id"]
        _wait_for_status(
            client,
            priv_id,
            viewer_id=secret_owner_id,
            targets={"completed"},
        )

        # Owner exports JSON -> check structure, ordering, parent/reply IDs, Unicode, no secrets.
        json_resp = client.get(
            f"/api/v1/discussions/{priv_id}/export?format=json",
            headers={"X-Viewer-Id": secret_owner_id},
        )
        assert json_resp.status_code == 200
        assert json_resp.headers["content-type"].startswith("application/json")
        assert json_resp.headers["content-disposition"].startswith('attachment; filename="')
        assert json_resp.headers["content-disposition"].endswith('.json"')

        exported_json = json_resp.json()
        assert exported_json["export_version"] == 1
        assert exported_json["discussion"]["id"] == priv_id
        assert exported_json["discussion"]["question"] == unicode_question
        assert exported_json["discussion"]["visibility"] == "private"
        assert exported_json["discussion"]["status"] == "completed"
        seqs = [m["sequence_number"] for m in exported_json["messages"]]
        assert seqs == sorted(seqs)
        by_id = {m["id"]: m for m in exported_json["messages"]}
        assert by_id[nested_reply_id]["reply_to_message_id"] == first_inhabitant["id"]
        assert "Ünicode 💡" in by_id[nested_reply_id]["content"]

        # Verify zero internal leakage in JSON export.
        raw_json_text = json_resp.text
        for forbidden_substr in (
            secret_owner_id,
            "execution_state",
            "system_prompt",
            "addressed_agent_ids",
            "recipient_agent_ids",
            "creator_id",
        ):
            assert forbidden_substr not in raw_json_text

        # Owner exports Markdown -> readable hierarchy, parent note, Unicode, no secrets.
        md_resp = client.get(
            f"/api/v1/discussions/{priv_id}/export?format=md",
            headers={"X-Viewer-Id": secret_owner_id},
        )
        assert md_resp.status_code == 200
        assert md_resp.headers["content-type"].startswith("text/markdown")
        assert md_resp.headers["content-disposition"].endswith('.md"')
        md_text = md_resp.text
        assert f"# {unicode_question}" in md_text
        assert "## Opening Question" in md_text
        assert "## Conversation" in md_text
        assert f"(replying to `@{first_inhabitant['author_handle']}`)" in md_text
        assert "Ünicode 💡" in md_text
        for forbidden_substr in (secret_owner_id, "system_prompt", "execution_state"):
            assert forbidden_substr not in md_text

        # 3. Public empty discussion exports cleanly for any viewer.
        fake_router.fail_with_unavailable = True
        empty_pub = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": secret_owner_id},
            json={"question": "Empty public prompt", "visibility": "public"},
        )
        assert empty_pub.status_code == 201
        empty_id = empty_pub.json()["id"]
        _wait_for_status(client, empty_id, viewer_id=secret_owner_id, targets={"paused_no_model"})

        pub_md = client.get(
            f"/api/v1/discussions/{empty_id}/export?format=md",
            headers={"X-Viewer-Id": "another-reader"},
        )
        assert pub_md.status_code == 200
        assert "_No responses yet._" in pub_md.text

        pub_json = client.get(
            f"/api/v1/discussions/{empty_id}/export?format=json",
            headers={"X-Viewer-Id": "another-reader"},
        )
        assert pub_json.status_code == 200
        assert pub_json.json()["discussion"]["status"] == "paused_no_model"
        assert len(pub_json.json()["messages"]) == 1
