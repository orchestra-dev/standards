import sys
from pathlib import Path
from typing import Final, assert_never

from checks.base.git_index import project, tracked
from checks.languages.judging import readable_texts
from checks.runtime.git import worktree
from std.collections import FrozenList
from std.result import Err, Ok, Steps, do
from std.schema import Malformed
lazy from checks.base.git_index import GitFailure

from standards_python.languages import boundaries, used_by
from standards_python.rules import callbacks
from standards_python.rules.catalog import PYTHON_CODE

USAGE: Final = "usage: python -m standards_python callbacks PART\n"


def unreadable(failure: GitFailure) -> Malformed:
    return Malformed(message=failure.message)


@do
def evaluated(part: Path) -> Steps[FrozenList[str], Malformed]:
    snapshot = yield from worktree(part).failing_as(unreadable)
    sources = yield from readable_texts(
        part,
        paths=(
            entry.path
            for entry in project(tracked(snapshot))
            if PYTHON_CODE.holds(entry.path)
        ),
    )
    return callbacks.evaluate(sources)


def report(part: Path) -> int:
    match result := evaluated(part.absolute()):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case Ok(lines):
            _ = sys.stdout.write("".join(f"{line}\n" for line in lines))
            return 0
        case _:
            assert_never(result)


def main() -> int:
    match sys.argv[1:]:
        case ["callbacks", "--help"]:
            _ = sys.stdout.write(USAGE)
            return 0
        case ["callbacks", part]:
            return report(Path(part))
        case ["callbacks", *_]:
            _ = sys.stderr.write(USAGE)
            return 2
        case ["used-by", *_] as given:
            return used_by.launched(FrozenList.of(given))
        case ["--help"]:
            _ = sys.stdout.write(boundaries.USAGE + USAGE + used_by.USAGE)
            return 0
        case _:
            return boundaries.main()
