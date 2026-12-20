import os
import sys
from functools import partial
from pathlib import Path
from typing import Annotated, Final, assert_never, final

from checks.base.pins import Pins
from checks.base.values import Failed, Reason, Verdict
from checks.plan.declaration import Context
from checks.runtime.adapters import offload
from checks.runtime.git import worktree
from checks.runtime.installed_tools import read_pins, standards
from checks.runtime.process import SUBPROCESSES
from standards_cli.arguments import build
from standards_cli.schema import Positional
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.effect import Scope, Steps, do
from std.record import record
from std.result import Err, Ok
from std.runtime import run
from std.schema import Malformed

from standards_rust.languages import modules
from standards_rust.languages.resolved import (
    AnalysisMode,
    analysed,
    canonical,
    create_directory,
    filesystem_error,
)
from standards_rust.rules.resolved import Report

MIN_CHILDREN: Final = 2
USAGE: Final = (
    "python -m standards_rust inventory PROJECT OUTPUT\n"
    "python -m standards_rust modules PROJECT [--min-children N]\n"
)


@final
@record
class Options:
    project: Annotated[Path, Positional()]
    min_children: int = MIN_CHILDREN


def module_report(arguments: OrderedSequence[str]) -> int:
    parser = build(Options, program="python -m standards_rust modules")
    options = parser.parse(arguments)
    if options.min_children < MIN_CHILDREN:
        parser.program.error("--min-children must be at least 2")
    match outcome := run(modules.project_report(options.project), core_limit=1):
        case Err(error):
            _ = sys.stderr.write(f"{error}\n")
            return 2
        case Ok(report):
            _ = sys.stdout.write(
                f"{modules.report_text(report, min_children=options.min_children)}\n"
            )
            return 0
        case _:
            assert_never(outcome)


def configured_inventory(*, project: Path, output: Path) -> int:
    home = standards()
    match read_pins(home):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case pinned:
            return run_inventory(
                project=project, output=output, home=home, pins=pinned.value
            )


@do
def inventory(
    project: Path,
    *,
    output: Path,
    home: Path,
    pins: Pins,
) -> Steps[FrozenList[Report] | Verdict, Malformed, Scope]:
    root = yield from canonical(project).failing_as(filesystem_error)
    logs = yield from canonical(output).failing_as(filesystem_error)
    _ = yield from create_directory(logs).failing_as(filesystem_error)
    context = yield from offload(
        partial(inventory_context, root, home=home, logs=logs, pins=pins)
    )
    reports = yield from analysed(context, mode=AnalysisMode.INVENTORY)
    return reports


def inventory_context(
    root: Path,
    *,
    home: Path,
    logs: Path,
    pins: Pins,
) -> Context:
    return Context(
        project=root,
        standards=home,
        pins=pins,
        snapshot=worktree(root),
        logs=logs,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of(os.environ),
    )


def run_inventory(
    *,
    project: Path,
    output: Path,
    home: Path,
    pins: Pins,
) -> int:
    work = inventory(project, output=output, home=home, pins=pins)
    match run(work, core_limit=1):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case Ok(Verdict(status=Failed(reason=Reason(text=reason)))):
            _ = sys.stderr.write(f"{reason}\n")
            return 1
        case Ok(Verdict()):
            return 1
        case _:
            return 0


def main() -> int:
    match sys.argv:
        case [_, "inventory", project, output]:
            return configured_inventory(
                project=Path(project), output=Path(output)
            )
        case [_, "modules", *arguments]:
            return module_report(FrozenList(arguments))
        case [_, "--help"]:
            _ = sys.stdout.write(USAGE)
            return 0
        case _:
            _ = sys.stderr.write(USAGE)
            return 2
