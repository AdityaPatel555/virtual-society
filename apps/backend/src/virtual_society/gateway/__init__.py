"""Bounded interfaces to model-backed capabilities.

Only initial-opinion generation is represented here today. Provider implementations do
not receive simulation-wide state or authority to change any domain data.
"""

from virtual_society.gateway.initial_opinions import (
    FakeInitialOpinionProvider,
    InitialOpinionProvider,
    InitialOpinionRequest,
    ScriptedOpinionTopicMismatchError,
    UnknownScriptedOpinionError,
)

__all__ = [
    "FakeInitialOpinionProvider",
    "InitialOpinionProvider",
    "InitialOpinionRequest",
    "ScriptedOpinionTopicMismatchError",
    "UnknownScriptedOpinionError",
]
