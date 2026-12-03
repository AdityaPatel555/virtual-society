"""Integration tests for A2 startup restart recovery and A3 checkpointed Retry."""

import asyncio
import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.cognition.graph import author_id_for_handle
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
    build_local_fallback_notice,
)
from virtual_society.orchestration.discussion import RESTART_RECOVERY_REASON, DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class ControllableFakeRouter:
    """Deterministic router supporting call-count failures and per-request recording."""

    def __init__(
        self,
        *,
        fail_always: bool = False,
        fail_on_handles: set[str] | None = None,
        fail_task_types: set[str] | None = None,
        delay_seconds: float = 0.0,
        silent_social_handles: set[str] | None = None,
    ) -> None:
        self.fail_always = fail_always
        self.fail_on_handles = set(fail_on_handles or ())
        self.fail_task_types = set(fail_task_types or ())
        self.delay_seconds = delay_seconds
        self.silent_social_handles = set(silent_social_handles or ())
        self.recorded_requests: list[ModelCallRequest] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        self.recorded_requests.append(request)
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if (
            self.fail_always
            or request.agent_handle in self.fail_on_handles
            or request.task_type in self.fail_task_types
        ):
            raise ModelUnavailableError("Simulated outage")

        if request.task_type == "initial_opinion":
            text = f"Initial independent view from {request.agent_handle}."
        elif request.task_type == "social_turn":
            if request.agent_handle in self.silent_social_handles:
                text = json.dumps({"should_respond": False, "reply": ""})
            else:
                text = json.dumps(
                    {
                        "should_respond": True,
                        "reply": f"Social follow-up from {request.agent_handle}.",
                    }
                )
        else:
            text = json.dumps(
                {
                    "should_respond": True,
                    "reply": f"Direct reply from {request.agent_handle} to u/you.",
                }
            )

        return ProviderCallResult(
            text=text,
            provider="ollama",
            model="qwen3.5:9b",
            latency_ms=3.0,
            input_tokens=60,
            output_tokens=18,
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=build_local_fallback_notice("qwen3.5:9b"),
        )

    async def get_status(self) -> ProviderStatusSnapshot:
        if self.fail_always:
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
            local_models=("qwen3.5:9b",),
            free_cloud_providers=(),
            active_default_model="qwen3.5:9b",
            fallback_active=True,
            fallback_notice=build_local_fallback_notice("qwen3.5:9b"),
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


