from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Iterable

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    ReadableMapping,
)
from std.record import record
lazy from std.collections import OrderedMapping

from checks.base.exceptions import PARTS
from checks.base.items import UNNAMED
from checks.base.stale import reported
from checks.base.values import Finding
from checks.rules.repository.script_mode import stale
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome


@final
@record
class Covering:
    language: str
    path: PurePosixPath


def covers(part: Covering, *, path: str, language: str) -> bool:
    return part.language == language and PurePosixPath(path).is_relative_to(
        part.path,
    )


def uncovered(
    paths: ReadableMapping[str, str],
    *,
    parts: Iterable[Covering],
) -> OrderedMapping[str, str]:
    covering = FrozenList(parts)
    return FrozenOrderedDict(
        (path, language)
        for path, language in paths.items()
        if not any(
            covers(part, path=path, language=language) for part in covering
        )
    )


def advice(language: str) -> str:
    return (
        f"is {language} source that no `[[part]]` in"
        " checks.toml covers; fix: declare a part of that language whose"
        " `path` holds it, or move it into one"
    )


def checked(
    paths: ReadableMapping[str, str],
    *,
    parts: Iterable[Covering],
    exceptions: Exceptions,
) -> Outcome:
    found = uncovered(paths, parts=parts)
    return reported(
        FrozenList(
            Finding(
                rule=PARTS,
                message=advice(language),
                path=PurePosixPath(path),
            )
            for path, language in found.items()
            if not exceptions.covers(PARTS, path=path, item=UNNAMED)
        ),
        stale=stale(exceptions, rule=PARTS, paths=FrozenOrderedSet(found)),
    )
