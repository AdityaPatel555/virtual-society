"""Tests for deterministic, independently scoped initial-opinion generation."""

import asyncio
import socket
from collections.abc import Mapping
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from tests.fixtures.agents import AGENT_FIXTURES, TEST_QUESTION, TEST_TOPIC_KEY
from virtual_society.gateway.initial_opinions import (
    FakeInitialOpinionProvider,
    InitialOpinionProvider,
    InitialOpinionRequest,
    ScriptedOpinionTopicMismatchError,
    UnknownScriptedOpinionError,
)
from virtual_society.simulation.initial_opinions import (
    DuplicateParticipantError,
    EmptyPopulationError,
    InitialOpinionCoordinator,
    InitialOpinionParticipant,
    InvalidInitialOpinionResponseError,
    ReturnedOpinionTopicMismatchError,
)
from virtual_society.simulation.schemas import InitialOpinion


def fixture_opinions() -> Mapping[UUID, InitialOpinion]:
    """Map each stable fixture identity to its pre-authored response."""
    return {fixture.profile.agent_id: fixture.initial_opinion for fixture in AGENT_FIXTURES}


def fixture_participants() -> tuple[InitialOpinionParticipant, ...]:
    """Expose the fixture population as production-domain coordinator input."""
    return tuple(
        InitialOpinionParticipant(profile=fixture.profile, personality=fixture.personality)
        for fixture in AGENT_FIXTURES
    )


def fixture_provider() -> FakeInitialOpinionProvider:
    """Build a fake provider without making production code depend on test fixtures."""
    return FakeInitialOpinionProvider(fixture_opinions())


def request_for_fixture(
    index: int = 0, *, topic_key: str = TEST_TOPIC_KEY
) -> InitialOpinionRequest:
    """Build a permitted one-agent request for a fixture participant."""
    fixture = AGENT_FIXTURES[index]
    return InitialOpinionRequest(
        profile=fixture.profile,
        personality=fixture.personality,
        topic_key=topic_key,
        question=TEST_QUESTION,
    )


class RecordingProvider:
    """Record exactly what the coordinator supplied to the provider boundary."""

    def __init__(self, provider: FakeInitialOpinionProvider) -> None:
        self._provider = provider
        self.requests: list[InitialOpinionRequest] = []

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Record and delegate one isolated request."""
        self.requests.append(request)
        return await self._provider.generate_initial_opinion(request)


class MalformedProvider:
    """Model a provider that violates its return contract at runtime."""

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Return a deliberately malformed runtime value for coordinator validation."""
        del request
        return cast(InitialOpinion, {"not": "an opinion"})


class MissingResponseProvider:
    """Model a provider that fails to produce a response."""

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Return an absent response through an intentionally dishonest runtime type."""
        del request
        return cast(InitialOpinion, None)


class WrongTopicProvider:
    """Model a provider that produces a valid response for the wrong topic."""

    async def generate_initial_opinion(self, request: InitialOpinionRequest) -> InitialOpinion:
        """Return a structurally valid opinion whose topic violates the requested scope."""
        del request
        return AGENT_FIXTURES[0].initial_opinion.model_copy(update={"topic_key": "other-topic"})


def test_fake_provider_returns_each_scripted_fixture_opinion_deterministically() -> None:
    """All ten injected, pre-authored synthetic responses are returned unchanged in value."""
    provider = fixture_provider()

    for fixture in AGENT_FIXTURES:
        request = InitialOpinionRequest(
            profile=fixture.profile,
            personality=fixture.personality,
            topic_key=TEST_TOPIC_KEY,
            question=TEST_QUESTION,
        )
        first = asyncio.run(provider.generate_initial_opinion(request))
        second = asyncio.run(provider.generate_initial_opinion(request))

        assert first == fixture.initial_opinion
        assert second == fixture.initial_opinion
        assert first is not fixture.initial_opinion
        assert second is not first
        assert InitialOpinion.model_validate(first.model_dump()) == first

        first.arguments.append("This caller-local mutation must not alter the scripted response.")
        third = asyncio.run(provider.generate_initial_opinion(request))
        assert third == fixture.initial_opinion


def test_fake_provider_rejects_unknown_agents_and_wrong_topics() -> None:
    """Script lookup cannot silently reuse another agent or another topic's response."""
    fixture = AGENT_FIXTURES[0]
    unknown_agent_id = uuid4()
    unknown_request = InitialOpinionRequest(
        profile=fixture.profile.model_copy(update={"agent_id": unknown_agent_id}),
        personality=fixture.personality.model_copy(update={"agent_id": unknown_agent_id}),
        topic_key=TEST_TOPIC_KEY,
        question=TEST_QUESTION,
    )

    with pytest.raises(UnknownScriptedOpinionError):
        asyncio.run(fixture_provider().generate_initial_opinion(unknown_request))
    with pytest.raises(ScriptedOpinionTopicMismatchError):
        asyncio.run(
            fixture_provider().generate_initial_opinion(
                request_for_fixture(topic_key="different-topic")
            )
        )


