"""Small execution contract for advancing a world and exposing its progress stream."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias

if TYPE_CHECKING:
    from .world import World


StepProgress: TypeAlias = (
    tuple[Literal["progress"], float, str]
    | tuple[Literal["heartbeat"], float]
)


class WorldStepper(Protocol):
    """A source of progress messages for one simulation step (#1371)."""

    def progress(self, world: World, years: float) -> Iterator[StepProgress]: ...


class FunctionWorldStepper:
    """Adapt a live or replay progress generator to the WorldStepper interface."""

    def __init__(self, progress: Callable[[World, float], Iterator[StepProgress]]) -> None:
        self._progress = progress

    def progress(self, world: World, years: float) -> Iterator[StepProgress]:
        return self._progress(world, years)
