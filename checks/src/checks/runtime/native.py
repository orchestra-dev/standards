from itertools import starmap
from pathlib import Path, PurePosixPath
from typing import Final, Never

import std.files
from librarian.shell.isolation import LAUNCHER, Namespace
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Steps, collected, do
lazy from std.collections import OrderedMapping

from checks.base.native import LIB, LOADER, shared_objects
from checks.plan.declaration import Invocation, ProgramLookup
lazy from checks.plan.declaration import Tools

PROGRAM: Final = PurePosixPath("/tools/program")


def available(
    tools: Tools,
    *,
    environment: OrderedMapping[str, str],
) -> bool:
    settings = FrozenOrderedDict.of(environment)
    return all(
        tools.locate(ProgramLookup(program=str(path), environment=settings))
        is not None
        for path in (LAUNCHER, LOADER)
    )


def native_path(path: PurePosixPath, *, root: PurePosixPath) -> PurePosixPath:
    return root / path.relative_to("/")


@do
def resolved_objects(
    libraries: OrderedMapping[PurePosixPath, PurePosixPath],
    *,
    root: PurePosixPath,
) -> Steps[FrozenOrderedDict[PurePosixPath, Path], OSError]:
    @do
    def located(
        guest: PurePosixPath,
        host: PurePosixPath,
    ) -> Steps[tuple[PurePosixPath, Path], OSError]:
        path = Path(root) / host.relative_to("/")
        source = yield from (path >> std.files.resolved_path)
        return guest, source

    lookups = starmap(located, libraries.items())
    resolved = yield from collected(lookups, at_once=1)
    return FrozenOrderedDict(resolved)


@do
def linked(
    binary: Path,
    *,
    tools: Tools,
    environment: OrderedMapping[str, str],
) -> Steps[FrozenOrderedDict[PurePosixPath, Path] | None, Never]:
    root = tools.system_root
    discovery = Namespace(
        directory=PROGRAM.parent,
        readonly=FrozenOrderedDict((
            (LOADER, native_path(LOADER, root=root)),
            (LIB, native_path(LIB, root=root)),
            (PROGRAM, PurePosixPath(binary)),
        )),
    )
    prefix = discovery.prefix()
    if prefix is None:
        return None
    request = Invocation(
        argv=FrozenList((
            *prefix,
            str(LOADER),
            "--inhibit-cache",
            "--list",
            str(PROGRAM),
        )),
        cwd="/",
        env=FrozenOrderedDict.of(environment),
    )
    found = yield from tools.run(request)
    if found.status != 0 or found.stderr:
        return None
    libraries = shared_objects(found.stdout)
    if libraries is None:
        return None
    match (yield from resolved_objects(libraries, root=root).merged()):
        case FrozenOrderedDict() as resolved:
            return resolved
        case _:
            return None
