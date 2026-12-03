"""Unit tests for zero-cost model routing, privacy policies, and prompt isolation."""

import json

import httpx
import pytest

from virtual_society.cognition.intent import classify_social_intent
from virtual_society.cognition.memory import RetrievedMemory
from virtual_society.cognition.population import (
    INHABITANTS_BY_HANDLE,
    build_initial_cognitive_states,
)
from virtual_society.gateway.prompts import (
    SocialContextSummary,
    ThreadContextMessage,
    build_initial_opinion_prompt,
    build_social_turn_prompt,
    clean_comment_text,
    parse_social_decision,
)
from virtual_society.gateway.router import (
    DEFAULT_OLLAMA_MODEL,
    ChatMessage,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ModelUnavailableError,
    PaidEndpointForbiddenError,
    build_local_fallback_notice,
    validate_zero_cost_target,
)


def test_zero_cost_validator_rejects_paid_models_and_unknown_providers() -> None:
    """Paid or non-allowlisted models fail closed with PaidEndpointForbiddenError."""
    validate_zero_cost_target("openrouter", "meta-llama/llama-3.3-70b-instruct:free")
    validate_zero_cost_target("groq", "llama-3.1-8b-instant")
    validate_zero_cost_target("gemini", "gemini-2.0-flash")
    validate_zero_cost_target("ollama", "gemma3:4b")

    with pytest.raises(PaidEndpointForbiddenError):
        validate_zero_cost_target("openrouter", "openai/gpt-4o")
    with pytest.raises(PaidEndpointForbiddenError):
        validate_zero_cost_target("groq", "gpt-4o-mini")
    with pytest.raises(PaidEndpointForbiddenError):
        validate_zero_cost_target("gemini", "gemini-2.5-pro")
    with pytest.raises(PaidEndpointForbiddenError):
        validate_zero_cost_target("openai", "gpt-4o")


@pytest.mark.anyio
async def test_openrouter_enforces_free_suffix_and_allow_fallbacks_false() -> None:
    """OpenRouter calls enforce ':free' and provider.allow_fallbacks=false, then 429 falls back."""
    seen_requests: list[tuple[str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        seen_requests.append((str(request.url), body))
        if "openrouter.ai" in str(request.url):
            return httpx.Response(429, json={"error": "rate_limited"})
        if str(request.url).endswith("/api/chat"):
            return httpx.Response(
                200,
                json={
                    "message": {"content": "Local fallback response on tracing."},
                    "prompt_eval_count": 120,
                    "eval_count": 28,
                },
            )
        return httpx.Response(404)

    router = ModelRouter(
        ModelRouterConfig(
            openrouter_api_key="or-secret-key",
            openrouter_model="meta-llama/llama-3.3-70b-instruct:free",
            ollama_model="gemma3:4b",
        ),
        transport=httpx.MockTransport(handler),
    )

    result = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Hello"),),
            visibility="public",
        )
    )

    assert result.provider == "ollama"
    assert result.model == "gemma3:4b"
    assert result.cost_usd == 0.0
    assert result.fallback_used is True
    assert result.fallback_notice == build_local_fallback_notice("gemma3:4b")
    assert len(seen_requests) == 2

    or_url, or_payload = seen_requests[0]
    assert "openrouter.ai" in or_url
    assert or_payload["model"] == "meta-llama/llama-3.3-70b-instruct:free"
    assert or_payload["provider"] == {"allow_fallbacks": False}


