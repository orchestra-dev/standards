from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, Never

from librarian.shell.isolation import Namespace
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import Steps, do
lazy from std.collections import OrderedMapping

from checks.base.native import LIB, LOADER, shared_objects
from checks.plan.declaration import Invocation
lazy from checks.plan.declaration import Tools

PROGRAM: Final = PurePosixPath("/tools/program")


@do
def linked(
    namespace: Namespace,
    *,
    binary: PurePosixPath,
    tools: Tools,
    environment: OrderedMapping[str, str],
) -> Steps[Namespace | None, Never]:
    discovery = Namespace(
        directory=PROGRAM.parent,
        readonly=FrozenOrderedDict((
            (LOADER, LOADER),
            (LIB, LIB),
            (PROGRAM, binary),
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
        env=FrozenOrderedDict(environment.items()),
    )
    found = yield from tools.run(request)
    if found.status != 0 or found.stderr:
        return None
    libraries = shared_objects(found.stdout)
    if libraries is None or any(
        path.is_relative_to(mount) or mount.is_relative_to(path)
        for path in libraries
        for mount in namespace.readonly
    ):
        return None
    return replace(namespace, readonly=namespace.readonly | libraries)
