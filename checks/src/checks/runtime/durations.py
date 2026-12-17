from typing import Final
lazy from pathlib import Path

from std.collections import FrozenOrderedDict
from std.result import Ok, Result, catching, value
lazy from std.collections import OrderedMapping

from checks.plan.budget import durations_of, durations_text, place_of
from checks.runtime.cache import cache_root
from checks.runtime.git import origin_of, prefix_of, top
lazy from checks.base.git_index import GitFailure
lazy from checks.runtime.git import Repository
lazy from checks.runtime.package import Run

FOLDER: Final = "durations"


def location(repo: Result[Repository, GitFailure], *, run: Run) -> Path:
    project, language = run.project, run.package.language
    folder = cache_root(run.environment) / FOLDER
    match repo:
        case Ok(found):
            return folder / place_of(
                origin_of(found),
                prefix=prefix_of(top(found), directory=project),
                language=language,
            )
        case _:
            return folder / place_of(
                project.as_posix(), prefix="", language=language
            )


@catching(OSError)
def read_durations(path: Path) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict.of(durations_of(path.read_text(encoding="utf-8")))


def remembered(path: Path) -> FrozenOrderedDict[str, int]:
    return value(read_durations(path) | Ok(FrozenOrderedDict[str, int]()))


@catching(OSError)
def write_durations(
    path: Path, *, written: Path, lasted: OrderedMapping[str, int]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = written.write_text(durations_text(lasted), encoding="utf-8")
    _ = written.replace(path)


def remember(path: Path, *, lasted: OrderedMapping[str, int]) -> None:
    written = path.with_name(f"{path.name}.{id(lasted)}")
    _ = write_durations(path, written=written, lasted=lasted)
