from typing import Final
lazy from pathlib import Path

from std.codec import decode_text
from std.collections import FrozenOrderedDict
from std.files import read_bytes
from std.result import Ok
from std.runtime import run
lazy from std.collections import OrderedMapping
lazy from std.result import Result

from checks.plan.budget import durations_of, durations_text, place_of
from checks.runtime.cache import cache_root
from checks.runtime.git import origin_of, prefix_of, top
from checks.runtime.publication import published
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


def remembered(path: Path) -> FrozenOrderedDict[str, int]:
    match run(read_bytes(path) >> decode_text, core_limit=1):
        case Ok(text):
            return FrozenOrderedDict.of(durations_of(text))
        case _:
            return FrozenOrderedDict()


def remember(path: Path, *, lasted: OrderedMapping[str, int]) -> None:
    data = durations_text(lasted).encode()
    _ = run(published(path, data=data, mode="replace"), core_limit=1)
