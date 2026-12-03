"""Integration and redaction tests for GET /api/v1/diagnostics and structured logging."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.core.logging import log_runtime_event, redact_sensitive_text
from virtual_society.gateway.router import (
    ChatMessage,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import ModelUsageRecord, SQLiteSocietyRepository


class _ConfigurableStatusRouter:
    """Deterministic fake router for diagnostics status and discussion execution tests."""

    def __init__(
        self,
        snapshot: ProviderStatusSnapshot,
        *,
        fail_generation: bool = False,
    ) -> None:
        self._snapshot = snapshot
        self._fail_generation = fail_generation

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        _ = request
        if self._fail_generation:
            raise ModelUnavailableError("Simulated failure with sk-or-v1-canarysecretkey999")
        return ProviderCallResult(
            text="Structured point grounded in observed trade-offs.",
            provider="ollama",
            model=self._snapshot.configured_local_model or "qwen3.5:9b",
            latency_ms=42.5,
            input_tokens=110,
            output_tokens=28,
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=None,
        )

    async def get_status(self) -> ProviderStatusSnapshot:
        return self._snapshot


def _wait_terminal(
    client: TestClient,
    discussion_id: str,
    *,
    viewer_id: str,
) -> dict[str, Any]:
    for _ in range(80):
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        assert resp.status_code == 200
        doc = resp.json()
        if doc["status"] in {"completed", "stopped", "paused_no_model", "failed"}:
            return doc
        time.sleep(0.025)
    raise AssertionError("Timed out waiting for terminal discussion status")


def test_diagnostics_reports_ready_health_usage_and_privacy_without_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/v1/diagnostics summarizes health, usage, and privacy without leaking data."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-canary-openrouter-secret-12345")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_canary_groq_secret_67890")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyCanaryGeminiSecretKey1234567890")

    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html><body>OK</body></html>", encoding="utf-8")

    db_file = tmp_path / "sensitive-db-folder" / "society.db"
    repo = SQLiteSocietyRepository(db_file)
    snapshot = ProviderStatusSnapshot(
        local_available=True,
        local_models=("qwen3.5:9b", "gemma3:4b"),
        free_cloud_providers=("openrouter",),
        active_default_model="meta-llama/llama-3.3-70b-instruct:free",
        fallback_active=False,
        fallback_notice=None,
        zero_cost_enforced=True,
        ollama_reachable=True,
        configured_local_model="qwen3.5:9b",
        configured_local_model_available=True,
        cloud_private_allowed=False,
    )
    service = DiscussionService(
        repository=repo,
        model_router=_ConfigurableStatusRouter(snapshot),
        research_enabled=False,
    )
    app = create_app(
        discussion_service=service,
        frontend_dist_dir=dist_dir,
        serve_frontend=True,
    )

    try:
        with TestClient(app) as client:
            priv_canary = "CANARY_PRIVATE_PROMPT_ALPHA_9981"
            viewer_canary = "viewer-secret-canary-4411"
            created = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_canary},
                json={"question": priv_canary, "visibility": "private"},
            )
            assert created.status_code == 201
            doc = _wait_terminal(client, created.json()["id"], viewer_id=viewer_canary)
            assert doc["status"] == "completed"

            # Add one failed ledger entry alongside recorded ok entries to test breakdown.
            repo.record_model_usage(
                ModelUsageRecord(
                    id="err-usage-1",
                    discussion_id=created.json()["id"],
                    agent_handle="maya_builds",
                    task_type="social_turn",
                    provider="openrouter",
                    model="meta-llama/llama-3.3-70b-instruct:free",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=100.0,
                    cost_usd=0.0,
                    fallback_used=False,
                    status="error",
                    created_at=repo.get_discussion_internal(created.json()["id"]).created_at,
                )
            )

            resp = client.get("/api/v1/diagnostics", headers={"X-Viewer-Id": viewer_canary})
            assert resp.status_code == 200
            payload = resp.json()

            assert payload["application"] == {
                "service": "virtual-society-backend",
                "version": "0.1.0",
                "runtime_status": "ready",
                "database_status": "available",
                "spa_serving_enabled": True,
                "spa_dist_available": True,
            }
            assert payload["inference"] == {
                "local_status": "ready",
                "ollama_reachable": True,
                "configured_local_model": "qwen3.5:9b",
                "configured_local_model_available": True,
                "installed_local_models": ["qwen3.5:9b", "gemma3:4b"],
                "active_default_provider": "openrouter",
                "active_default_model": "meta-llama/llama-3.3-70b-instruct:free",
                "configured_free_cloud_providers": ["openrouter"],
                "cloud_keys_live_verified": False,
                "zero_cost_enforced": True,
                "troubleshooting_hint": None,
            }
            usage = payload["recent_usage"]
            assert usage["status"] == "available"
            assert usage["recent_window_limit"] == 100
            assert usage["total_calls"] >= 2
            assert usage["ok_calls"] >= 1
            assert usage["error_calls"] == 1
            assert usage["avg_latency_ms"] is not None
            assert usage["median_latency_ms"] is not None
            assert usage["max_latency_ms"] is not None
            assert usage["total_input_tokens"] > 0
            assert usage["total_output_tokens"] > 0
            providers = {item["provider"]: item for item in usage["by_provider"]}
            assert "ollama" in providers
            assert providers["openrouter"]["error_calls"] == 1

            assert payload["privacy"] == {
                "allow_cloud_private": False,
                "private_local_only_enforced": True,
                "policy_summary": (
                    "Private discussions stay local-only on Ollama unless "
                    "VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true."
                ),
                "telemetry_redacted": True,
            }

            raw_json = json.dumps(payload)
            for forbidden in (
                "sk-or-v1-canary-openrouter-secret-12345",
                "gsk_canary_groq_secret_67890",
                "AIzaSyCanaryGeminiSecretKey1234567890",
                priv_canary,
                viewer_canary,
                "sensitive-db-folder",
                "society.db",
                str(dist_dir),
                "Structured point grounded",
            ):
                assert forbidden not in raw_json
    finally:
        repo.close()


def test_diagnostics_handles_ollama_unreachable_and_missing_model_states() -> None:
    """Diagnostics reports honest local readiness states and troubleshooting steps."""
    unreachable_repo = SQLiteSocietyRepository(":memory:")
    unreachable_service = DiscussionService(
        repository=unreachable_repo,
        model_router=_ConfigurableStatusRouter(
            ProviderStatusSnapshot(
                local_available=False,
                local_models=(),
                free_cloud_providers=(),
                active_default_model=None,
                fallback_active=False,
                fallback_notice=None,
                ollama_reachable=False,
                configured_local_model="qwen3.5:9b",
                configured_local_model_available=False,
                cloud_private_allowed=False,
            )
        ),
        research_enabled=False,
    )
    with TestClient(create_app(discussion_service=unreachable_service, serve_frontend=False)) as c:
        resp = c.get("/api/v1/diagnostics")
        assert resp.status_code == 200
        body = resp.json()
        assert body["application"]["runtime_status"] == "degraded"
        assert body["inference"]["local_status"] == "unreachable"
        assert body["inference"]["configured_free_cloud_providers"] == []
        assert body["inference"]["cloud_keys_live_verified"] is False
        assert "ollama serve" in (body["inference"]["troubleshooting_hint"] or "")
        assert body["recent_usage"]["total_calls"] == 0
        assert body["recent_usage"]["avg_latency_ms"] is None
    unreachable_repo.close()

    missing_repo = SQLiteSocietyRepository(":memory:")
    missing_service = DiscussionService(
        repository=missing_repo,
        model_router=_ConfigurableStatusRouter(
            ProviderStatusSnapshot(
                local_available=False,
                local_models=("gemma3:4b",),
                free_cloud_providers=(),
                active_default_model=None,
                fallback_active=False,
                fallback_notice=None,
                ollama_reachable=True,
                configured_local_model="qwen3.5:9b",
                configured_local_model_available=False,
                cloud_private_allowed=True,
            )
        ),
        research_enabled=False,
    )
    with TestClient(create_app(discussion_service=missing_service, serve_frontend=False)) as c:
        resp = c.get("/api/v1/diagnostics")
        assert resp.status_code == 200
        body = resp.json()
        assert body["application"]["runtime_status"] == "degraded"
        assert body["inference"]["local_status"] == "model_missing"
        assert body["inference"]["installed_local_models"] == ["gemma3:4b"]
        assert "ollama pull qwen3.5:9b" in (body["inference"]["troubleshooting_hint"] or "")
        assert body["privacy"]["allow_cloud_private"] is True
        assert body["privacy"]["private_local_only_enforced"] is False
    missing_repo.close()


def test_diagnostics_handles_readonly_and_unavailable_sqlite_safely() -> None:
    """Read-only or unavailable SQLite yields degraded status instead of leaking errors."""
    readonly_repo = SQLiteSocietyRepository(":memory:")
    readonly_repo._conn.execute("PRAGMA query_only = ON;")
    snapshot = ProviderStatusSnapshot(
        local_available=True,
        local_models=("qwen3.5:9b",),
        free_cloud_providers=(),
        active_default_model="qwen3.5:9b",
        fallback_active=True,
        fallback_notice=None,
        ollama_reachable=True,
        configured_local_model="qwen3.5:9b",
        configured_local_model_available=True,
        cloud_private_allowed=False,
    )
    service_ro = DiscussionService(
        repository=readonly_repo,
        model_router=_ConfigurableStatusRouter(snapshot),
        research_enabled=False,
    )
    with TestClient(create_app(discussion_service=service_ro, serve_frontend=False)) as c:
        resp = c.get("/api/v1/diagnostics")
        assert resp.status_code == 200
        body = resp.json()
        assert body["application"]["database_status"] == "read_only"
        assert body["application"]["runtime_status"] == "degraded"
        assert "read-only" in (body["inference"]["troubleshooting_hint"] or "").lower()
    readonly_repo.close()

    closed_repo = SQLiteSocietyRepository(":memory:")
    closed_service = DiscussionService(
        repository=closed_repo,
        model_router=_ConfigurableStatusRouter(snapshot),
        research_enabled=False,
    )
    app = create_app(discussion_service=closed_service, serve_frontend=False)
    with TestClient(app) as c:
        closed_repo.close()
        resp = c.get("/api/v1/diagnostics")
        assert resp.status_code == 200
        body = resp.json()
        assert body["application"]["database_status"] == "unavailable"
        assert body["application"]["runtime_status"] == "degraded"
        assert body["recent_usage"]["status"] == "unavailable"
        assert body["recent_usage"]["total_calls"] == 0


def test_structured_logging_and_redaction_never_leak_secrets_or_prompts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Router and runtime event logs emit structured JSON with secrets and keys scrubbed."""
    gemini_secret = "AIzaSySuperSecretGeminiKeyForTest999"
    groq_secret = "gsk_SuperSecretGroqKeyForTest999"
    prompt_canary = "CANARY_SECRET_USER_PROMPT_XYZ"

    scrubbed = redact_sensitive_text(
        f"GET https://example.test/models?key={gemini_secret} failed bearer {groq_secret} "
        f"X-Viewer-Id=viewer-private-123"
    )
    assert gemini_secret not in scrubbed
    assert groq_secret not in scrubbed
    assert "viewer-private-123" not in scrubbed

    async def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, request=request, json={"error": "unavailable"})

    router = ModelRouter(
        ModelRouterConfig(
            gemini_api_key=gemini_secret,
            enable_gemini_free=True,
            groq_api_key=groq_secret,
            openrouter_api_key=None,
            ollama_model="qwen3.5:9b",
        ),
        transport=httpx.MockTransport(failing_handler),
    )

    caplog.set_level(logging.INFO, logger="virtual_society")
    import asyncio

    with pytest.raises(ModelUnavailableError):
        asyncio.run(
            router.generate(
                ModelCallRequest(
                    messages=(ChatMessage(role="user", content=prompt_canary),),
                    visibility="public",
                    task_type="initial_opinion",
                )
            )
        )

    log_runtime_event(
        "virtual_society.test",
        "runtime_check",
        provider="gemini",
        message=f"https://api.example/run?key={gemini_secret}",
        extra_secrets=(gemini_secret,),
    )

    structured_records = [rec for rec in caplog.records if rec.name.startswith("virtual_society.")]
    assert len(structured_records) >= 3
    for rec in structured_records:
        raw_msg = rec.getMessage()
        parsed = json.loads(raw_msg)
        assert "event_type" in parsed
        assert "timestamp" in parsed
        assert gemini_secret not in raw_msg
        assert groq_secret not in raw_msg
        assert prompt_canary not in raw_msg
