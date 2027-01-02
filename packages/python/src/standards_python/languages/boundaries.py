import sys
from pathlib import Path
from typing import Final

from checks.base.git_index import tracked
from checks.base.values import Outcome, summarized
from checks.languages.judging import end_to_end_at, readable_texts
from checks.plan.declaration import Context
from checks.runtime.git import worktree
from checks.runtime.installed_tools import read_pins, standards
from std.collections import FrozenList, FrozenOrderedSet
from std.result import Err, Ok, Steps, do
from std.schema import Malformed
lazy from checks.base.git_index import GitFailure

from standards_python.languages.python import sides_of
from standards_python.languages.sourced import pyproject_loaded
from standards_python.rules import purity, suite_boundaries
from standards_python.rules.source import concluded

USAGE: Final = "usage: python -m standards_python boundaries PART\n"


def unreadable(failure: GitFailure) -> Malformed:
    return Malformed(message=failure.message)


@do
def evaluated(project: Path) -> Steps[Outcome, Malformed]:
    home = standards()
    pins = yield from read_pins(home)
    snapshot = yield from worktree(project).failing_as(unreadable)
    context = Context(
        project=project,
        standards=home,
        logs=project,
        snapshot=Ok(tracked(snapshot)),
        pins=pins,
    )
    suites = yield from end_to_end_at(context)
    if suites.problems:
        return summarized(suites.problems)
    manifest = yield from pyproject_loaded(project)
    sources = yield from readable_texts(
        project, paths=sides_of(context).files()
    )
    shell = FrozenOrderedSet.of(purity.shell_paths(manifest, paths=sources))
    found = suite_boundaries.evaluate(
        sources,
        shell=shell,
        suites=FrozenOrderedSet.of(item.path for item in suites.suites),
    )
    return concluded("test boundaries", found=found, stale=FrozenList())


def main() -> int:
    match sys.argv:
        case [_, "boundaries", part]:
            match evaluated(Path(part).absolute()):
                case Err(error):
                    _ = sys.stderr.write(f"{error.message}\n")
                    return 2
                case success:
                    outcome = success.value
                    _ = sys.stdout.write(
                        "".join(f"{line}\n" for line in outcome.lines)
                    )
                    return outcome.status
        case [_, "--help"]:
            _ = sys.stdout.write(USAGE)
            return 0
        case _:
            _ = sys.stderr.write(USAGE)
            return 2
