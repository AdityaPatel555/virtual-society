"""Zero-cost model router: free cloud tiers -> local Ollama fallback -> honest pause."""

import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
from dotenv import load_dotenv

from virtual_society.core.logging import classify_error_category, log_runtime_event

load_dotenv(override=False)

FREE_GROQ_MODELS: frozenset[str] = frozenset(
    {
        "llama-3.1-8b-instant",
        "llama-3.3-70b-versatile",
        "gemma2-9b-it",
        "qwen/qwen3-32b",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "llama3-8b-8192",
        "llama3-70b-8192",
    }
)

FREE_GEMINI_MODELS: frozenset[str] = frozenset(
    {
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-1.5-flash",
        "gemini-1.5-flash-8b",
    }
)

DEFAULT_OPENROUTER_MODEL = "meta-llama/llama-3.3-70b-instruct:free"
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"
DEFAULT_GEMINI_MODEL = "gemini-2.0-flash"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen3.5:9b"
_CLOUD_PROVIDERS: frozenset[str] = frozenset({"openrouter", "groq", "gemini"})
_KNOWN_PROVIDERS: frozenset[str] = _CLOUD_PROVIDERS | frozenset({"ollama"})


class PaidEndpointForbiddenError(ValueError):
    """Raised whenever a caller or configuration selects a non-free model or paid endpoint."""


