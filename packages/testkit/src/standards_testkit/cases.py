from pathlib import Path
lazy from collections.abc import Callable

from checks.runtime.git import listed, repository
from std.collections import FrozenOrderedDict, OrderedMapping
from std.result import Err
lazy from checks.base.collections import ReadableMapping
lazy from checks.base.values import Outcome

from standards_testkit.catalogued import reported, within
lazy from standards_testkit.catalogued import Case, Ran


def example_files(example: Path) -> OrderedMapping[str, str]:
    found = repository(str(example))
    if isinstance(found, Err):
        return FrozenOrderedDict()
    repo = found.value
    folder = example.resolve().relative_to(Path(repo.workdir).resolve())
    return FrozenOrderedDict(
        (path, (example / path).read_bytes().decode())
        for path in within(folder.as_posix(), paths=listed(repo))
    )


def ran[Project: ReadableMapping[str, str]](
    case: Case,
    *,
    project: Project,
    judge: Callable[[Case, Project], Outcome],
) -> Ran:
    return reported(judge(case, project))