@pytest.mark.anyio
async def test_gemini_never_used_for_private_visibility_unless_explicitly_allowed() -> None:
    """Gemini free tier works for public visibility and is skipped for private visibility."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": "Gemini public reply."}]}}],
                    "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 15},
                },
            )
        if url.endswith("/api/chat"):
            return httpx.Response(
                200,
                json={"message": {"content": "Private local Ollama reply."}},
            )
        return httpx.Response(404)

    router_default = ModelRouter(
        ModelRouterConfig(
            gemini_api_key="gem-secret",
            gemini_model="gemini-2.0-flash",
            allow_cloud_private=False,
        ),
        transport=httpx.MockTransport(handler),
    )

    pub_res = await router_default.generate(
        ModelCallRequest(messages=(ChatMessage(role="user", content="Q"),), visibility="public")
    )
    assert pub_res.provider == "gemini"
    assert pub_res.fallback_used is False

    called_urls.clear()
    priv_res = await router_default.generate(
        ModelCallRequest(messages=(ChatMessage(role="user", content="Q"),), visibility="private")
    )
    assert priv_res.provider == "ollama"
    assert priv_res.fallback_used is True
    assert all("generativelanguage.googleapis.com" not in u for u in called_urls)

    # Explicitly opting in allows private Gemini when configured.
    router_opt_in = ModelRouter(
        ModelRouterConfig(
            gemini_api_key="gem-secret",
            gemini_model="gemini-2.0-flash",
            allow_cloud_private=True,
        ),
        transport=httpx.MockTransport(handler),
    )
    opt_in_res = await router_opt_in.generate(
        ModelCallRequest(messages=(ChatMessage(role="user", content="Q"),), visibility="private")
    )
    assert opt_in_res.provider == "gemini"


@pytest.mark.anyio
async def test_model_unavailable_raises_honest_error_and_status_hides_secrets() -> None:
    """When neither cloud nor Ollama responds, raise ModelUnavailableError without fake text."""

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    router = ModelRouter(
        ModelRouterConfig(
            openrouter_api_key="super-secret-or-key",
            groq_api_key="super-secret-groq-key",
        ),
        transport=httpx.MockTransport(failing_handler),
    )

    status = await router.get_status()
    assert status.local_available is False
    assert status.zero_cost_enforced is True
    serialized = repr(status)
    assert "super-secret" not in serialized

    with pytest.raises(ModelUnavailableError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Hello"),),
                visibility="public",
            )
        )


def test_phase1_prompt_isolation_and_output_cleaning() -> None:
    """Phase 1 prompts contain zero peer opinions; parser handles CoT stripping and silence."""
    states = build_initial_cognitive_states()
    maya = INHABITANTS_BY_HANDLE["maya_builds"]
    msgs = build_initial_opinion_prompt(
        question="Should city transit be free?",
        topic_key="city-transit-free",
        state=states[maya.profile.agent_id],
        memories=(),
    )
    joined = "\n".join(m.content for m in msgs)
    assert "maya_builds" in joined
    for other_handle in INHABITANTS_BY_HANDLE:
        if other_handle != "maya_builds":
            assert other_handle not in joined

    social_msgs = build_social_turn_prompt(
        question="Should city transit be free?",
        topic_key="city-transit-free",
        state=states[maya.profile.agent_id],
        memories=(),
        thread_messages=[
            ThreadContextMessage(
                author_handle="tessa_k_ops",
                author_type="inhabitant",
                content="Check maintenance budgets first.",
            )
        ],
    )
    assert "u/tessa_k_ops: Check maintenance budgets first." in social_msgs[1].content

    cleaned = clean_comment_text(
        "<think>internal plan</think>\nu/maya_builds: Keep setup simple for newcomers.",
        author_handle="maya_builds",
    )
    assert cleaned == "Keep setup simple for newcomers."

    silent = parse_social_decision(
        '{"should_respond": false, "reply": ""}',
        author_handle="maya_builds",
    )
    assert silent.should_respond is False
    assert silent.reply is None

    spoken = parse_social_decision(
        '{"should_respond": true, "reply": "Good point about budgets, though fares deter riders."}',
        author_handle="maya_builds",
    )
    assert spoken.should_respond is True
    assert "fares deter riders" in (spoken.reply or "")

    pass_turn = parse_social_decision("PASS.", author_handle="maya_builds")
    assert pass_turn.should_respond is False

    malformed_curly = parse_social_decision(
        (
            '{"should_respond": true, "reply": "Verify rollback mechanisms first.\u201d} '
            "115 words. 115 words."
        ),
        author_handle="tessa_k_ops",
    )
    assert malformed_curly.should_respond is True
    assert malformed_curly.reply == "Verify rollback mechanisms first."


@pytest.mark.anyio
async def test_wikipedia_research_skips_private_and_allows_public_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wikipedia research skips private discussions and only hits allowlisted URLs."""
    from virtual_society.gateway.research import fetch_public_wikipedia_context

    monkeypatch.setenv("VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA", "true")
    priv_res = await fetch_public_wikipedia_context("Python language", visibility="private")
    assert priv_res is None

    def wiki_handler(request: httpx.Request) -> httpx.Response:
        if "w/api.php" in str(request.url):
            return httpx.Response(200, json=["Python", ["Python (programming language)"]])
        if "/api/rest_v1/page/summary/" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "extract": "Python is a high-level general-purpose programming language.",
                    "content_urls": {
                        "desktop": {
                            "page": "https://en.wikipedia.org/wiki/Python_(programming_language)"
                        }
                    },
                },
            )
        return httpx.Response(404)

    pub_res = await fetch_public_wikipedia_context(
        "Python programming language",
        visibility="public",
        transport=httpx.MockTransport(wiki_handler),
    )
    assert pub_res is not None
    assert pub_res.url.startswith("https://en.wikipedia.org/")
    assert "high-level" in pub_res.summary


