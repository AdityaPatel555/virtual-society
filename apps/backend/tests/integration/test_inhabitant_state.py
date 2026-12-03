"""Integration tests for D2 read-only public inhabitant state & strict privacy boundaries."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.integration.test_discussion_api_sse import DeterministicFakeRouter, _wait_for_status

from virtual_society.api.main import create_app
from virtual_society.cognition.population import AVAILABLE_HANDLES, INHABITANTS_BY_HANDLE
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


def test_inhabitant_public_state_all_handles_and_404_missing() -> None:
    """Every canonical handle is inspectable cleanly with baseline state; unknown returns 404."""
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(
        repository=repo,
        model_router=DeterministicFakeRouter(),
        research_enabled=False,
    )
    app = create_app(discussion_service=service, serve_frontend=False)

    with TestClient(app) as client:
        for handle in AVAILABLE_HANDLES:
            resp = client.get(f"/api/v1/inhabitants/{handle}/state")
            assert resp.status_code == 200
            payload = resp.json()
            assert payload["handle"] == handle
            assert payload["display_name"] == INHABITANTS_BY_HANDLE[handle].profile.display_name
            assert payload["is_synthetic_ai"] is True
            assert len(payload["beliefs"]) == 1
            assert payload["beliefs"][0]["source"] == "baseline"
            assert payload["opinion_evolution"] == []
            assert payload["episodic_memories"] == []
            assert payload["semantic_memories"] == []
            assert payload["relationships"] == []

        missing = client.get("/api/v1/inhabitants/does_not_exist/state")
        assert missing.status_code == 404


def test_inhabitant_public_state_exposes_public_evolution_and_excludes_all_private_data() -> None:
    """Mixed public + private history exposes only verified public state without private leakage."""
    repo = SQLiteSocietyRepository(":memory:")
    router = DeterministicFakeRouter()
    service = DiscussionService(
        repository=repo,
        model_router=router,
        research_enabled=False,
    )
    app = create_app(discussion_service=service, serve_frontend=False)
    viewer_id = "viewer-d2-secret-key"
    private_phrase = "CONFIDENTIAL_SALARY_NEGOTIATION_9941"
    public_phrase = "Municipal transit signal priority policy"

    with TestClient(app) as client:
        # 1. Create and complete a PUBLIC discussion directly mentioning Maya and Kenji.
        pub_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": viewer_id},
            json={
                "question": (
                    f"@maya_builds @kenji_oss Should {public_phrase} override left-turn phases?"
                ),
                "visibility": "public",
            },
        )
        assert pub_resp.status_code == 201
        pub_id = pub_resp.json()["id"]
        _wait_for_status(client, pub_id, viewer_id=viewer_id, targets={"completed"})

        # Add a human follow-up to create peer/human exchange in public consolidation.
        follow = client.post(
            f"/api/v1/discussions/{pub_id}/comments",
            headers={"X-Viewer-Id": viewer_id},
            json={"content": "@maya_builds Please evaluate intersection throughput impacts."},
        )
        assert follow.status_code == 201
        _wait_for_status(client, pub_id, viewer_id=viewer_id, targets={"completed"})

        # 2. Create and complete a PRIVATE discussion with the same inhabitants.
        priv_resp = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": viewer_id},
            json={
                "question": f"@maya_builds @kenji_oss Help me decide {private_phrase} quietly.",
                "visibility": "private",
            },
        )
        assert priv_resp.status_code == 201
        priv_id = priv_resp.json()["id"]
        _wait_for_status(client, priv_id, viewer_id=viewer_id, targets={"completed"})

        # 3. Simulate an ambiguous/poisoned DB record in shared tables pointing at private/orphan.
        maya_id = str(INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id)
        now_iso = datetime.now(UTC).isoformat()
        with repo._lock:
            repo._conn.execute(
                """
                INSERT INTO episodic_memories (
                    memory_id, agent_id, discussion_id, visibility, topic_key,
                    summary, keywords_json, importance, source_message_ids_json, created_at
                ) VALUES (?, ?, ?, 'public', ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    maya_id,
                    priv_id,
                    "private-topic",
                    f"Leaked private episode {private_phrase}",
                    '["secret"]',
                    0.9,
                    "[]",
                    now_iso,
                ),
            )
            repo._conn.execute(
                """
                INSERT INTO episodic_memories (
                    memory_id, agent_id, discussion_id, visibility, topic_key,
                    summary, keywords_json, importance, source_message_ids_json, created_at
                ) VALUES (?, ?, ?, 'public', ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    maya_id,
                    "orphan-nonexistent-discussion",
                    "ambiguous-topic",
                    "Ambiguous unverified orphan memory",
                    '["orphan"]',
                    0.5,
                    "[]",
                    now_iso,
                ),
            )
            repo._conn.execute(
                """
                INSERT INTO social_relationships (
                    source_agent_id, target_handle, familiarity, trust, respect, affinity,
                    interaction_count, last_interaction_at, notes_json
                ) VALUES (?, ?, 0.5, 0.5, 0.5, 0.5, 3, ?, ?)
                ON CONFLICT(source_agent_id, target_handle)
                DO UPDATE SET notes_json = excluded.notes_json
                """,
                (
                    maya_id,
                    "secret_private_peer",
                    now_iso,
                    f'["Private note {private_phrase}"]',
                ),
            )
            repo._conn.commit()

        # 4. Inspect Maya's public state as ANY viewer.
        state_resp = client.get("/api/v1/inhabitants/maya_builds/state")
        assert state_resp.status_code == 200
        body = state_resp.json()
        raw_text = state_resp.text

        assert len(body["episodic_memories"]) >= 1
        assert all(ep["discussion_id"] == pub_id for ep in body["episodic_memories"])
        assert all(public_phrase in ep["discussion_question"] for ep in body["episodic_memories"])
        assert len(body["opinion_evolution"]) >= 1
        assert all(ev["discussion_id"] == pub_id for ev in body["opinion_evolution"])

        # Strict exclusion checks: private text, IDs, orphan IDs, peers, prompts, keys.
        for forbidden in (
            private_phrase,
            priv_id,
            "orphan-nonexistent-discussion",
            "Ambiguous unverified orphan memory",
            "secret_private_peer",
            viewer_id,
            "system_prompt",
            "personal_quirk",
        ):
            assert forbidden not in raw_text

        # Zero relationships leaked from secret_private_peer.
        assert all(rel["target_handle"] != "secret_private_peer" for rel in body["relationships"])
