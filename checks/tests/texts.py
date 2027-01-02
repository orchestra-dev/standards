from pathlib import PurePosixPath
lazy from collections.abc import Iterable

from standards_testkit.helpers import ok
from std.collections import FrozenOrderedDict
from std.result import Result
lazy from std.collections import OrderedMapping
lazy from std.schema import Malformed

from checks.base.globs import Glob, parse_glob
from checks.rules.repository import workflows
from checks.runtime import schemas
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records, Wanted
lazy from checks.base.values import Outcome


def glob(text: str) -> Glob:
    found = parse_glob(text)
    assert isinstance(found, Glob)
    return found


def known(wanted: Iterable[Wanted]) -> Records:
    return schemas.known(schemas.DECODERS, wanted=wanted)


def staged(want: schemas.Want) -> Records:
    return schemas.staged(schemas.DECODERS, want=want)


def workflows_result(
    errors: str,
    exceptions: Exceptions,
    files: OrderedMapping[str, str] | None = None,
) -> Result[Outcome, Malformed]:
    given = FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), text)
        for path, text in (files.items() if files else ())
    )
    required = workflows.wanted(errors, files=given)
    return workflows.run(
        errors,
        files=given,
        exceptions=exceptions,
        records=known(required),
    )


def workflows_run(
    errors: str,
    exceptions: Exceptions,
    files: OrderedMapping[str, str] | None = None,
) -> Outcome:
    return ok(workflows_result(errors, exceptions, files))
