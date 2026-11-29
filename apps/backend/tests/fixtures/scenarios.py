"""Reusable deterministic scenarios for future in-memory simulation tests.

The fixture describes input data only.  Importing it does not execute a simulation, call a
provider, or write any state.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from tests.fixtures.agents import AGENT_FIXTURES, TEST_QUESTION, TEST_TOPIC_KEY, TEST_WORLD_ID
from virtual_society.simulation.schemas import Simulation, SimulationConfig

_SCENARIO_NAMESPACE = UUID("f5cf10d8-98c2-462c-907c-b5b4e102793f")

TEST_SCENARIO_ID = uuid5(_SCENARIO_NAMESPACE, "scenario:ai-intro-programming-v1")
TEST_SIMULATION_ID = uuid5(_SCENARIO_NAMESPACE, "simulation:ai-intro-programming-v1")
TEST_SCENARIO_SEED = 20261127
TEST_SCENARIO_TIMESTAMP = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SimulationScenario:
    """A named, deterministic pairing of one simulation request and its selected agents."""

    scenario_id: UUID
    simulation: Simulation
    participant_agent_ids: tuple[UUID, ...]


TEST_SIMULATION_SCENARIO = SimulationScenario(
    scenario_id=TEST_SCENARIO_ID,
    simulation=Simulation(
        simulation_id=TEST_SIMULATION_ID,
        world_id=TEST_WORLD_ID,
        topic_key=TEST_TOPIC_KEY,
        question=TEST_QUESTION,
        config=SimulationConfig(
            participant_count=10,
            debate_rounds=1,
            max_budget_usd=0.10,
            rng_seed=TEST_SCENARIO_SEED,
            preserve_minority_views=True,
            environment_mode="private_lab_snapshot",
        ),
        rng_seed=TEST_SCENARIO_SEED,
        created_at=TEST_SCENARIO_TIMESTAMP,
        updated_at=TEST_SCENARIO_TIMESTAMP,
    ),
    participant_agent_ids=tuple(fixture.profile.agent_id for fixture in AGENT_FIXTURES),
)

__all__ = [
    "SimulationScenario",
    "TEST_SCENARIO_ID",
    "TEST_SCENARIO_SEED",
    "TEST_SIMULATION_ID",
    "TEST_SIMULATION_SCENARIO",
]
