"""Automated tests for the minimal backend health endpoint."""

from fastapi.testclient import TestClient

from virtual_society.api.main import app

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    """Verify GET /health returns HTTP 200 and the expected JSON payload."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "virtual-society-backend",
    }