@pytest.mark.anyio
async def test_v4_qwen3_default_model_think_false_and_env_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default Ollama is qwen3.5:9b with think=False, num_ctx=4096, and gemma3 env fallback."""
    assert DEFAULT_OLLAMA_MODEL == "qwen3.5:9b"
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    assert ModelRouterConfig.from_env().ollama_model == "qwen3.5:9b"

    monkeypatch.setenv("OLLAMA_MODEL", "gemma3:4b")
    assert ModelRouterConfig.from_env().ollama_model == "gemma3:4b"

    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"message": {"content": "Concise qwen3 reply."}})

    router = ModelRouter(
        ModelRouterConfig(ollama_model="qwen3.5:9b"),
        transport=httpx.MockTransport(handler),
    )
    res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Hi"),),
            visibility="public",
        )
    )
    assert res.model == "qwen3.5:9b"
    assert captured[0]["think"] is False
    assert captured[0]["options"] == {
        "num_ctx": 4096,
        "temperature": 0.7,
        "top_p": 0.92,
        "top_k": 40,
        "min_p": 0.05,
        "repeat_penalty": 1.16,
        "num_predict": 360,
    }


def test_v4_clean_comment_text_strips_self_you_prefix_and_prompt_priority_order() -> None:
    """clean_comment_text strips @u/you prefixes and prompt sections prioritize context."""
    assert (
        clean_comment_text("@u/you: Warm apple pie wins every time.", author_handle="maya_builds")
        == "Warm apple pie wins every time."
    )
    assert (
        clean_comment_text('"@you, tell me about yours!"', author_handle="maya_builds")
        == "tell me about yours!"
    )

    states = build_initial_cognitive_states()
    maya = states[INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id]
    from datetime import UTC, datetime
    from uuid import uuid4

    tech_mem = RetrievedMemory(
        kind="episodic",
        memory_id=uuid4(),
        topic_key="fastapi-connection-pool",
        text="Check FastAPI pool timeout logs first.",
        importance=0.95,
        score=0.9,
        created_at=datetime(2026, 11, 28, 12, 0, tzinfo=UTC),
    )

    # On a technical continuation, sections follow (1) direct target -> (2) recent ->
    # (3) own prior -> (4) OP -> (5) memories.
    parent = ThreadContextMessage(
        author_handle="you",
        author_type="human",
        content="@maya_builds What about pool timeouts under burst load?",
        message_id="m-human",
    )
    ancestor = ThreadContextMessage(
        author_handle="tessa_k_ops",
        author_type="inhabitant",
        content="Look at upstream queue depth first.",
        message_id="m-tessa",
    )
    ctx = SocialContextSummary(
        covered_points=("u/kenji_oss: Check DB lock wait times.",),
        own_prior_comment="I start with request latency histograms.",
        recent_exchanges=(ancestor, parent),
        relationship_cues=(),
        thread_id="branch-1",
        conversation_scope="direct_mention",
        parent_message=parent,
        branch_participants=("tessa_k_ops", "you", "maya_builds"),
        ancestor_chain=(ancestor, parent),
    )
    tech_prompt = build_social_turn_prompt(
        question="How should we debug FastAPI endpoint timeouts?",
        topic_key="fastapi-connection-pool",
        state=maya,
        memories=(tech_mem,),
        thread_messages=(ancestor, parent),
        explicitly_mentioned=True,
        social_context=ctx,
        trigger_text="@maya_builds What about pool timeouts under burst load?",
    )
    user_blob = tech_prompt[1].content
    idx_target = user_blob.index("Direct reply target / ancestor chain")
    idx_recent = user_blob.index("Recent messages")
    idx_own = user_blob.index("Your earlier comment")
    idx_op = user_blob.index("Original post (u/you")
    idx_mem = user_blob.index("Relevant public memories you recall")
    assert idx_target < idx_recent < idx_own < idx_op < idx_mem

    # Casual follow-up inside a FastAPI OP mutes the OP and blocks technical memories.
    pie_parent = ThreadContextMessage(
        author_handle="you",
        author_type="human",
        content="@maya_builds Do you like apple pie?",
        message_id="m-pie",
    )
    pie_reply = ThreadContextMessage(
        author_handle="maya_builds",
        author_type="inhabitant",
        content="I love warm apple pie with cinnamon.",
        message_id="m-pie-reply",
    )
    pie_followup = ThreadContextMessage(
        author_handle="you",
        author_type="human",
        content="ohhh nice, can i have some too?",
        message_id="m-pie-2",
    )
    inherited_intent = classify_social_intent(
        "ohhh nice, can i have some too?",
        thread_messages=(pie_parent, pie_reply, pie_followup),
    )
    assert inherited_intent.intent == "casual_preference"
    assert inherited_intent.gate_professional_expertise is True

    casual_prompt = build_social_turn_prompt(
        question="How should we debug FastAPI endpoint timeouts?",
        topic_key="fastapi-connection-pool",
        state=maya,
        memories=(tech_mem,),
        thread_messages=(pie_parent, pie_reply, pie_followup),
        explicitly_mentioned=False,
        intent=inherited_intent,
        social_context=SocialContextSummary(
            covered_points=(),
            own_prior_comment="I love warm apple pie with cinnamon.",
            recent_exchanges=(pie_parent, pie_reply, pie_followup),
            relationship_cues=(),
            thread_id="branch-pie",
            conversation_scope="branch_reply",
            parent_message=pie_followup,
            ancestor_chain=(pie_parent, pie_reply, pie_followup),
        ),
        trigger_text="ohhh nice, can i have some too?",
    )
    casual_blob = "\n".join(m.content for m in casual_prompt)
    assert "FastAPI endpoint timeouts" not in casual_blob
    assert "Check FastAPI pool timeout logs first." not in casual_blob
    assert "CASUAL TOPIC RULE" in casual_blob

    assert (
        clean_comment_text("@kenji_oss I buy that explanation.", author_handle="kenji_oss")
        == "I buy that explanation."
    )
    assert (
        clean_comment_text("@maya_builds what do you think?", author_handle="kenji_oss")
        == "@maya_builds what do you think?"
    )


def _all_cloud_config(*, allow_cloud_private: bool = False) -> ModelRouterConfig:
    return ModelRouterConfig(
        openrouter_api_key="or-secret-key",
        openrouter_model="meta-llama/llama-3.3-70b-instruct:free",
        groq_api_key="groq-secret-key",
        groq_model="llama-3.1-8b-instant",
        gemini_api_key="gemini-secret-key",
        gemini_model="gemini-2.0-flash",
        enable_gemini_free=True,
        allow_cloud_private=allow_cloud_private,
        ollama_model="qwen3.5:9b",
    )


@pytest.mark.anyio
async def test_private_routes_exclusively_to_local_ollama_even_with_all_cloud_keys() -> None:
    """Private visibility with override disabled skips all cloud providers and hits Ollama only."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if url.endswith("/api/chat"):
            return httpx.Response(
                200,
                json={"message": {"content": "Private local Ollama reply."}},
            )
        raise AssertionError(f"Unexpected non-Ollama HTTP request: {url}")

    router = ModelRouter(
        _all_cloud_config(allow_cloud_private=False),
        transport=httpx.MockTransport(handler),
    )

    assert router._configured_cloud_candidates("private") == []

    res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Private journal entry"),),
            visibility="private",
        )
    )
    assert res.provider == "ollama"
    assert res.model == "qwen3.5:9b"
    assert len(called_urls) == 1
    assert called_urls[0] == "http://127.0.0.1:11434/api/chat"