def test_startup_recovers_orphaned_running_discussions_idempotently_and_ends_sse(
    tmp_path: Path,
) -> None:
    """A2: Startup reconciles orphaned running rows, preserves stopped/completed, and ends SSE."""
    db_path = tmp_path / "restart_recovery.db"
    repo1 = SQLiteSocietyRepository(db_path)
    router1 = ControllableFakeRouter()
    service1 = DiscussionService(repository=repo1, model_router=router1, research_enabled=False)

    completed_id: str
    stopped_id: str
    orphaned_id: str

    with TestClient(create_app(discussion_service=service1)) as client1:
        comp_resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "@maya_builds Completed discussion", "visibility": "public"},
        )
        completed_id = comp_resp.json()["id"]
        _wait_for_status(client1, completed_id, viewer_id="alice", targets={"completed"})

        router1.delay_seconds = 0.25
        stop_create = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "@maya_builds User stopped discussion", "visibility": "public"},
        )
        stopped_id = stop_create.json()["id"]
        stop_resp = client1.post(
            f"/api/v1/discussions/{stopped_id}/stop",
            headers={"X-Viewer-Id": "alice"},
        )
        assert stop_resp.status_code == 200
        router1.delay_seconds = 0.0

        # Simulate a process crash leaving a discussion in status='running'.
        orphan_resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={"question": "Should cities subsidize transit?", "visibility": "public"},
        )
        orphaned_id = orphan_resp.json()["id"]
        _wait_for_status(client1, orphaned_id, viewer_id="alice", targets={"completed"})

    # Rewind orphaned_id back to status='running' directly in SQLite to simulate mid-run crash.
    now_iso = datetime.now(UTC).isoformat()
    with repo1._lock:
        repo1._conn.execute(
            "UPDATE discussions SET status = 'running', error = NULL, updated_at = ? WHERE id = ?",
            (now_iso, orphaned_id),
        )
        repo1._conn.commit()
    pre_restart_seq = repo1.list_sse_events(orphaned_id)[-1].seq
    repo1.close()

    # Reconstruct process 2 against the same persistent SQLite DB.
    repo2 = SQLiteSocietyRepository(db_path)
    router2 = ControllableFakeRouter()
    service2 = DiscussionService(repository=repo2, model_router=router2, research_enabled=False)
    try:
        # Startup must NOT automatically restart generation.
        assert router2.recorded_requests == []

        recovered = repo2.get_discussion_internal(orphaned_id)
        assert recovered.status == "stopped"
        assert recovered.status != "paused_no_model"
        assert recovered.error == RESTART_RECOVERY_REASON

        comp_after = repo2.get_discussion_internal(completed_id)
        assert comp_after.status == "completed"
        assert comp_after.error is None

        stopped_after = repo2.get_discussion_internal(stopped_id)
        assert stopped_after.status == "stopped"
        assert stopped_after.error is None

        events_after = repo2.list_sse_events(orphaned_id, after_seq=pre_restart_seq)
        assert [ev.event_type for ev in events_after] == ["status", "completed"]
        assert events_after[0].data["status"] == "stopped"
        assert events_after[0].data["reason"] == "server_restart"
        assert events_after[0].data["error"] == RESTART_RECOVERY_REASON

        # Repeated recovery calls and a 3rd startup must be strictly idempotent.
        assert service2.recover_interrupted_discussions() == []
        last_seq_before_third = repo2.list_sse_events(orphaned_id)[-1].seq

        repo3 = SQLiteSocietyRepository(db_path)
        service3 = DiscussionService(
            repository=repo3,
            model_router=ControllableFakeRouter(),
            research_enabled=False,
        )
        try:
            assert repo3.list_sse_events(orphaned_id)[-1].seq == last_seq_before_third

            # subscribe_events() terminates promptly without hanging on heartbeats.
            with TestClient(create_app(discussion_service=service3)) as client3:
                with client3.stream(
                    "GET",
                    f"/api/v1/discussions/{orphaned_id}/stream",
                    params={"viewer_id": "alice", "last_event_id": pre_restart_seq},
                ) as sse_resp:
                    assert sse_resp.status_code == 200
                    frames = _parse_sse_frames("".join(sse_resp.iter_text()))
                assert [f["event"] for f in frames] == ["status", "completed"]
        finally:
            repo3.close()
    finally:
        repo2.close()


@pytest.mark.anyio
async def test_subscribe_events_terminates_without_heartbeat_loop_on_unreconciled_running(
    tmp_path: Path,
) -> None:
    """A2: subscribe_events does not hang on __ping__ if an orphaned running row is observed."""
    db_path = tmp_path / "sse_unreconciled.db"
    repo = SQLiteSocietyRepository(db_path)
    service = DiscussionService(
        repository=repo,
        model_router=ControllableFakeRouter(),
        research_enabled=False,
    )
    try:
        rec = await service.create_discussion(
            creator_id="alice",
            question="@maya_builds Quick check",
            visibility="public",
        )
        await service.shutdown()
        with repo._lock:
            repo._conn.execute(
                "UPDATE discussions SET status = 'running', error = NULL WHERE id = ?",
                (rec.id,),
            )
            repo._conn.commit()

        envelopes = [
            env
            async for env in service.subscribe_events(
                rec.id,
                viewer_id="alice",
                last_event_id=0,
                keepalive_seconds=0.05,
            )
        ]
        assert all(env.event != "__ping__" for env in envelopes)
        assert envelopes[-1].event == "completed"
        assert repo.get_discussion_internal(rec.id).status == "stopped"
    finally:
        repo.close()


