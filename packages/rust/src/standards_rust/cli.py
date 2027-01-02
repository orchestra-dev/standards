import sys
from functools import partial
from pathlib import Path
from typing import Annotated, Final, assert_never, final

from checks.base.pins import Pins
from checks.base.values import Failed, Reason, Verdict
from checks.runtime.installed_tools import read_pins, standards
from standards_cli.arguments import build
from standards_cli.schema import Help, Positional
from std import blocking
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.effect import Scope, Steps, TracerPort, do
from std.record import record
from std.result import Err, Ok
from std.runtime import reserved_cores, run
from std.schema import Malformed
from std.telemetry import printed

from standards_rust.languages import modules
from standards_rust.languages.inventory import Request, inspected, prepared
from standards_rust.languages.resolved import (
    canonical,
    create_directory,
    filesystem_error,
)
from standards_rust.rules.resolved import RULES

MIN_CHILDREN: Final = 2
USAGE: Final = (
    "python -m standards_rust inventory PROJECT OUTPUT [--jobs N] [--check RULE ...]\n"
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
    match outcome := (
        modules.project_report(options.project) > run(core_limit=1)
    ):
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


@final
@record
class Inventory:
    project: Annotated[Path, Positional(text="Cargo workspace")]
    output: Annotated[
        Path, Positional(text="logs and full inventory directory")
    ]
    jobs: Annotated[
        int | None, Help(text="limit shared Cargo jobs to this many")
    ] = None
    check: Annotated[
        FrozenList[str],
        Help(
            text="repeat to check selected rules and print JSON instead of writing inventory.json",
            metavar="RULE",
        ),
    ] = FrozenList[str]()


def inventory_request(arguments: OrderedSequence[str]) -> Request:
    parser = build(Inventory, program="python -m standards_rust inventory")
    options = parser.parse(arguments)
    if options.jobs is not None and options.jobs < 1:
        parser.program.error("--jobs must be positive")
    selected = FrozenOrderedSet.of(options.check)
    if extra := selected - RULES:
        choices = ", ".join(sorted(RULES))
        parser.program.error(
            f"unknown resolved rule {', '.join(extra)}. Choose from {choices}"
        )
    return Request(
        project=options.project,
        output=options.output,
        jobs=options.jobs,
        selected=selected,
    )


@do
def inventory(
    request: Request,
    *,
    home: Path,
    pins: Pins,
    tracer: TracerPort,
) -> Steps[int | Verdict, Malformed, Scope]:
    root = yield from canonical(request.project).failing_as(filesystem_error)
    logs = yield from canonical(request.output).failing_as(filesystem_error)
    _ = yield from create_directory(logs).failing_as(filesystem_error)
    jobs = yield from reserved_cores(at_most=request.jobs, wait=True)
    context = yield from blocking.call(
        partial(prepared, root, home=home, logs=logs, pins=pins, jobs=jobs)
    )
    result = yield from inspected(
        context, selected=request.selected, tracer=tracer
    )
    return result


def run_inventory(arguments: OrderedSequence[str]) -> int:
    request = inventory_request(arguments)
    home = standards()
    match pinned := read_pins(home):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case _:
            pins = pinned.value
    work = inventory(request, home=home, pins=pins, tracer=printed())
    match work > run(core_limit=1):
        case Err(error):
            _ = sys.stderr.write(f"{error.message}\n")
            return 2
        case Ok(Verdict(status=Failed(reason=Reason(text=reason)))):
            _ = sys.stderr.write(f"{reason}\n")
            return 1
        case Ok(Verdict()):
            return 1
        case Ok(int() as status):
            return status
        case _:
            return 1


def main() -> int:
    match sys.argv:
        case [_, "inventory", *arguments]:
            return run_inventory(FrozenList.of(arguments))
        case [_, "modules", *arguments]:
            return module_report(FrozenList.of(arguments))
        case [_, "--help"]:
            _ = sys.stdout.write(USAGE)
            return 0
        case _:
            _ = sys.stderr.write(USAGE)
            return 2
