from pathlib import PurePosixPath
from typing import NamedTuple
lazy from collections.abc import Iterable

from checks.base.exceptions import Issue
from checks.base.schema import EMPTY_MAPPING
from checks.rules.repository.drift import Snapshot
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

from standards_testkit.fixes import assert_each_names_the_fix


class Drift(NamedTuple):
    path: PurePosixPath
    key: str
    problem: str


def issues(*entries: Drift) -> FrozenList[Issue]:
    found = FrozenList.of(
        Issue(
            location=path.as_posix(),
            message=(
                f"{problem}, or, if it can't apply, a `drift:{key}` exception"
                " with its reason"
            ),
            rule=f"drift:{key}",
        )
        for path, key, problem in entries
    )
    assert_each_names_the_fix(found)
    return found


def refused(*entries: tuple[str, str]) -> FrozenList[Issue]:
    found = FrozenList.of(
        Issue(location=path, message=message) for path, message in entries
    )
    assert_each_names_the_fix(found)
    return found


def bare(
    project: OrderedMapping[str, str],
    *,
    standards: OrderedMapping[str, str],
    files: Iterable[str] = (),
    resolved: OrderedMapping[str, str] | None = None,
) -> Snapshot:
    return Snapshot(
        files=FrozenList.of(
            map(PurePosixPath, files or FrozenList.of(project))
        ),
        project=FrozenOrderedDict.of_pairs(project.items()),
        standards=FrozenOrderedDict.of_pairs(standards.items()),
        resolved=FrozenOrderedDict.of_pairs(
            (resolved or EMPTY_MAPPING).items()
        ),
    )
