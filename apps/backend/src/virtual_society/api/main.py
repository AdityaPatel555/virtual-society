"""Minimal FastAPI entry point for the Virtual Society backend scaffold."""

from fastapi import FastAPI

app = FastAPI(
    title="Virtual Society API",
    version="0.1.0",
    description="Foundation backend service for Virtual Society.",
)


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    """Return a minimal service liveness status."""
    return {"status": "ok", "service": "virtual-society-backend"}