def test_interrupted_initial_phase1_and_phase2_resume_remaining_work_only(
    tmp_path: Path,
) -> None:
    """A3 Case A/C: Interrupted Phase 1/2 resumes remaining work without duplicating replies."""
    db_path = tmp_path / "initial_resume.db"
    repo1 = SQLiteSocietyRepository(db_path)
    # Force outage specifically on the second social/initial speaker using a deterministic router.
    router1 = ControllableFakeRouter(fail_on_handles={"hlindqvist_cs"})
    service1 = DiscussionService(repository=repo1, model_router=router1, research_enabled=False)

    with TestClient(create_app(discussion_service=service1)) as client1:
        resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should CS1 courses require typed languages before Python?",
                "visibility": "public",
            },
        )
        assert resp.status_code == 201
        disc_id = resp.json()["id"]
        paused = _wait_for_status(
            client1,
            disc_id,
            viewer_id="alice",
            targets={"paused_no_model"},
        )
        pre_resume_initial = [m for m in paused["messages"] if m["phase"] == "initial"]
        completed_before_pause = {m["author_handle"] for m in pre_resume_initial}
        assert "hlindqvist_cs" not in completed_before_pause
        assert len(completed_before_pause) >= 1
    repo1.close()

    # Restart process with healthy model router and verify Retry finishes remaining Phase 1 + 2.
    repo2 = SQLiteSocietyRepository(db_path)
    router2 = ControllableFakeRouter()
    service2 = DiscussionService(repository=repo2, model_router=router2, research_enabled=False)
    try:
        with TestClient(create_app(discussion_service=service2)) as client2:
            resume_resp = client2.post(
                f"/api/v1/discussions/{disc_id}/resume",
                headers={"X-Viewer-Id": "alice"},
            )
            assert resume_resp.status_code == 200
            done = _wait_for_status(
                client2,
                disc_id,
                viewer_id="alice",
                targets={"completed"},
            )

        resumed_initial_reqs = [
            req.agent_handle
            for req in router2.recorded_requests
            if req.task_type == "initial_opinion"
        ]
        # Completed Phase 1 speakers must NOT be re-invoked.
        assert completed_before_pause.isdisjoint(set(resumed_initial_reqs))
        assert "hlindqvist_cs" in resumed_initial_reqs

        initial_authors = [m["author_handle"] for m in done["messages"] if m["phase"] == "initial"]
        assert len(initial_authors) == len(set(initial_authors))
        assert "hlindqvist_cs" in initial_authors
        assert done["error"] is None
    finally:
        repo2.close()

    # Also test interrupting mid-Phase 2 (social_turn fails -> Phase 1 already done).
    db_path2 = tmp_path / "phase2_resume.db"
    repo_p2_1 = SQLiteSocietyRepository(db_path2)
    router_p2_1 = ControllableFakeRouter(fail_task_types={"social_turn"})
    svc_p2_1 = DiscussionService(
        repository=repo_p2_1,
        model_router=router_p2_1,
        research_enabled=False,
    )
    with TestClient(create_app(discussion_service=svc_p2_1)) as c1:
        r = c1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should engineering teams mandate code review SLAs?",
                "visibility": "public",
            },
        )
        p2_id = r.json()["id"]
        _wait_for_status(c1, p2_id, viewer_id="alice", targets={"paused_no_model"})
    repo_p2_1.close()

    repo_p2_2 = SQLiteSocietyRepository(db_path2)
    router_p2_2 = ControllableFakeRouter()
    svc_p2_2 = DiscussionService(
        repository=repo_p2_2,
        model_router=router_p2_2,
        research_enabled=False,
    )
    try:
        with TestClient(create_app(discussion_service=svc_p2_2)) as c2:
            c2.post(f"/api/v1/discussions/{p2_id}/resume", headers={"X-Viewer-Id": "alice"})
            done_p2 = _wait_for_status(c2, p2_id, viewer_id="alice", targets={"completed"})
        assert all(req.task_type != "initial_opinion" for req in router_p2_2.recorded_requests)
        assert any(m["phase"] == "social" for m in done_p2["messages"])
    finally:
        repo_p2_2.close()


