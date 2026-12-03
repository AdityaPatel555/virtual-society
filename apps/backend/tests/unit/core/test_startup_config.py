"""Tests for C3 startup configuration, .env loading, SQLite checks, and Ollama diagnostics."""

import logging
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from virtual_society.api.main import create_app
from virtual_society.core.config import (
    DatabaseConfigError,
    diagnose_ollama_readiness,
    load_environment_files,
    validate_sqlite_db_path,
)
from virtual_society.gateway.router import (
    ModelCallRequest,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository


class _ProbeRouter:
    def __init__(self, status: ProviderStatusSnapshot) -> None:
        self._status = status
        self.generate_calls = 0

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        _ = request
        self.generate_calls += 1
        raise ModelUnavailableError("Should never be called on startup")

    async def get_status(self) -> ProviderStatusSnapshot:
        return self._status


def test_load_environment_files_loads_dotenv_without_overriding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Explicit env file populates missing keys while preserving existing env overrides."""
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text(
        "OLLAMA_MODEL=gemma3:4b\nVIRTUAL_SOCIETY_CORS_ORIGINS=http://127.0.0.1:4173\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("VIRTUAL_SOCIETY_CORS_ORIGINS", "http://localhost:5173")

    loaded = load_environment_files(env_file=dotenv_path)
    assert loaded == dotenv_path
    assert os.getenv("OLLAMA_MODEL") == "gemma3:4b"
    assert os.getenv("VIRTUAL_SOCIETY_CORS_ORIGINS") == "http://localhost:5173"


def test_validate_sqlite_db_path_creates_parent_and_preserves_existing_file(tmp_path: Path) -> None:
    """Validation creates missing parent folders, preserves existing DB bytes, and rejects dirs."""
    assert validate_sqlite_db_path(":memory:") == ":memory:"

    nested_db = tmp_path / "nested" / "sub" / "society.db"
    assert validate_sqlite_db_path(nested_db) == str(nested_db)
    assert nested_db.parent.is_dir()
    # Non-destructive check must not create an empty placeholder DB or leave probe files.
    assert not nested_db.exists()
    assert list(nested_db.parent.iterdir()) == []

    # Existing DB bytes must be untouched.
    existing_db = tmp_path / "existing.db"
    sentinel = b"SQLite format 3\x00existing-data"
    existing_db.write_bytes(sentinel)
    assert validate_sqlite_db_path(existing_db) == str(existing_db)
    assert existing_db.read_bytes() == sentinel

    # Directory path must raise actionable DatabaseConfigError.
    with pytest.raises(DatabaseConfigError, match="directory"):
        validate_sqlite_db_path(tmp_path)


def test_validate_sqlite_db_path_reports_unwritable_file_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Permission failures raise DatabaseConfigError without crashing with raw OS errors."""
    locked_parent = tmp_path / "locked"
    locked_parent.mkdir()
    locked_file = locked_parent / "virtual_society.db"
    locked_file.write_bytes(b"existing")

    original_open = Path.open

    def _deny_write(self: Path, *args: object, **kwargs: object) -> object:
        if self == locked_file and args and args[0] == "r+b":
            raise PermissionError("Access denied")
        return original_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", _deny_write)
    with pytest.raises(DatabaseConfigError, match="not writable"):
        validate_sqlite_db_path(locked_file)


def test_diagnose_ollama_readiness_distinguishes_all_three_states() -> None:
    """Startup diagnostics accurately separate unreachable, missing model, and ready."""
    unreachable = diagnose_ollama_readiness(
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
        )
    )
    assert unreachable.status == "unreachable"
    assert "ollama serve" in unreachable.message

    missing_model = diagnose_ollama_readiness(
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
        )
    )
    assert missing_model.status == "model_missing"
    assert "ollama pull qwen3.5:9b" in missing_model.message

    ready = diagnose_ollama_readiness(
        ProviderStatusSnapshot(
            local_available=True,
            local_models=("qwen3.5:9b",),
            free_cloud_providers=(),
            active_default_model="qwen3.5:9b",
            fallback_active=True,
            fallback_notice="fallback",
            ollama_reachable=True,
            configured_local_model="qwen3.5:9b",
            configured_local_model_available=True,
        )
    )
    assert ready.status == "ready"
    assert "qwen3.5:9b" in ready.message


def test_lifespan_logs_ollama_diagnostic_without_calling_generate(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    """App lifespan logs local Ollama status without calling generation or failing offline."""
    caplog.set_level(logging.INFO, logger="virtual_society.startup")
    repo = SQLiteSocietyRepository(tmp_path / "startup.db")
    router = _ProbeRouter(
        ProviderStatusSnapshot(
            local_available=False,
            local_models=(),
            free_cloud_providers=(),
            active_default_model=None,
            fallback_active=False,
            fallback_notice=None,
            ollama_reachable=True,
            configured_local_model="qwen3.5:9b",
            configured_local_model_available=False,
        )
    )
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)
    app = create_app(discussion_service=service, frontend_dist_dir=tmp_path / "no-dist")

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200

    assert router.generate_calls == 0
    assert any("ollama pull qwen3.5:9b" in rec.message for rec in caplog.records)
    repo.close()
