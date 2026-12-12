from typing import final
lazy from collections.abc import Callable

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from librarian.core.holds import CheckRun, Read
lazy from librarian.core.keys import Tool, Version
lazy from librarian.core.tree import RepoPath

type Touched = Callable[[Read], FrozenOrderedSet[RepoPath]]


@final
@record
class Parent:
    paths: FrozenOrderedSet[RepoPath]
    pins: FrozenOrderedDict[Tool, Version]


@final
@record
class Own:
    reads: FrozenOrderedSet[Read]
    tools: FrozenOrderedSet[Tool]


@final
@record
class Gated:
    unit: str
    run: CheckRun
    reads: FrozenList[Read]
    own: Own


def moved_pins(gated: Gated, *, parent: Parent, own: bool) -> FrozenList[str]:
    return FrozenList(
        f"pin {tool}"
        for tool, version in gated.run.pins.items()
        if (tool in gated.own.tools) == own and parent.pins.get(tool) != version
    )


def moved_reads(
    gated: Gated, *, parent: Parent, touched: Touched, own: bool
) -> FrozenList[str]:
    return FrozenList(
        f"a read of {', '.join(sorted(map(str, moved)))}"
        for read in gated.reads
        if (read in gated.own.reads) == own
        and (moved := parent.paths & touched(read))
    )


def moved(
    gated: Gated, *, parent: Parent, touched: Touched, own: bool
) -> FrozenList[str]:
    return FrozenList((
        *moved_pins(gated, parent=parent, own=own),
        *moved_reads(gated, parent=parent, touched=touched, own=own),
    ))


def overreached(
    gated: Gated, *, parent: Parent, touched: Touched
) -> str | None:
    stamps = moved(gated, parent=parent, touched=touched, own=False)
    if not stamps or moved(gated, parent=parent, touched=touched, own=True):
        return None
    return (
        f"{gated.unit}: its key moved since the first parent with"
        f" {'; '.join(stamps)}, none of them its own readings; fix: key the"
        " unit by what its check declares it reads, not by an input every"
        " unit shares"
    )