def test_interrupted_human_followup_wave_resumes_exact_branch_and_remaining_mentions(
    tmp_path: Path,
) -> None:
    """A3 Case B/C/D: Interrupted human follow-up resumes pending recipients in exact branch."""
    db_path = tmp_path / "followup_resume.db"
    repo1 = SQLiteSocietyRepository(db_path)
    router1 = ControllableFakeRouter()
    service1 = DiscussionService(repository=repo1, model_router=router1, research_enabled=False)

    with TestClient(create_app(discussion_service=service1)) as client1:
        create_resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "@maya_builds How should local apps handle backups?",
                "visibility": "public",
            },
        )
        disc_id = create_resp.json()["id"]
        initial_done = _wait_for_status(
            client1,
            disc_id,
            viewer_id="alice",
            targets={"completed"},
        )
        maya_root_msg = next(
            m for m in initial_done["messages"] if m["author_handle"] == "maya_builds"
        )
        initial_count = sum(1 for m in initial_done["messages"] if m["phase"] == "initial")

        # Fail specifically on the second mentioned inhabitant (@kenji_oss) mid-wave.
        router1.fail_on_handles = {"kenji_oss"}
        followup_resp = client1.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={
                "content": "@maya_builds @kenji_oss Should SQLite WAL checkpoints run on exit?",
                "reply_to_message_id": maya_root_msg["id"],
            },
        )
        assert followup_resp.status_code == 201
        human_msg = followup_resp.json()

        paused = _wait_for_status(
            client1,
            disc_id,
            viewer_id="alice",
            targets={"paused_no_model"},
        )
        # Maya replied before outage; Kenji did not.
        replies_after_human = [
            m for m in paused["messages"] if m["sequence_number"] > human_msg["sequence_number"]
        ]
        assert [m["author_handle"] for m in replies_after_human] == ["maya_builds"]

        # Simulate a restart on top of a running wave too by setting status='running'.
        with repo1._lock:
            repo1._conn.execute(
                "UPDATE discussions SET status = 'running', error = NULL WHERE id = ?",
                (disc_id,),
            )
            repo1._conn.commit()
    repo1.close()

    # Reconstruct process 2 via create_app(repository=..., model_router=...) lifespan path:
    # startup recovery marks it stopped with restart reason, then Retry resumes Kenji ONLY.
    repo2 = SQLiteSocietyRepository(db_path)
    router2 = ControllableFakeRouter()
    try:
        with TestClient(create_app(repository=repo2, model_router=router2)) as client2:
            recovered = repo2.get_discussion_internal(disc_id)
            assert recovered.status == "stopped"
            assert recovered.error == RESTART_RECOVERY_REASON

            resume_resp = client2.post(
                f"/api/v1/discussions/{disc_id}/resume",
                headers={"X-Viewer-Id": "alice"},
            )
            assert resume_resp.status_code == 200
            done = _wait_for_status(
                client2,
                disc_id,
                viewer_id="alice",
                targets={"completed"},
            )

        # Zero initial_opinion work replayed; Maya NOT re-invoked; only Kenji invoked.
        assert [r.agent_handle for r in router2.recorded_requests] == ["kenji_oss"]
        assert all(r.task_type == "mention_reply" for r in router2.recorded_requests)

        final_initial_count = sum(1 for m in done["messages"] if m["phase"] == "initial")
        assert final_initial_count == initial_count

        final_after_human = [
            m for m in done["messages"] if m["sequence_number"] > human_msg["sequence_number"]
        ]
        assert [m["author_handle"] for m in final_after_human] == ["maya_builds", "kenji_oss"]
        kenji_msg = final_after_human[1]
        assert kenji_msg["reply_to_message_id"] == human_msg["id"]
        assert kenji_msg["thread_id"] == human_msg["thread_id"]
    finally:
        repo2.close()


