from pathlib import Path, PurePosixPath
lazy from collections.abc import Callable

from checks.runtime.git import listed, repository
from std.collections import FrozenOrderedDict, OrderedMapping
from std.result import Err, Ok
lazy from checks.base.values import Outcome

from standards_testkit.catalogued import reported, within
lazy from standards_testkit.catalogued import Case, Ran


def example_files(example: Path) -> OrderedMapping[str, str]:
    match repository(example):
        case Err():
            return FrozenOrderedDict()
        case Ok(repo) if not example.resolve().is_relative_to(
            Path(repo.path).resolve()
        ):
            folder = example.resolve().relative_to(Path(repo.workdir).resolve())
            paths = within(PurePosixPath(folder), paths=listed(repo))
        case _:
            paths = (
                PurePosixPath(file.relative_to(example))
                for file in sorted(example.rglob("*"))
                if "node_modules" not in file.relative_to(example).parts
                and file.is_file(follow_symlinks=False)
            )
    return FrozenOrderedDict.of_pairs(
        (path.as_posix(), (example / path).read_bytes().decode())
        for path in paths
    )


def ran[Project: OrderedMapping[str, str]](
    case: Case,
    *,
    project: Project,
    judge: Callable[[Case, Project], Outcome],
) -> Ran:
    return reported(judge(case, project))
