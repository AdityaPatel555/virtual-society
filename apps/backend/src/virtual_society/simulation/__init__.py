"""Simulation-domain contracts and bounded coordination workflows for Virtual Society."""

from virtual_society.simulation.debate import (
    DebateParticipant,
    DebateRoundCoordinator,
    DebateRoundResult,
    RecipientArgumentAssessment,
    SparseArgumentAssignment,
    materialize_opening_arguments,
    select_sparse_arguments,
)
from virtual_society.simulation.schemas import (
    Argument,
    ArgumentAssessment,
    InitialOpinion,
    OpinionHistory,
    Simulation,
    SimulationConfig,
    SimulationEvent,
    SimulationEventType,
    SimulationParticipant,
    SimulationReport,
    SimulationStatus,
)

__all__ = [
    "Argument",
    "ArgumentAssessment",
    "DebateParticipant",
    "DebateRoundCoordinator",
    "DebateRoundResult",
    "InitialOpinion",
    "OpinionHistory",
    "RecipientArgumentAssessment",
    "Simulation",
    "SimulationConfig",
    "SimulationEvent",
    "SimulationEventType",
    "SimulationParticipant",
    "SimulationReport",
    "SimulationStatus",
    "SparseArgumentAssignment",
    "materialize_opening_arguments",
    "select_sparse_arguments",
]