def test_silent_followup_peer_is_not_reinvoked_after_pause_and_resume(tmp_path: Path) -> None:
    """A3 Case C: A peer that returned PASS before pause is checkpointed and skipped on Retry."""
    db_path = tmp_path / "silent_peer_checkpoint.db"
    repo1 = SQLiteSocietyRepository(db_path)
    router1 = ControllableFakeRouter(silent_social_handles={"maya_builds"})
    service1 = DiscussionService(repository=repo1, model_router=router1, research_enabled=False)

    with TestClient(create_app(discussion_service=service1)) as client1:
        create_resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "Should cities subsidize community broadband networks?",
                "visibility": "public",
            },
        )
        disc_id = create_resp.json()["id"]
        _wait_for_status(client1, disc_id, viewer_id="alice", targets={"completed"})

        before_idx = len(router1.recorded_requests)
        orig_generate = router1.generate
        calls_in_wave = 0

        async def fail_second_peer(req: ModelCallRequest) -> ProviderCallResult:
            nonlocal calls_in_wave
            calls_in_wave += 1
            if calls_in_wave == 1:
                router1.silent_social_handles.add(req.agent_handle)
                return await orig_generate(req)
            raise ModelUnavailableError("Outage on second peer")

        router1.generate = fail_second_peer  # type: ignore[method-assign]
        follow_resp = client1.post(
            f"/api/v1/discussions/{disc_id}/comments",
            headers={"X-Viewer-Id": "alice"},
            json={"content": "What tradeoffs matter most for municipal maintenance?"},
        )
        assert follow_resp.status_code == 201
        _wait_for_status(client1, disc_id, viewer_id="alice", targets={"paused_no_model"})
        first_wave_reqs = router1.recorded_requests[before_idx:]
        first_silent_handle = first_wave_reqs[0].agent_handle
        saved = repo1.get_discussion_internal(disc_id)
        assert saved.execution_state is not None
        assert first_silent_handle in saved.execution_state.completed_followup_handles
        planned_handles = [r.handle for r in saved.execution_state.responders]
    repo1.close()

    repo2 = SQLiteSocietyRepository(db_path)
    router2 = ControllableFakeRouter()
    service2 = DiscussionService(repository=repo2, model_router=router2, research_enabled=False)
    try:
        with TestClient(create_app(discussion_service=service2)) as client2:
            client2.post(f"/api/v1/discussions/{disc_id}/resume", headers={"X-Viewer-Id": "alice"})
            _wait_for_status(client2, disc_id, viewer_id="alice", targets={"completed"})
        resumed_handles = [r.agent_handle for r in router2.recorded_requests]
        assert first_silent_handle not in resumed_handles
        assert resumed_handles == [h for h in planned_handles if h != first_silent_handle]
    finally:
        repo2.close()


def test_private_interrupted_discussion_recovers_without_leaking_to_public_memory(
    tmp_path: Path,
) -> None:
    """A2+A3: Private discussion interruption and resume preserve strict public memory isolation."""
    db_path = tmp_path / "private_recovery.db"
    repo1 = SQLiteSocietyRepository(db_path)
    baseline_counts = repo1.count_public_cognitive_records()
    router1 = ControllableFakeRouter(fail_always=True)
    service1 = DiscussionService(repository=repo1, model_router=router1, research_enabled=False)

    with TestClient(create_app(discussion_service=service1)) as client1:
        resp = client1.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "alice"},
            json={
                "question": "@tessa_k_ops Confidential deployment runbook",
                "visibility": "private",
            },
        )
        priv_id = resp.json()["id"]
        _wait_for_status(client1, priv_id, viewer_id="alice", targets={"paused_no_model"})
    repo1.close()

    repo2 = SQLiteSocietyRepository(db_path)
    router2 = ControllableFakeRouter()
    service2 = DiscussionService(repository=repo2, model_router=router2, research_enabled=False)
    try:
        with TestClient(create_app(discussion_service=service2)) as client2:
            assert (
                client2.post(
                    f"/api/v1/discussions/{priv_id}/resume",
                    headers={"X-Viewer-Id": "bob"},
                ).status_code
                == 403
            )
            assert (
                client2.post(
                    f"/api/v1/discussions/{priv_id}/resume",
                    headers={"X-Viewer-Id": "alice"},
                ).status_code
                == 200
            )
            done = _wait_for_status(client2, priv_id, viewer_id="alice", targets={"completed"})
        assert any(m["author_handle"] == "tessa_k_ops" for m in done["messages"])
        assert all(req.visibility == "private" for req in router2.recorded_requests)
        assert repo2.count_public_cognitive_records() == baseline_counts
    finally:
        repo2.close()


