"""FastAPI entry point for the Virtual Society backend service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from virtual_society.api.routes.discussions import router as discussions_router
from virtual_society.gateway.router import TextModelGateway
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SocietyRepository

_LOCAL_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def create_app(
    *,
    repository: SocietyRepository | None = None,
    model_router: TextModelGateway | None = None,
    discussion_service: DiscussionService | None = None,
) -> FastAPI:
    """Construct the FastAPI app with optional injected repository/model router for tests."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        active_service = getattr(application.state, "discussion_service", None)
        if active_service is None:
            application.state.discussion_service = discussion_service or DiscussionService(
                repository=repository,
                model_router=model_router,
            )
        else:
            active_service.recover_interrupted_discussions()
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

    application.add_middleware(
        CORSMiddleware,
        allow_origins=_LOCAL_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["system"])
    def health_check() -> dict[str, str]:
        """Return a minimal service liveness status."""
        return {"status": "ok", "service": "virtual-society-backend"}

    application.include_router(discussions_router)
    return application


app = create_app()