@pytest.mark.anyio
async def test_private_fails_honestly_without_cloud_calls_when_ollama_unavailable() -> None:
    """When Ollama is unavailable for a private discussion, raise without touching cloud."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if url.endswith("/api/chat"):
            raise httpx.ConnectError("connection refused", request=request)
        raise AssertionError(f"Cloud HTTP request must not occur for private visibility: {url}")

    router = ModelRouter(
        _all_cloud_config(allow_cloud_private=False),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ModelUnavailableError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Private reflection"),),
                visibility="private",
            )
        )

    assert called_urls == ["http://127.0.0.1:11434/api/chat"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("preferred_provider", "preferred_model"),
    [
        ("openrouter", None),
        (" OpenRouter ", "meta-llama/llama-3.3-70b-instruct:free"),
        ("groq", None),
        ("GROQ", "llama-3.1-8b-instant"),
        ("gemini", None),
        ("gemini", "gemini-2.0-flash"),
        (None, "meta-llama/llama-3.3-70b-instruct:free"),
        (None, "llama-3.1-8b-instant"),
        (None, "gemini-2.0-flash"),
    ],
)
async def test_private_rejects_explicit_cloud_preferences_without_network_requests(
    preferred_provider: str | None,
    preferred_model: str | None,
) -> None:
    """Explicit cloud provider or cloud model preference on private visibility fails closed."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        return httpx.Response(500)

    router = ModelRouter(
        _all_cloud_config(allow_cloud_private=False),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(PaidEndpointForbiddenError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Secret prompt"),),
                visibility="private",
                preferred_provider=preferred_provider,
                preferred_model=preferred_model,
            )
        )

    assert called_urls == []


