from typing import final
lazy from collections.abc import Callable
lazy from pathlib import Path

from std.collections import FrozenOrderedSet
from std.record import record, stateful
lazy from librarian.core.hermetic import RunnerProfile
lazy from librarian.shell.interfaces.library import CommandGraph
lazy from std.collections import FrozenOrderedDict

lazy from checks.plan.declaration import Tools
lazy from checks.plan.package import Loader
lazy from checks.plan.selection import RunScope

type Clock = Callable[[], float]
type Write = Callable[[str], object]


@final
@record
class NoteFailure:
    operation: str
    diagnostic: str


@final
@record
class RunRoot:
    run: str
    folder: Path
    temp: Path


@final
@stateful
class Shell:
    folder: Path
    environment: FrozenOrderedDict[str, str]
    tools: Tools
    home: Path
    languages: FrozenOrderedDict[str, Loader]
    clock: Clock
    write: Write
    tell: Write
    unfetched: NoteFailure | None = None
    root: RunRoot | None = None
    graph: CommandGraph | None = None
    run_scope: RunScope = "full"
    profile: RunnerProfile | None = None
    accepted: FrozenOrderedSet[str] = FrozenOrderedSet()
