from typing import final
lazy from collections.abc import Callable
lazy from pathlib import Path

from std.collections import FrozenOrderedSet
from std.record import stateful
lazy from librarian.core.hermetic import RunnerProfile
lazy from std.collections import FrozenOrderedDict

lazy from checks.plan.declaration import Tools
lazy from checks.plan.selection import RunScope
lazy from checks.runtime.notes import Failure
lazy from checks.runtime.package import Loader
lazy from checks.runtime.temp import RunRoot


@final
@stateful
class Shell:
    folder: Path
    environment: FrozenOrderedDict[str, str]
    tools: Tools
    home: Path
    languages: FrozenOrderedDict[str, Loader]
    clock: Callable[[], float]
    write: Callable[[str], object]
    tell: Callable[[str], object]
    unfetched: Failure | None = None
    root: RunRoot | None = None
    run_scope: RunScope = "full"
    profile: RunnerProfile | None = None
    accepted: FrozenOrderedSet[str] = FrozenOrderedSet()
