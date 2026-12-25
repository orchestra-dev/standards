from itertools import starmap
from pathlib import Path, PurePosixPath
from typing import Never

import std.files
from librarian.core.native import LOADER, shared_objects
from librarian.shell.isolation import LAUNCHER, library_probe
from std.collections import FrozenOrderedDict
from std.effect import Steps, collected, do
lazy from std.collections import OrderedMapping

from checks.plan.declaration import Invocation, ProgramLookup
lazy from checks.plan.declaration import Tools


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
    arguments = library_probe(PurePosixPath(binary), root=root)
    if arguments is None:
        return None
    request = Invocation(
        argv=arguments,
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