def test_fake_provider_makes_no_network_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deterministic fake resolves an injected value without using network APIs."""

    def fail_network(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("the fake provider must not make network calls")

    monkeypatch.setattr(socket, "create_connection", fail_network)

    opinion = asyncio.run(fixture_provider().generate_initial_opinion(request_for_fixture()))

    assert opinion == AGENT_FIXTURES[0].initial_opinion


def test_request_is_closed_to_one_matching_agent_context() -> None:
    """The provider request rejects mismatched identities and has no peer-data fields."""
    request = request_for_fixture()
    mismatched = {
        **request.model_dump(),
        "personality": AGENT_FIXTURES[1].personality.model_dump(),
    }
    with_extra_field = {**request.model_dump(), "prior_opinions": []}

    assert set(InitialOpinionRequest.model_fields) == {
        "profile",
        "personality",
        "topic_key",
        "question",
    }
    with pytest.raises(ValidationError):
        InitialOpinionRequest.model_validate(mismatched)
    with pytest.raises(ValidationError):
        InitialOpinionRequest.model_validate(with_extra_field)


def test_coordinator_generates_ten_paired_results_in_selected_order() -> None:
    """One provider call per selected agent yields one validated, correctly paired result."""
    participants = fixture_participants()
    recorder = RecordingProvider(fixture_provider())
    results = asyncio.run(
        InitialOpinionCoordinator(recorder).generate_initial_opinions(
            participants,
            topic_key=TEST_TOPIC_KEY,
            question=TEST_QUESTION,
        )
    )

    assert len(results) == 10
    assert [result.agent_id for result in results] == [
        participant.profile.agent_id for participant in participants
    ]
    assert [result.opinion for result in results] == [
        fixture.initial_opinion for fixture in AGENT_FIXTURES
    ]
    assert len({result.agent_id for result in results}) == 10
    assert len(recorder.requests) == 10


def test_coordinator_requests_expose_no_peer_profiles_personalities_or_opinions() -> None:
    """The actual provider calls carry only one agent's permitted context at a time."""
    participants = fixture_participants()
    recorder = RecordingProvider(fixture_provider())

    asyncio.run(
        InitialOpinionCoordinator(recorder).generate_initial_opinions(
            participants,
            topic_key=TEST_TOPIC_KEY,
            question=TEST_QUESTION,
        )
    )

    for index, request in enumerate(recorder.requests):
        fixture = AGENT_FIXTURES[index]
        assert set(type(request).model_fields) == {
            "profile",
            "personality",
            "topic_key",
            "question",
        }
        assert request.profile == fixture.profile
        assert request.profile is not fixture.profile
        assert request.personality == fixture.personality
        assert request.topic_key == TEST_TOPIC_KEY
        assert request.question == TEST_QUESTION
        assert not hasattr(request, "peer_profiles")
        assert not hasattr(request, "peer_personalities")
        assert not hasattr(request, "peer_opinions")


@pytest.mark.parametrize("provider", [MalformedProvider(), MissingResponseProvider()])
def test_coordinator_rejects_malformed_or_missing_provider_responses(provider: object) -> None:
    """A provider cannot silently omit a response or bypass InitialOpinion validation."""
    coordinator = InitialOpinionCoordinator(cast(InitialOpinionProvider, provider))

    with pytest.raises(InvalidInitialOpinionResponseError):
        asyncio.run(
            coordinator.generate_initial_opinions(
                fixture_participants(),
                topic_key=TEST_TOPIC_KEY,
                question=TEST_QUESTION,
            )
        )


def test_coordinator_rejects_valid_response_for_the_wrong_topic() -> None:
    """Topic ownership is checked again after provider output is structurally validated."""
    coordinator = InitialOpinionCoordinator(WrongTopicProvider())

    with pytest.raises(ReturnedOpinionTopicMismatchError):
        asyncio.run(
            coordinator.generate_initial_opinions(
                fixture_participants(),
                topic_key=TEST_TOPIC_KEY,
                question=TEST_QUESTION,
            )
        )


def test_coordinator_fails_explicitly_for_empty_or_duplicate_populations() -> None:
    """Selection failures are not confused with a successful empty result set."""
    coordinator = InitialOpinionCoordinator(fixture_provider())
    duplicate_participants = (fixture_participants()[0], fixture_participants()[0])

    with pytest.raises(EmptyPopulationError):
        asyncio.run(
            coordinator.generate_initial_opinions(
                (), topic_key=TEST_TOPIC_KEY, question=TEST_QUESTION
            )
        )
    with pytest.raises(DuplicateParticipantError):
        asyncio.run(
            coordinator.generate_initial_opinions(
                duplicate_participants,
                topic_key=TEST_TOPIC_KEY,
                question=TEST_QUESTION,
            )
        )


def test_coordinator_does_not_mutate_existing_fixture_population() -> None:
    """Generation uses copied requests and copied responses, preserving source fixtures."""
    before = tuple(
        (
            fixture.profile.model_dump(),
            fixture.personality.model_dump(),
            fixture.initial_opinion.model_dump(),
        )
        for fixture in AGENT_FIXTURES
    )

    asyncio.run(
        InitialOpinionCoordinator(fixture_provider()).generate_initial_opinions(
            fixture_participants(),
            topic_key=TEST_TOPIC_KEY,
            question=TEST_QUESTION,
        )
    )

    after = tuple(
        (
            fixture.profile.model_dump(),
            fixture.personality.model_dump(),
            fixture.initial_opinion.model_dump(),
        )
        for fixture in AGENT_FIXTURES
    )
    assert after == before
