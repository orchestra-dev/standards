from pathlib import Path
from typing import Final, assert_never, final

from checks.base.values import Failed, Reason, Verdict
from checks.runtime.installed_tools import read_pins, standards
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Scope, Steps, do
from std.files import STDOUT
from std.program import ARGV, Option, Positional, Usage, about, parsed, program
from std.record import record
from std.result import Err, Ok, Result
from std.runtime import reserved_cores
from std.schema import Malformed, Whole
from std.stream import step
from std.telemetry import printed
lazy from checks.base.pins import Pins
lazy from std.collections import OrderedSequence

from standards_rust.languages import modules
from standards_rust.languages.inventory import inspected, prepared
from standards_rust.languages.resolved import (
    canonical,
    create_directory,
    filesystem_error,
)
from standards_rust.rules.resolved import RULES

EXIT_CODES: Final = FrozenOrderedDict(
    (Malformed, 2), (OSError, 2), (ValueError, 2)
)


@final
class Children(Whole, least=2): ...


@final
class Jobs(Whole, least=1): ...


@about("report the module forwarding of a Cargo project")
@record
class Modules:
    project: Positional[Path] = Positional(text="Cargo project")
    min_children: Option[Children] = Option(
        default=Children(2), text="smallest flattened module to report"
    )


@about("audit a Cargo workspace with the resolved rules")
@record
class Inventory:
    project: Positional[Path] = Positional(text="Cargo workspace")
    output: Positional[Path] = Positional(
        text="logs and full inventory directory"
    )
    jobs: Option[Jobs | None] = Option(
        default=None, text="limit shared Cargo jobs to this many"
    )
    check: Option[FrozenList[str]] = Option(
        default=FrozenList[str](),
        metavar="RULE",
        text="repeat to check selected rules and print JSON instead of writing inventory.json",
    )


@record
class Refused:
    message: str


@do
def reported(
    options: Modules,
) -> Steps[None, Malformed | OSError | ValueError]:
    found = yield from modules.project_report(options.project)
    text = modules.report_text(found, min_children=options.min_children)
    _ = yield from f"{text}\n" >> STDOUT


@step
def known_rules(
    given: OrderedSequence[str],
) -> Result[FrozenOrderedSet[str], Usage]:
    selected = FrozenOrderedSet.of(given)
    if extra := selected - RULES:
        choices = ", ".join(sorted(RULES))
        return Err(
            Usage(
                message=f"unknown resolved rule {', '.join(extra)}. Choose from {choices}\n"
            )
        )
    return Ok(selected)


@step
def passing(found: int | Verdict) -> Result[None, Refused]:
    match found:
        case 0:
            return Ok(None)
        case Verdict(status=Failed(reason=Reason(text=reason))):
            return Err(Refused(message=reason))
        case _:
            return Err(Refused(message="the selected rules found problems"))


@do
def audited(
    options: Inventory,
) -> Steps[None, Malformed | Refused | Usage, Scope]:
    selected = yield from known_rules(options.check)
    home = standards()
    pins: Pins = yield from read_pins(home)
    root = yield from canonical(options.project).failing_as(filesystem_error)
    logs = yield from canonical(options.output).failing_as(filesystem_error)
    _ = yield from create_directory(logs).failing_as(filesystem_error)
    jobs = yield from reserved_cores(at_most=options.jobs, wait=True)
    context = yield from (
        root >> prepared(home=home, logs=logs, pins=pins, jobs=jobs)
    )
    found = yield from inspected(context, selected=selected, tracer=printed())
    yield from passing(found)


@do
def performed(
    command: Inventory | Modules,
) -> Steps[None, Malformed | OSError | Refused | Usage | ValueError, Scope]:
    match command:
        case Inventory():
            yield from audited(command)
        case Modules():
            yield from reported(command)
        case _:
            assert_never(command)


def main() -> int:
    return ARGV >> parsed(Inventory | Modules) >> performed > program(
        codes=EXIT_CODES, core_limit=1
    )