class ModelUnavailableError(RuntimeError):
    """Raised when no permitted free cloud or local Ollama model responds."""


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """Single prompt message for model inference."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class ModelCallRequest:
    """Provider-neutral model generation request."""

    messages: tuple[ChatMessage, ...]
    visibility: Literal["public", "private"]
    task_type: str = "comment"
    agent_handle: str = "system"
    temperature: float = 0.7
    max_tokens: int = 360
    response_format_json: bool = False
    preferred_model: str | None = None
    preferred_provider: str | None = None
    response_json_schema: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ProviderCallResult:
    """Normalized zero-cost inference output with token, latency, and disclosure metadata."""

    text: str
    provider: str
    model: str
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    fallback_used: bool = False
    fallback_notice: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderStatusSnapshot:
    """Public-safe status snapshot of configured free cloud and local Ollama providers."""

    local_available: bool
    local_models: tuple[str, ...]
    free_cloud_providers: tuple[str, ...]
    active_default_model: str | None
    fallback_active: bool
    fallback_notice: str | None
    zero_cost_enforced: Literal[True] = True
    ollama_reachable: bool | None = None
    configured_local_model: str | None = None
    configured_local_model_available: bool | None = None
    cloud_private_allowed: bool = False


class TextModelGateway(Protocol):
    """Asynchronous text generation interface used by the discussion orchestrator."""

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        """Execute a zero-cost inference call or raise ``ModelUnavailableError``."""
        ...

    async def get_status(self) -> ProviderStatusSnapshot:
        """Inspect available zero-cost providers without exposing secrets."""
        ...


def _env_truthy(name: str, *, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_value(name: str) -> str | None:
    raw = os.getenv(name)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _is_local_model_installed(configured_model: str, installed_models: Sequence[str]) -> bool:
    """Match an Ollama model tag exactly (or allow ':latest' only for untagged names)."""
    target = configured_model.strip()
    if not target:
        return False
    installed = {model.strip() for model in installed_models if model and model.strip()}
    if target in installed:
        return True
    last_segment = target.rsplit("/", 1)[-1]
    if ":" not in last_segment:
        return f"{target}:latest" in installed
    return False


def build_local_fallback_notice(model: str) -> str:
    """Return the exact user-facing disclosure string for local Ollama fallback."""
    return f"Using local fallback model ({model}). Responses may be slower or less capable."


def validate_zero_cost_target(provider: str, model: str) -> None:
    """Reject any non-free provider or non-free model with ``PaidEndpointForbiddenError``."""
    normalized_provider = provider.strip().lower()
    normalized_model = model.strip()
    if not normalized_model:
        msg = "Model identifier must be non-empty."
        raise PaidEndpointForbiddenError(msg)

    lowered = normalized_model.lower()
    if normalized_provider == "openrouter":
        if not lowered.endswith(":free"):
            msg = (
                f"Paid or unverified OpenRouter model '{normalized_model}' is forbidden; "
                "only ':free' models with allow_fallbacks=false are permitted."
            )
            raise PaidEndpointForbiddenError(msg)
        return
    if normalized_provider == "groq":
        if normalized_model not in FREE_GROQ_MODELS:
            msg = (
                f"Model '{normalized_model}' is not in the free-tier Groq allowlist; "
                "paid endpoints are forbidden."
            )
            raise PaidEndpointForbiddenError(msg)
        return
    if normalized_provider == "gemini":
        if normalized_model not in FREE_GEMINI_MODELS:
            msg = (
                f"Model '{normalized_model}' is not in the free-tier Gemini allowlist; "
                "paid models are forbidden."
            )
            raise PaidEndpointForbiddenError(msg)
        return
    if normalized_provider == "ollama":
        return

    msg = f"Provider '{provider}' is not an authorized zero-cost provider."
    raise PaidEndpointForbiddenError(msg)


@dataclass(slots=True)
class ModelRouterConfig:
    """Runtime configuration resolved from environment variables (no secrets exposed)."""

    openrouter_api_key: str | None = None
    openrouter_model: str = DEFAULT_OPENROUTER_MODEL
    groq_api_key: str | None = None
    groq_model: str = DEFAULT_GROQ_MODEL
    gemini_api_key: str | None = None
    gemini_model: str = DEFAULT_GEMINI_MODEL
    enable_gemini_free: bool = True
    allow_cloud_private: bool = False
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    cloud_timeout_seconds: float = 30.0
    ollama_timeout_seconds: float = 90.0
    ollama_keep_alive: str = "15m"
    extra_blocked_models: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_env(cls) -> "ModelRouterConfig":
        """Build a router configuration from process environment variables."""
        return cls(
            openrouter_api_key=_env_value("OPENROUTER_API_KEY"),
            openrouter_model=_env_value("OPENROUTER_MODEL") or DEFAULT_OPENROUTER_MODEL,
            groq_api_key=_env_value("GROQ_API_KEY"),
            groq_model=_env_value("GROQ_MODEL") or DEFAULT_GROQ_MODEL,
            gemini_api_key=_env_value("GEMINI_API_KEY"),
            gemini_model=_env_value("GEMINI_FREE_MODEL") or DEFAULT_GEMINI_MODEL,
            enable_gemini_free=_env_truthy("VIRTUAL_SOCIETY_ENABLE_GEMINI_FREE", default=True),
            allow_cloud_private=_env_truthy("VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE", default=False),
            ollama_base_url=(_env_value("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/"),
            ollama_model=_env_value("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL,
        )


class ModelRouter:
    """Zero-cost LLM router supporting free cloud tiers and local Ollama fallback."""

    def __init__(
        self,
        config: ModelRouterConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config or ModelRouterConfig.from_env()
        self._transport = transport

    @property
    def config(self) -> ModelRouterConfig:
        return self._config

    def _build_client(self, timeout_seconds: float) -> httpx.AsyncClient:
        if self._transport is not None:
            return httpx.AsyncClient(transport=self._transport, timeout=timeout_seconds)
        return httpx.AsyncClient(timeout=timeout_seconds)

    def _is_cloud_allowed(self, visibility: str) -> bool:
        """Allow cloud inference only for public visibility or explicit private opt-in."""
        if visibility == "public":
            return True
        if visibility == "private":
            return self._config.allow_cloud_private is True
        return False

    def _assert_cloud_allowed(self, request: ModelCallRequest, provider: str) -> None:
        """Fail closed whenever a private/non-public request targets a cloud provider."""
        if not self._is_cloud_allowed(request.visibility):
            raise PaidEndpointForbiddenError(
                f"Cloud provider '{provider}' cannot be used for private discussions "
                "unless VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true."
            )

    def _configured_cloud_candidates(
        self,
        visibility: Literal["public", "private"],
    ) -> list[tuple[str, str]]:
        if not self._is_cloud_allowed(visibility):
            return []

        candidates: list[tuple[str, str]] = []
        if self._config.openrouter_api_key and self._config.openrouter_api_key.strip():
            validate_zero_cost_target("openrouter", self._config.openrouter_model)
            candidates.append(("openrouter", self._config.openrouter_model))
        if self._config.groq_api_key and self._config.groq_api_key.strip():
            validate_zero_cost_target("groq", self._config.groq_model)
            candidates.append(("groq", self._config.groq_model))
        if (
            self._config.gemini_api_key
            and self._config.gemini_api_key.strip()
            and self._config.enable_gemini_free is True
        ):
            validate_zero_cost_target("gemini", self._config.gemini_model)
            candidates.append(("gemini", self._config.gemini_model))
        return candidates

    def _validate_explicit_preference(self, request: ModelCallRequest) -> None:
        if request.preferred_provider is not None:
            provider = request.preferred_provider.strip().lower()
            if provider not in _KNOWN_PROVIDERS:
                raise PaidEndpointForbiddenError(
                    f"Paid or unknown provider '{request.preferred_provider}' is forbidden."
                )
            if provider in _CLOUD_PROVIDERS:
                self._assert_cloud_allowed(request, provider)
            if request.preferred_model is not None:
                validate_zero_cost_target(provider, request.preferred_model)
        elif request.preferred_model is not None:
            model = request.preferred_model.strip()
            lowered = model.lower()
            if model == self._config.ollama_model:
                return
            if (
                lowered.endswith(":free")
                or model in FREE_GROQ_MODELS
                or model in FREE_GEMINI_MODELS
            ):
                self._assert_cloud_allowed(request, "cloud")
                return
            raise PaidEndpointForbiddenError(
                f"Requested model '{model}' is not an authorized zero-cost model."
            )

    async def _call_cloud_provider(
        self,
        provider: str,
        request: ModelCallRequest,
        model: str,
    ) -> ProviderCallResult:
        """Central cloud dispatch gate enforcing zero-cost and private-mode invariants."""
        validate_zero_cost_target(provider, model)
        self._assert_cloud_allowed(request, provider)
        if provider == "openrouter":
            return await self._call_openrouter(request, model)
        if provider == "groq":
            return await self._call_groq(request, model)
        if provider == "gemini":
            return await self._call_gemini(request, model)
        raise PaidEndpointForbiddenError(f"Provider '{provider}' is not an authorized provider.")

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        """Route a request across free cloud providers and fall back to local Ollama."""
        self._validate_explicit_preference(request)

        candidates = self._configured_cloud_candidates(request.visibility)
        pref = (
            request.preferred_provider.strip().lower()
            if request.preferred_provider is not None
            else None
        )
        if pref is not None:
            if pref == "ollama":
                candidates = []
            else:
                candidates = [c for c in candidates if c[0] == pref]
                if request.preferred_model and candidates:
                    candidates = [(pref, request.preferred_model)]

        errors: list[str] = []
        extra_secrets = tuple(
            k
            for k in (
                self._config.openrouter_api_key,
                self._config.groq_api_key,
                self._config.gemini_api_key,
            )
            if k
        )
        for provider, model in candidates:
            started = time.perf_counter()
            try:
                result = await self._call_cloud_provider(provider, request, model)
                log_runtime_event(
                    "virtual_society.gateway",
                    "inference_succeeded",
                    provider=result.provider,
                    model=result.model,
                    task_type=request.task_type,
                    visibility=request.visibility,
                    duration_ms=result.latency_ms,
                    fallback_used=result.fallback_used,
                    status="ok",
                    extra_secrets=extra_secrets,
                )
                return result
            except PaidEndpointForbiddenError:
                raise
            except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError) as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                category = classify_error_category(exc)
                log_runtime_event(
                    "virtual_society.gateway",
                    "inference_provider_failed",
                    level=logging.WARNING,
                    provider=provider,
                    model=model,
                    task_type=request.task_type,
                    visibility=request.visibility,
                    duration_ms=duration_ms,
                    status="error",
                    error_category=category,
                    extra_secrets=extra_secrets,
                )
                errors.append(f"{provider}: {type(exc).__name__}")
                continue

        # Local Ollama fallback (always allowed for both public and private discussions).
        ollama_model = (
            request.preferred_model
            if pref == "ollama" and request.preferred_model
            else self._config.ollama_model
        )
        ollama_started = time.perf_counter()
        try:
            result = await self._call_ollama(request, ollama_model)
            log_runtime_event(
                "virtual_society.gateway",
                "inference_succeeded",
                provider=result.provider,
                model=result.model,
                task_type=request.task_type,
                visibility=request.visibility,
                duration_ms=result.latency_ms,
                fallback_used=result.fallback_used,
                status="ok",
                extra_secrets=extra_secrets,
            )
            return result
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError) as exc:
            duration_ms = (time.perf_counter() - ollama_started) * 1000.0
            category = classify_error_category(exc)
            log_runtime_event(
                "virtual_society.gateway",
                "inference_provider_failed",
                level=logging.WARNING,
                provider="ollama",
                model=ollama_model,
                task_type=request.task_type,
                visibility=request.visibility,
                duration_ms=duration_ms,
                status="error",
                error_category=category,
                extra_secrets=extra_secrets,
            )
            errors.append(f"ollama: {type(exc).__name__}")

        log_runtime_event(
            "virtual_society.gateway",
            "inference_unavailable",
            level=logging.WARNING,
            task_type=request.task_type,
            visibility=request.visibility,
            status="unavailable",
            error_category="model_unavailable",
            extra_secrets=extra_secrets,
        )
        summary = "; ".join(errors) if errors else "no models configured"
        raise ModelUnavailableError(
            f"No zero-cost model provider could fulfill the request ({summary})."
        )

    async def _call_openrouter(
        self,
        request: ModelCallRequest,
        model: str,
    ) -> ProviderCallResult:
        validate_zero_cost_target("openrouter", model)
        assert self._config.openrouter_api_key is not None
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "provider": {"allow_fallbacks": False},
        }
        if request.response_format_json:
            payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        async with self._build_client(self._config.cloud_timeout_seconds) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._config.openrouter_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        text = str(body["choices"][0]["message"]["content"]).strip()
        if not text:
            raise ValueError("OpenRouter returned empty text")
        usage = body.get("usage", {})
        return ProviderCallResult(
            text=text,
            provider="openrouter",
            model=model,
            latency_ms=latency_ms,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            cost_usd=0.0,
            fallback_used=False,
            fallback_notice=None,
        )

    async def _call_groq(self, request: ModelCallRequest, model: str) -> ProviderCallResult:
        validate_zero_cost_target("groq", model)
        assert self._config.groq_api_key is not None
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.response_format_json:
            payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        async with self._build_client(self._config.cloud_timeout_seconds) as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._config.groq_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        text = str(body["choices"][0]["message"]["content"]).strip()
        if not text:
            raise ValueError("Groq returned empty text")
        usage = body.get("usage", {})
        return ProviderCallResult(
            text=text,
            provider="groq",
            model=model,
            latency_ms=latency_ms,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            cost_usd=0.0,
            fallback_used=False,
            fallback_notice=None,
        )

    async def _call_gemini(self, request: ModelCallRequest, model: str) -> ProviderCallResult:
        validate_zero_cost_target("gemini", model)
        assert self._config.gemini_api_key is not None

        system_parts = [m.content for m in request.messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in request.messages
            if m.role != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        if request.response_format_json:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        started = time.perf_counter()
        async with self._build_client(self._config.cloud_timeout_seconds) as client:
            response = await client.post(
                url,
                headers={
                    "x-goog-api-key": self._config.gemini_api_key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        candidates = body.get("candidates", [])
        if not candidates:
            raise ValueError("Gemini returned no candidates")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not text:
            raise ValueError("Gemini returned empty text")
        usage = body.get("usageMetadata", {})
        return ProviderCallResult(
            text=text,
            provider="gemini",
            model=model,
            latency_ms=latency_ms,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
            cost_usd=0.0,
            fallback_used=False,
            fallback_notice=None,
        )

    async def _call_ollama(self, request: ModelCallRequest, model: str) -> ProviderCallResult:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
            "keep_alive": self._config.ollama_keep_alive,
            "options": {
                "num_ctx": 4096,
                "temperature": request.temperature,
                "top_p": 0.92,
                "top_k": 40,
                "min_p": 0.05,
                "repeat_penalty": 1.16,
                "num_predict": request.max_tokens,
            },
        }
        if request.response_format_json:
            payload["format"] = (
                request.response_json_schema if request.response_json_schema is not None else "json"
            )
        if model.strip().lower().startswith("qwen3"):
            payload["think"] = False

        url = f"{self._config.ollama_base_url}/api/chat"
        started = time.perf_counter()
        async with self._build_client(self._config.ollama_timeout_seconds) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            body = response.json()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        message_obj = body.get("message") or {}
        text = str(message_obj.get("content", "")).strip()
        if not text:
            raise ValueError("Ollama returned empty text")
        return ProviderCallResult(
            text=text,
            provider="ollama",
            model=model,
            latency_ms=latency_ms,
            input_tokens=int(body.get("prompt_eval_count", 0)),
            output_tokens=int(body.get("eval_count", 0)),
            cost_usd=0.0,
            fallback_used=True,
            fallback_notice=build_local_fallback_notice(model),
        )

    async def get_status(self) -> ProviderStatusSnapshot:
        """Probe configured cloud keys and local Ollama tags safely without exposing secrets."""
        cloud = [provider for provider, _ in self._configured_cloud_candidates("public")]
        local_models: list[str] = []
        ollama_reachable = False
        try:
            async with self._build_client(2.0) as client:
                response = await client.get(f"{self._config.ollama_base_url}/api/tags")
                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict) and isinstance(data.get("models", []), list):
                    raw_models = data.get("models", [])
                    local_models = [
                        str(item["name"])
                        for item in raw_models
                        if isinstance(item, dict) and item.get("name")
                    ]
                    ollama_reachable = True
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            ollama_reachable = False

        configured_local_model = self._config.ollama_model
        configured_local_model_available = ollama_reachable and _is_local_model_installed(
            configured_local_model, local_models
        )
        local_available = configured_local_model_available
        fallback_active = not cloud and configured_local_model_available
        fallback_notice = (
            build_local_fallback_notice(configured_local_model) if fallback_active else None
        )
        active_default: str | None = None
        if cloud:
            first_provider = cloud[0]
            if first_provider == "openrouter":
                active_default = self._config.openrouter_model
            elif first_provider == "groq":
                active_default = self._config.groq_model
            elif first_provider == "gemini":
                active_default = self._config.gemini_model
        elif configured_local_model_available:
            active_default = configured_local_model

        return ProviderStatusSnapshot(
            local_available=local_available,
            local_models=tuple(local_models),
            free_cloud_providers=tuple(cloud),
            active_default_model=active_default,
            fallback_active=fallback_active,
            fallback_notice=fallback_notice,
            zero_cost_enforced=True,
            ollama_reachable=ollama_reachable,
            configured_local_model=configured_local_model,
            configured_local_model_available=configured_local_model_available,
            cloud_private_allowed=self._config.allow_cloud_private is True,
        )
