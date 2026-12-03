"""Integration tests for C1 SPA static serving, API precedence, and CORS config."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class _StaticTestRouter:
    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        _ = request
        raise ModelUnavailableError("Test offline model router")

    async def get_status(self) -> ProviderStatusSnapshot:
        return ProviderStatusSnapshot(
            local_available=False,
            local_models=(),
            free_cloud_providers=(),
            active_default_model=None,
            fallback_active=False,
            fallback_notice=None,
            zero_cost_enforced=True,
        )


def _create_isolated_dist(root: Path) -> Path:
    dist_dir = root / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>Virtual Society SPA</div></body></html>",
        encoding="utf-8",
    )
    (assets_dir / "app-test123.js").write_text(
        "console.log('virtual-society-bundle');",
        encoding="utf-8",
    )
    (assets_dir / "app-test123.css").write_text(
        "body { color: #f3f4f6; }",
        encoding="utf-8",
    )
    (root / "secret.txt").write_text("do-not-expose", encoding="utf-8")
    return dist_dir


def test_spa_serving_fallback_assets_and_api_precedence(tmp_path: Path) -> None:
    """Built SPA is served on /, falls back for client routes, and keeps /health & /api priority."""
    dist_dir = _create_isolated_dist(tmp_path)
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(
        repository=repo,
        model_router=_StaticTestRouter(),
        research_enabled=False,
    )
    app = create_app(
        discussion_service=service,
        frontend_dist_dir=dist_dir,
        serve_frontend=True,
    )

    with TestClient(app) as client:
        # 1. Root serves built index.html.
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Virtual Society SPA" in root_resp.text
        assert root_resp.headers["content-type"].startswith("text/html")

        # 2. Client-side deep route falls back to index.html.
        route_resp = client.get("/d/some-discussion-id")
        assert route_resp.status_code == 200
        assert "Virtual Society SPA" in route_resp.text

        # 3. Static JS & CSS assets are served with correct contents and MIME types.
        js_resp = client.get("/assets/app-test123.js")
        assert js_resp.status_code == 200
        assert "virtual-society-bundle" in js_resp.text

        css_resp = client.get("/assets/app-test123.css")
        assert css_resp.status_code == 200
        assert "color: #f3f4f6" in css_resp.text

        # Missing hashed asset returns 404 instead of masquerading as HTML.
        missing_asset = client.get("/assets/does-not-exist.js")
        assert missing_asset.status_code == 404

        # 4. /health and /api/v1/* endpoints remain intact and take precedence.
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {
            "status": "ok",
            "service": "virtual-society-backend",
        }

        inhabitants_resp = client.get("/api/v1/inhabitants")
        assert inhabitants_resp.status_code == 200
        assert len(inhabitants_resp.json()["items"]) == 10

        # 5. Unknown API routes return JSON 404, never frontend HTML.
        unknown_api_get = client.get("/api/v1/does-not-exist")
        assert unknown_api_get.status_code == 404
        assert "text/html" not in unknown_api_get.headers.get("content-type", "")
        assert unknown_api_get.json() == {"detail": "Not Found"}

        unknown_api_root = client.get("/api/unknown")
        assert unknown_api_root.status_code == 404
        assert unknown_api_root.json() == {"detail": "Not Found"}

        # 6. Directory traversal attempts outside dist_dir cannot expose sibling files.
        traversal_resp = client.get("/%2e%2e/secret.txt")
        assert traversal_resp.status_code in {404}
        assert "do-not-expose" not in traversal_resp.text


def test_missing_frontend_dist_and_disable_flag_do_not_break_startup(tmp_path: Path) -> None:
    """Missing dist directory or serve_frontend=False leaves API healthy and / as 404."""
    missing_dist = tmp_path / "missing-dist"
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(
        repository=repo,
        model_router=_StaticTestRouter(),
        research_enabled=False,
    )
    app_missing = create_app(
        discussion_service=service,
        frontend_dist_dir=missing_dist,
        serve_frontend=True,
    )
    with TestClient(app_missing) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/inhabitants").status_code == 200
        assert client.get("/").status_code == 404

    existing_dist = _create_isolated_dist(tmp_path)
    app_disabled = create_app(
        discussion_service=service,
        frontend_dist_dir=existing_dist,
        serve_frontend=False,
    )
    with TestClient(app_disabled) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 404


def test_cors_respects_configured_origins_and_rejects_wildcard_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CORS defaults to Vite dev origins, honors env overrides, and blocks arbitrary origins."""
    repo = SQLiteSocietyRepository(":memory:")
    service = DiscussionService(
        repository=repo,
        model_router=_StaticTestRouter(),
        research_enabled=False,
    )

    # Default local Vite origins preserved when env unset.
    monkeypatch.delenv("VIRTUAL_SOCIETY_CORS_ORIGINS", raising=False)
    default_app = create_app(discussion_service=service, frontend_dist_dir=tmp_path / "none")
    with TestClient(default_app) as client:
        ok_preflight = client.options(
            "/api/v1/inhabitants",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok_preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert ok_preflight.headers.get("access-control-allow-credentials") == "true"

        blocked_preflight = client.options(
            "/api/v1/inhabitants",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in blocked_preflight.headers

    # Explicit env override honors configured origins only.
    monkeypatch.setenv("VIRTUAL_SOCIETY_CORS_ORIGINS", "http://127.0.0.1:4173, https://app.local")
    custom_app = create_app(discussion_service=service, frontend_dist_dir=tmp_path / "none")
    with TestClient(custom_app) as client:
        allowed = client.get("/health", headers={"Origin": "http://127.0.0.1:4173"})
        assert allowed.headers.get("access-control-allow-origin") == "http://127.0.0.1:4173"

        disallowed_vite = client.get("/health", headers={"Origin": "http://localhost:5173"})
        assert "access-control-allow-origin" not in disallowed_vite.headers

    # Wildcard configuration cannot enable credentialed arbitrary cross-origin access.
    monkeypatch.setenv("VIRTUAL_SOCIETY_CORS_ORIGINS", "*")
    wildcard_app = create_app(discussion_service=service, frontend_dist_dir=tmp_path / "none")
    with TestClient(wildcard_app) as client:
        evil_req = client.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in evil_req.headers
        assert evil_req.headers.get("access-control-allow-credentials") != "true"
