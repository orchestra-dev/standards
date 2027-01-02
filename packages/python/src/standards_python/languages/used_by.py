from pathlib import Path
from typing import Final
lazy from pathlib import PurePosixPath

from checks.base.git_index import project, tracked
from checks.base.modules import module_name
from checks.languages.judging import texts_read
from checks.runtime.git import commit_of, origin_of, repository, worktree
from std.codec import Toml, encode
from std.collections import FrozenList, FrozenOrderedSet
from std.command import Argv
from std.effect import Steps, do
from std.files import STDOUT, File
from std.program import Positional, about, parsed, program
from std.record import record
from std.result import Ok
from std.schema import Malformed
from std.stream import each, step
lazy from checks.base.git_index import GitFailure
lazy from checks.base.modules import ModuleName
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from standards_python.languages.sourced import pyproject_read
from standards_python.languages.unused import offered_names
from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.outside_users import (
    USED_BY,
    OutsideUser,
    UsedBy,
    outside_names,
    repository_name,
)

USAGE: Final = "usage: python -m standards_python used-by CHECKOUT...\n"


@about("record in used-by.toml which public names other repositories use")
@record
class Readers:
    checkouts: Positional[FrozenList[Path]] = Positional(
        metavar="CHECKOUT",
        text="a clean checkout of each repository that uses the project",
    )


def unreadable(failure: GitFailure) -> Malformed:
    return Malformed(message=failure.message)


@step
@do
def python_sources(
    checkout: Path,
) -> Steps[OrderedMapping[PurePosixPath, str], Malformed]:
    snapshot = yield from worktree(checkout).failing_as(unreadable)
    paths = FrozenList.of(
        entry.path
        for entry in project(tracked(snapshot))
        if PYTHON_CODE.side(entry.path) == "sources"
    )
    texts = yield from (checkout >> texts_read(paths=paths))
    return texts


@step
@do
def outside_user(
    checkout: Path,
    *,
    offered: OrderedSet[str],
    packages: OrderedSet[ModuleName],
) -> Steps[OutsideUser, Malformed]:
    opened = yield from repository(checkout).failing_as(unreadable)
    commit = yield from commit_of(checkout).failing_as(unreadable)
    sources = yield from (checkout >> python_sources)
    return OutsideUser(
        repository=repository_name(origin_of(opened)),
        commit=str(commit),
        names=outside_names(sources, offered=offered, packages=packages),
    )


@step
@do
def recorded(
    readers: Readers,
    *,
    root: Path,
) -> Steps[None, Malformed | OSError]:
    manifest = yield from (root >> pyproject_read)
    sources = yield from (root >> python_sources)
    offered = FrozenOrderedSet.of(
        name
        for _, name in offered_names(manifest, paths=sources, sources=sources)
    )
    packages = FrozenOrderedSet.of(
        module_name(module.top()) for module in manifest.tools.interfaces
    )
    users = yield from (
        Ok(readers.checkouts)
        >> each(outside_user(offered=offered, packages=packages))
    )
    used = UsedBy(user=users)
    yield from (used >> encode(Toml(UsedBy)) >> File(root / USED_BY))
    told = f"{USED_BY}: {len(used.names())} of {len(offered)} public names are used outside\n"
    _ = yield from (told >> STDOUT)


def launched(given: OrderedSequence[str]) -> int:
    return Argv(*given) >> parsed(Readers) >> recorded(
        root=Path.cwd()
    ) > program(core_limit=1)
