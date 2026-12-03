"""Environment loading, SQLite path validation, and local startup diagnostics."""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

from virtual_society.gateway.router import ProviderStatusSnapshot

DEFAULT_DB_PATH = Path(__file__).resolve().parents[3] / "data" / "virtual_society.db"


class DatabaseConfigError(RuntimeError):
    """Raised when the configured SQLite database location is invalid or unwritable."""


@dataclass(frozen=True, slots=True)
class OllamaDiagnostic:
    """Structured local-inference readiness diagnostic distilled from provider status."""

    status: Literal["ready", "model_missing", "unreachable"]
    model: str
    message: str


_FALSY_VALUES = frozenset({"0", "false", "no", "off"})
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def default_repo_root() -> Path:
    """Return the repository root directory relative to this module."""
    return Path(__file__).resolve().parents[5]


def default_frontend_dist_dir() -> Path:
    """Return the canonical ``apps/web/dist`` directory relative to the repo root."""
    return default_repo_root() / "apps" / "web" / "dist"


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


def resolve_db_path(explicit_path: str | Path | None = None) -> str:
    """Resolve the SQLite file path from argument, environment, or default data path."""
    if explicit_path is not None:
        return str(explicit_path)
    env_path = os.getenv("VIRTUAL_SOCIETY_DB_PATH")
    if env_path and env_path.strip():
        return env_path.strip()
    return str(DEFAULT_DB_PATH)


def load_environment_files(
    *,
    env_file: Path | str | None = None,
    override: bool = False,
) -> Path | None:
    """Load ``.env`` variables cleanly without overriding existing process environment values."""
    if env_file is not None:
        candidate = Path(env_file)
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate, override=override)
            return candidate
        return None

    repo_env = default_repo_root() / ".env"
    loaded_path: Path | None = None
    if repo_env.is_file():
        load_dotenv(dotenv_path=repo_env, override=override)
        loaded_path = repo_env

    # Also honor a working-directory .env if different from the repo root.
    load_dotenv(override=override)
    return loaded_path


def validate_sqlite_db_path(db_path: str | Path | None = None) -> str:
    """Verify the SQLite parent dir and target file are writable without mutating existing data."""
    resolved = resolve_db_path(db_path)
    if resolved == ":memory:" or resolved.startswith("file:"):
        return resolved

    candidate = Path(resolved)
    if candidate.exists() and candidate.is_dir():
        msg = (
            "SQLite database configuration is invalid: VIRTUAL_SOCIETY_DB_PATH points to a "
            "directory instead of a file."
        )
        raise DatabaseConfigError(msg)

    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        msg = (
            "Cannot prepare the configured SQLite database directory. Verify folder permissions "
            "or set VIRTUAL_SOCIETY_DB_PATH to a writable location."
        )
        raise DatabaseConfigError(msg) from exc

    if candidate.exists():
        try:
            with candidate.open("r+b"):
                pass
        except OSError as exc:
            msg = (
                "The configured SQLite database file is not writable. Check file permissions "
                "or update VIRTUAL_SOCIETY_DB_PATH."
            )
            raise DatabaseConfigError(msg) from exc

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=candidate.parent,
            prefix=".vs-write-check-",
            delete=True,
        ):
            pass
    except OSError as exc:
        msg = (
            "The SQLite database directory is not writable (needed for database and WAL "
            "sidecar files). Check folder permissions or update VIRTUAL_SOCIETY_DB_PATH."
        )
        raise DatabaseConfigError(msg) from exc

    return resolved


def diagnose_ollama_readiness(status: ProviderStatusSnapshot) -> OllamaDiagnostic:
    """Classify local Ollama readiness cleanly into unreachable, model_missing, or ready."""
    model = status.configured_local_model or "qwen3.5:9b"
    if not status.ollama_reachable:
        return OllamaDiagnostic(
            status="unreachable",
            model=model,
            message=(
                "Ollama is unreachable. Existing discussions remain readable; start 'ollama "
                f"serve' and run 'ollama pull {model}' to enable local inference."
            ),
        )
    if not status.configured_local_model_available:
        return OllamaDiagnostic(
            status="model_missing",
            model=model,
            message=(
                f"Ollama is reachable, but configured local model '{model}' is not installed. "
                f"Run 'ollama pull {model}' to enable local inference."
            ),
        )
    return OllamaDiagnostic(
        status="ready",
        model=model,
        message=f"Ollama is ready with configured local model '{model}'.",
    )