@pytest.mark.anyio
async def test_concurrent_resume_requests_do_not_spawn_duplicate_workers(tmp_path: Path) -> None:
    """A3: Concurrent/repeated Retry calls never spawn duplicate active tasks or replies."""
    db_path = tmp_path / "concurrent_resume.db"
    repo = SQLiteSocietyRepository(db_path)
    router = ControllableFakeRouter(fail_always=True)
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    try:
        created = await service.create_discussion(
            creator_id="alice",
            question="@maya_builds Concurrent retry safety test",
            visibility="public",
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if repo.get_discussion_internal(created.id).status == "paused_no_model":
                break
            await asyncio.sleep(0.01)

        router.fail_always = False
        router.delay_seconds = 0.08
        results = await asyncio.gather(
            service.resume_discussion(created.id, viewer_id="alice"),
            service.resume_discussion(created.id, viewer_id="alice"),
            service.resume_discussion(created.id, viewer_id="alice"),
        )
        assert all(r.id == created.id for r in results)

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if repo.get_discussion_internal(created.id).status == "completed":
                break
            await asyncio.sleep(0.01)

        final_doc = repo.get_discussion_internal(created.id)
        assert final_doc.status == "completed"
        maya_msgs = [m for m in final_doc.messages if m.author_handle == "maya_builds"]
        assert len(maya_msgs) == 1
        assert len(router.recorded_requests) == 2  # 1 failed initial + 1 recovered initial
    finally:
        await service.shutdown()
        repo.close()


def test_legacy_records_without_checkpoints_follow_safe_recovery_paths(tmp_path: Path) -> None:
    """A3 Case E: Legacy DB migrates cleanly; unambiguous rows resume and ambiguous fail safely."""
    db_path = tmp_path / "legacy_checkpoints.db"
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
            author_id TEXT,
            visibility TEXT,
            event_type TEXT,
            reply_to_message_id TEXT,
            thread_id TEXT,
            addressed_agent_ids_json TEXT,
            recipient_agent_ids_json TEXT,
            conversation_scope TEXT,
            UNIQUE(discussion_id, sequence_number)
        );
        """
    )
    ts = datetime(2026, 11, 29, 10, 0, tzinfo=UTC).isoformat()

    # 1. Legacy interrupted Phase 1 (Maya done, Kenji pending).
    conn.execute(
        "INSERT INTO discussions VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)",
        (
            "leg-initial",
            "alice",
            "Legacy question?",
            "legacy-q",
            "public",
            "paused_no_model",
            '["maya_builds","kenji_oss"]',
            ts,
            ts,
        ),
    )
    conn.execute(
        """
        INSERT INTO discussion_messages (
            id, discussion_id, sequence_number, author_handle, author_type, content, phase,
            created_at, author_id, visibility, event_type, thread_id,
            addressed_agent_ids_json, recipient_agent_ids_json, conversation_scope
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "leg-m1",
            "leg-initial",
            1,
            "you",
            "human",
            "Legacy question?",
            "question",
            ts,
            author_id_for_handle("you", author_type="human"),
            "public",
            "question",
            "leg-initial",
            "[]",
            "[]",
            "general_discussion",
        ),
    )
    conn.execute(
        """
        INSERT INTO discussion_messages (
            id, discussion_id, sequence_number, author_handle, author_type, content, phase,
            created_at, author_id, visibility, event_type, thread_id,
            addressed_agent_ids_json, recipient_agent_ids_json, conversation_scope
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "leg-m2",
            "leg-initial",
            2,
            "maya_builds",
            "inhabitant",
            "Legacy Maya initial.",
            "initial",
            ts,
            author_id_for_handle("maya_builds", author_type="inhabitant"),
            "public",
            "initial_opinion",
            "leg-initial",
            "[]",
            "[]",
            "general_discussion",
        ),
    )

    # 2. Legacy interrupted human follow-up with explicit addressed_agent_ids (Kenji pending).
    kenji_id = author_id_for_handle("kenji_oss", author_type="inhabitant")
    maya_id = author_id_for_handle("maya_builds", author_type="inhabitant")
    conn.execute(
        "INSERT INTO discussions VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)",
        (
            "leg-followup",
            "alice",
            "@maya_builds Legacy?",
            "legacy-q",
            "public",
            "running",
            '["maya_builds","kenji_oss"]',
            ts,
            ts,
        ),
    )
    conn.execute(
        """
        INSERT INTO discussion_messages (
            id, discussion_id, sequence_number, author_handle, author_type, content, phase,
            created_at, author_id, visibility, event_type, thread_id,
            addressed_agent_ids_json, recipient_agent_ids_json, conversation_scope
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "leg-f1",
            "leg-followup",
            1,
            "you",
            "human",
            "@maya_builds Legacy?",
            "question",
            ts,
            author_id_for_handle("you", author_type="human"),
            "public",
            "question",
            "leg-followup",
            json.dumps([maya_id]),
            json.dumps([maya_id]),
            "direct_mention",
        ),
    )
    conn.execute(
        """
        INSERT INTO discussion_messages (
            id, discussion_id, sequence_number, author_handle, author_type, content, phase,
            created_at, author_id, visibility, event_type, reply_to_message_id, thread_id,
            addressed_agent_ids_json, recipient_agent_ids_json, conversation_scope
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "leg-f2",
            "leg-followup",
            2,
            "you",
            "human",
            "@kenji_oss Legacy follow-up?",
            "human",
            ts,
            author_id_for_handle("you", author_type="human"),
            "public",
            "direct_mention",
            "leg-f1",
            "branch-legacy",
            json.dumps([kenji_id]),
            json.dumps([kenji_id]),
            "direct_mention",
        ),
    )

    # 3. Legacy ambiguous human follow-up (no addressed/recipient metadata, no @mentions).
    conn.execute(
        "INSERT INTO discussions VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)",
        (
            "leg-ambiguous",
            "alice",
            "Legacy?",
            "legacy-q",
            "public",
            "paused_no_model",
            '["maya_builds","kenji_oss"]',
            ts,
            ts,
        ),
    )
    conn.execute(
        """
        INSERT INTO discussion_messages (
            id, discussion_id, sequence_number, author_handle, author_type, content, phase,
            created_at, author_id, visibility, event_type, thread_id,
            addressed_agent_ids_json, recipient_agent_ids_json, conversation_scope
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "leg-a1",
            "leg-ambiguous",
            1,
            "you",
            "human",
            "Any thoughts on that?",
            "human",
            ts,
            author_id_for_handle("you", author_type="human"),
            "public",
            "human_comment",
            "leg-ambiguous",
            "[]",
            "[]",
            "general_discussion",
        ),
    )
    conn.commit()
    conn.close()

    repo = SQLiteSocietyRepository(db_path)
    router = ControllableFakeRouter()
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    try:
        # Startup should have recovered leg-followup from running -> stopped with restart reason.
        assert repo.get_discussion_internal("leg-followup").status == "stopped"
        assert repo.get_discussion_internal("leg-followup").error == RESTART_RECOVERY_REASON

        with TestClient(create_app(discussion_service=service)) as client:
            # 1. Legacy Phase 1 resumes Kenji without duplicating Maya.
            client.post("/api/v1/discussions/leg-initial/resume", headers={"X-Viewer-Id": "alice"})
            done_init = _wait_for_status(
                client,
                "leg-initial",
                viewer_id="alice",
                targets={"completed"},
            )
            init_authors = [
                m["author_handle"] for m in done_init["messages"] if m["phase"] == "initial"
            ]
            assert init_authors == ["maya_builds", "kenji_oss"]

            # 2. Legacy human follow-up resumes Kenji on branch-legacy without Phase 1 replay.
            before_follow_reqs = len(router.recorded_requests)
            client.post("/api/v1/discussions/leg-followup/resume", headers={"X-Viewer-Id": "alice"})
            done_follow = _wait_for_status(
                client,
                "leg-followup",
                viewer_id="alice",
                targets={"completed"},
            )
            follow_reqs = router.recorded_requests[before_follow_reqs:]
            assert [r.agent_handle for r in follow_reqs] == ["kenji_oss"]
            assert done_follow["messages"][-1]["reply_to_message_id"] == "leg-f2"
            assert done_follow["messages"][-1]["thread_id"] == "branch-legacy"

            # 3. Legacy ambiguous human follow-up fails cleanly instead of blindly replaying.
            before_ambig_reqs = len(router.recorded_requests)
            ambig_resp = client.post(
                "/api/v1/discussions/leg-ambiguous/resume",
                headers={"X-Viewer-Id": "alice"},
            )
            assert ambig_resp.status_code == 200
            ambig_body = ambig_resp.json()
            assert ambig_body["status"] == "failed"
            assert "cannot safely determine" in (ambig_body["error"] or "").lower()
            assert len(router.recorded_requests) == before_ambig_reqs
    finally:
        repo.close()
