from pathlib import Path, PurePosixPath
lazy from collections.abc import Callable

from checks.runtime.git import listed, repository
from std.collections import FrozenOrderedDict, OrderedMapping
from std.result import Err
lazy from checks.base.values import Outcome

from standards_testkit.catalogued import reported, within
lazy from standards_testkit.catalogued import Case, Ran


def example_files(example: Path) -> OrderedMapping[str, str]:
    match repository(example):
        case Err():
            return FrozenOrderedDict()
        case returned:
            repo = returned.value
    folder = example.resolve().relative_to(Path(repo.workdir).resolve())
    return FrozenOrderedDict(
        (path.as_posix(), (example / path).read_bytes().decode())
        for path in within(PurePosixPath(folder), paths=listed(repo))
    )


def ran[Project: OrderedMapping[str, str]](
    case: Case,
    *,
    project: Project,
    judge: Callable[[Case, Project], Outcome],
) -> Ran:
    return reported(judge(case, project))