@pytest.mark.anyio
async def test_private_allows_cloud_providers_only_when_override_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true enables configured zero-cost cloud routing."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if "openrouter.ai" in url:
            return httpx.Response(503, json={"error": "unavailable"})
        if "api.groq.com" in url:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Groq opted-in private reply."}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 6},
                },
            )
        return httpx.Response(404)

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret")
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret")
    monkeypatch.setenv("VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE", "true")

    cfg = ModelRouterConfig.from_env()
    assert cfg.allow_cloud_private is True

    router = ModelRouter(cfg, transport=httpx.MockTransport(handler))
    res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Opted-in private prompt"),),
            visibility="private",
        )
    )
    assert res.provider == "groq"
    assert res.cost_usd == 0.0
    assert any("openrouter.ai" in u for u in called_urls)
    assert any("api.groq.com" in u for u in called_urls)


@pytest.mark.anyio
async def test_public_preserves_cloud_selection_and_fallback_chain() -> None:
    """Public discussions continue using configured cloud candidates and fallback to Ollama."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if "openrouter.ai" in url:
            return httpx.Response(429, json={"error": "rate_limit"})
        if "api.groq.com" in url:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Public Groq reply."}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8},
                },
            )
        return httpx.Response(404)

    router = ModelRouter(
        _all_cloud_config(allow_cloud_private=False),
        transport=httpx.MockTransport(handler),
    )
    res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Public question"),),
            visibility="public",
        )
    )
    assert res.provider == "groq"
    assert len(called_urls) == 2
    assert "openrouter.ai" in called_urls[0]
    assert "api.groq.com" in called_urls[1]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "raw_override",
    [None, "", "   ", "0", "false", "no", "off", "maybe", "true_ish", "2", "enable"],
)
async def test_missing_or_malformed_env_values_fail_closed_for_private_cloud(
    monkeypatch: pytest.MonkeyPatch,
    raw_override: str | None,
) -> None:
    """Missing or malformed override/flag env values fail closed for cloud private routing."""
    if raw_override is None:
        monkeypatch.delenv("VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE", raising=False)
    else:
        monkeypatch.setenv("VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE", raw_override)
    monkeypatch.setenv("VIRTUAL_SOCIETY_ENABLE_GEMINI_FREE", "not-a-bool")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret")
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret")

    cfg = ModelRouterConfig.from_env()
    assert cfg.allow_cloud_private is False
    assert cfg.enable_gemini_free is False

    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        return httpx.Response(200, json={"message": {"content": "Local only."}})

    router = ModelRouter(cfg, transport=httpx.MockTransport(handler))
    res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Private"),),
            visibility="private",
        )
    )
    assert res.provider == "ollama"
    assert called_urls == ["http://127.0.0.1:11434/api/chat"]


@pytest.mark.anyio
async def test_malformed_visibility_and_non_bool_override_fail_closed() -> None:
    """Malformed runtime visibility or non-boolean config overrides cannot reach cloud."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        return httpx.Response(200, json={"message": {"content": "Local fallback."}})

    bad_cfg = _all_cloud_config(allow_cloud_private=False)
    bad_cfg.allow_cloud_private = "false"  # type: ignore[assignment]
    router = ModelRouter(bad_cfg, transport=httpx.MockTransport(handler))

    res_priv = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Secret"),),
            visibility="private",
        )
    )
    assert res_priv.provider == "ollama"

    res_bad_vis = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Secret"),),
            visibility="PRIVATE",  # type: ignore[arg-type]
        )
    )
    assert res_bad_vis.provider == "ollama"
    assert called_urls == [
        "http://127.0.0.1:11434/api/chat",
        "http://127.0.0.1:11434/api/chat",
    ]


