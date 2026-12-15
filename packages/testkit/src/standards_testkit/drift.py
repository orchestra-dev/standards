from pathlib import PurePosixPath
from typing import NamedTuple

from checks.base.exceptions import Issue
from checks.base.schema import EMPTY_MAPPING
from checks.rules.repository.drift import Snapshot
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.collections import ReadableCollection, ReadableMapping

from standards_testkit.fixes import assert_each_names_the_fix


class Drift(NamedTuple):
    path: PurePosixPath
    key: str
    problem: str


def issues(*entries: Drift) -> FrozenList[Issue]:
    found = FrozenList(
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
    found = FrozenList(
        Issue(location=path, message=message) for path, message in entries
    )
    assert_each_names_the_fix(found)
    return found


def bare(
    project: ReadableMapping[str, str],
    *,
    standards: ReadableMapping[str, str],
    files: ReadableCollection[str] = (),
    resolved: ReadableMapping[str, str] | None = None,
) -> Snapshot:
    return Snapshot(
        files=FrozenList(map(PurePosixPath, files or FrozenList(project))),
        project=FrozenOrderedDict(project.items()),
        standards=FrozenOrderedDict(standards.items()),
        resolved=FrozenOrderedDict((resolved or EMPTY_MAPPING).items()),
    )
