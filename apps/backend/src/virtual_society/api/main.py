"""FastAPI entry point for the Virtual Society backend and unified V1.0 runtime."""

import logging
import os
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from virtual_society.api.routes.discussions import router as discussions_router
from virtual_society.core.config import (
    diagnose_ollama_readiness,
    load_environment_files,
    validate_sqlite_db_path,
)
from virtual_society.gateway.router import TextModelGateway
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SocietyRepository

load_environment_files()

_STARTUP_LOGGER = logging.getLogger("virtual_society.startup")

_DEFAULT_LOCAL_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
_FALSY_VALUES = frozenset({"0", "false", "no", "off"})
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def default_frontend_dist_dir() -> Path:
    """Return the canonical ``apps/web/dist`` directory relative to the repo root."""
    return Path(__file__).resolve().parents[5] / "apps" / "web" / "dist"


def resolve_cors_origins(
    explicit_origins: Sequence[str] | None = None,
    *,
    env_value: str | None = None,
) -> list[str]:
    """Resolve explicit CORS origins safely, never allowing wildcards with credentials."""
    if explicit_origins is not None:
        candidates = [origin.strip().rstrip("/") for origin in explicit_origins]
    else:
        raw = os.getenv("VIRTUAL_SOCIETY_CORS_ORIGINS") if env_value is None else env_value
        if raw is None or not raw.strip():
            return list(_DEFAULT_LOCAL_CORS_ORIGINS)
        candidates = [part.strip().rstrip("/") for part in raw.split(",")]

    sanitized: list[str] = []
    for candidate in candidates:
        if not candidate or "*" in candidate:
            continue
        if candidate not in sanitized:
            sanitized.append(candidate)
    return sanitized


def resolve_serve_frontend(explicit_value: bool | None = None) -> bool:
    """Determine whether FastAPI should serve the built frontend SPA when available."""
    if explicit_value is not None:
        return explicit_value
    raw = os.getenv("VIRTUAL_SOCIETY_SERVE_FRONTEND")
    if raw is None:
        return True
    normalized = raw.strip().lower()
    if normalized in _FALSY_VALUES:
        return False
    if normalized in _TRUTHY_VALUES or not normalized:
        return True
    return True


def resolve_frontend_dist_dir(explicit_dir: Path | str | None = None) -> Path:
    """Resolve the built frontend directory from argument, env var, or repo default."""
    if explicit_dir is not None:
        return Path(explicit_dir)
    raw = os.getenv("VIRTUAL_SOCIETY_FRONTEND_DIST")
    if raw is not None and raw.strip():
        return Path(raw.strip())
    return default_frontend_dist_dir()


def _register_frontend_routes(application: FastAPI, dist_dir: Path) -> bool:
    """Mount built SPA static assets and index fallback safely if ``dist/index.html`` exists."""
    try:
        resolved_root = dist_dir.resolve()
        index_file = (resolved_root / "index.html").resolve()
    except OSError:
        return False

    if not resolved_root.is_dir() or not index_file.is_file():
        return False
    if not index_file.is_relative_to(resolved_root):
        return False

    @application.api_route(
        "/api",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    @application.api_route(
        "/api/{api_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    def unknown_api_route(api_path: str = "") -> Response:
        """Ensure unmatched API paths always return JSON 404 rather than SPA HTML."""
        _ = api_path
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    @application.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_spa_or_asset(full_path: str) -> Response:
        """Serve static assets inside ``dist_dir`` or fall back to ``index.html`` for SPA routes."""
        normalized = full_path.lstrip("/")
        if normalized == "health" or normalized == "api" or normalized.startswith("api/"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

        if normalized:
            req_path = Path(normalized)
            if ".." in req_path.parts:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
            try:
                candidate = (resolved_root / req_path).resolve()
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Not Found"
                ) from exc

            if not candidate.is_relative_to(resolved_root):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

            if candidate != resolved_root and candidate.is_file():
                if candidate == index_file:
                    return FileResponse(
                        index_file,
                        media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-cache"},
                    )
                return FileResponse(candidate)

            if normalized.startswith("assets/"):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset Not Found")

        return FileResponse(
            index_file,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    return True


def create_app(
    *,
    repository: SocietyRepository | None = None,
    model_router: TextModelGateway | None = None,
    discussion_service: DiscussionService | None = None,
    frontend_dist_dir: Path | str | None = None,
    serve_frontend: bool | None = None,
    cors_origins: Sequence[str] | None = None,
) -> FastAPI:
    """Construct the FastAPI app with optional injected repository/model router for tests."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        load_environment_files()
        active_service = getattr(application.state, "discussion_service", None)
        if active_service is None:
            application.state.discussion_service = discussion_service or DiscussionService(
                repository=repository,
                model_router=model_router,
            )
            active_service = application.state.discussion_service
        else:
            active_service.recover_interrupted_discussions()

        db_path = getattr(active_service.repository, "db_path", None)
        if db_path is not None:
            validate_sqlite_db_path(db_path)

        if getattr(active_service.model_router, "_transport", None) is None:
            provider_status = await active_service.get_provider_status()
            ollama_diag = diagnose_ollama_readiness(provider_status)
            if ollama_diag.status == "ready":
                _STARTUP_LOGGER.info(ollama_diag.message)
            else:
                _STARTUP_LOGGER.warning(ollama_diag.message)

        try:
            yield
        finally:
            active_service = getattr(application.state, "discussion_service", None)
            if active_service is not None:
                await active_service.shutdown()

    application = FastAPI(
        title="Virtual Society API",
        version="0.1.0",
        description="Modular monolith backend service for Virtual Society.",
        lifespan=lifespan,
    )
    if discussion_service is not None or repository is not None or model_router is not None:
        application.state.discussion_service = discussion_service or DiscussionService(
            repository=repository,
            model_router=model_router,
        )

    allowed_origins = resolve_cors_origins(cors_origins)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=bool(allowed_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["system"])
    def health_check() -> dict[str, str]:
        """Return a minimal service liveness status."""
        return {"status": "ok", "service": "virtual-society-backend"}

    application.include_router(discussions_router)

    if resolve_serve_frontend(serve_frontend):
        dist_dir = resolve_frontend_dist_dir(frontend_dist_dir)
        _register_frontend_routes(application, dist_dir)

    return application


app = create_app()