@pytest.mark.anyio
async def test_private_retries_and_fallback_never_bypass_privacy_boundary() -> None:
    """Repeated retries and Ollama transient failures never fall back to cloud adapters."""
    called_urls: list[str] = []
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        url = str(request.url)
        called_urls.append(url)
        if not url.endswith("/api/chat"):
            raise AssertionError(f"Cloud URL contacted on private retry/fallback: {url}")
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "ollama warming up"})
        return httpx.Response(200, json={"message": {"content": "Recovered local reply."}})

    router = ModelRouter(
        _all_cloud_config(allow_cloud_private=False),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ModelUnavailableError):
        await router.generate(
            ModelCallRequest(
                messages=(ChatMessage(role="user", content="Private turn 1"),),
                visibility="private",
            )
        )

    retry_res = await router.generate(
        ModelCallRequest(
            messages=(ChatMessage(role="user", content="Private turn 1 retry"),),
            visibility="private",
        )
    )
    assert retry_res.provider == "ollama"
    assert called_urls == [
        "http://127.0.0.1:11434/api/chat",
        "http://127.0.0.1:11434/api/chat",
    ]


@pytest.mark.anyio
async def test_get_status_distinguishes_ollama_reachability_and_exact_model_installation() -> None:
    """get_status checks actual installed Ollama tags without confusing sizes or leaking keys."""

    def make_tags_router(
        tags: list[str] | Exception,
        *,
        with_cloud: bool = False,
        allow_cloud_private: bool = False,
        ollama_model: str = "qwen3.5:9b",
    ) -> ModelRouter:
        def handler(request: httpx.Request) -> httpx.Response:
            if isinstance(tags, Exception):
                raise tags
            if str(request.url).endswith("/api/tags"):
                return httpx.Response(200, json={"models": [{"name": name} for name in tags]})
            return httpx.Response(404)

        cfg = ModelRouterConfig(
            openrouter_api_key="or-secret-do-not-leak" if with_cloud else None,
            groq_api_key="groq-secret-do-not-leak" if with_cloud else None,
            allow_cloud_private=allow_cloud_private,
            ollama_model=ollama_model,
        )
        return ModelRouter(cfg, transport=httpx.MockTransport(handler))

    # 1. Ollama unreachable + no cloud.
    down_snap = await make_tags_router(httpx.ConnectError("refused")).get_status()
    assert down_snap.ollama_reachable is False
    assert down_snap.configured_local_model == "qwen3.5:9b"
    assert down_snap.configured_local_model_available is False
    assert down_snap.local_available is False
    assert down_snap.active_default_model is None

    # 2. Ollama running (HTTP 200) with empty tags -> reachable, but configured model missing.
    empty_snap = await make_tags_router([]).get_status()
    assert empty_snap.ollama_reachable is True
    assert empty_snap.configured_local_model == "qwen3.5:9b"
    assert empty_snap.configured_local_model_available is False
    assert empty_snap.local_available is False
    assert empty_snap.active_default_model is None

    # 3. Different model/size installed must NOT mark qwen3.5:9b ready.
    other_snap = await make_tags_router(["qwen3.5:4b", "gemma3:4b"]).get_status()
    assert other_snap.ollama_reachable is True
    assert other_snap.local_models == ("qwen3.5:4b", "gemma3:4b")
    assert other_snap.configured_local_model_available is False
    assert other_snap.local_available is False
    assert other_snap.active_default_model is None

    # 4. Exact configured model installed -> ready.
    ready_snap = await make_tags_router(["gemma3:4b", "qwen3.5:9b"]).get_status()
    assert ready_snap.ollama_reachable is True
    assert ready_snap.configured_local_model_available is True
    assert ready_snap.local_available is True
    assert ready_snap.active_default_model == "qwen3.5:9b"
    assert ready_snap.fallback_active is True

    # 5. Cloud configured + private override flag reported without exposing secrets.
    cloud_snap = await make_tags_router(
        [],
        with_cloud=True,
        allow_cloud_private=True,
    ).get_status()
    assert cloud_snap.free_cloud_providers == ("openrouter", "groq")
    assert cloud_snap.cloud_private_allowed is True
    assert cloud_snap.configured_local_model_available is False
    assert "do-not-leak" not in repr(cloud_snap)
