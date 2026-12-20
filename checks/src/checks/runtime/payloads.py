from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterable

from pydantic import with_config
from std.codec import JsonValue, Recoverable, TomlValue
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.ast_grep import (
    Item,
    Match,
    Position,
    Span,
    fixed,
    parse_item,
    parse_match,
)
from checks.base.exceptions import (
    ALLOWANCE,
    BaselineAllowance,
    ExceptionsFile,
    ExceptionTable,
    RuleId,
    UnreadAllowance,
    known_field,
    table_count,
    table_path,
    trimmed,
)
from checks.base.package_json import PackageManifest
from checks.base.schema import FrozenJsonValue
from checks.plan.command_checks import (
    COMMAND_CHECK_KEYS,
    ChecksFile,
    CommandCheckTable,
    EndToEndTable,
    InvalidPlace,
    place,
    places,
    relative_path,
)
from checks.plan.parts import (
    FIXTURES,
    PART_KEYS,
    SPECS,
    PartsFile,
    PartTable,
    UnfitSpecs,
)
from checks.rules.repository.markdown import Specs
from checks.rules.repository.run_steps import (
    LiteralCondition,
    Workflow,
    WorkflowJob,
    WorkflowStep,
)
from checks.rules.repository.workflows import ActionlintError

EXCEPTION: Final = "exception"
PATH: Final = "path"


class ExceptionFields(TypedDict, total=False, extra_items=TomlValue):
    path: Recoverable[str]
    rule: Recoverable[str]
    reason: Recoverable[str]
    names: Recoverable[FrozenList[str]]
    binaries: Recoverable[FrozenList[str]]
    dependencies: Recoverable[FrozenList[str]]
    count: Recoverable[int]
    allowance: Recoverable[BaselineAllowance]


@with_config(strict=True)
class ExceptionDocument(TypedDict, total=False, extra_items=TomlValue):
    exception: FrozenList[Recoverable[ExceptionFields]]


def listed(
    value: Iterable[str] | None,
) -> FrozenList[str]:
    return FrozenList(value or ())


def exception_table(fields: ExceptionFields) -> ExceptionTable:
    return ExceptionTable(
        path=table_path(fields.get("path")),
        rule=trimmed(fields.get("rule")),
        reason=trimmed(fields.get("reason")),
        names=listed(fields.get("names")) if "names" in fields else None,
        binaries=listed(fields.get("binaries"))
        if "binaries" in fields
        else None,
        dependencies=listed(fields.get("dependencies"))
        if "dependencies" in fields
        else None,
        count=table_count(fields.get("count")) if "count" in fields else None,
        allowance=(fields.get(ALLOWANCE) or UnreadAllowance())
        if ALLOWANCE in fields
        else None,
        unknown=FrozenList(key for key in fields if not known_field(key)),
    )


def exceptions_file(document: ExceptionDocument) -> ExceptionsFile:
    return ExceptionsFile(
        tables=FrozenList(
            exception_table(fields) if fields is not None else None
            for fields in document.get(EXCEPTION, ())
        ),
        unknown=FrozenList(key for key in document if key != EXCEPTION),
    )


PartFields: Final = TypedDict(
    "PartFields",
    {
        "language": Recoverable[str],
        "path": Recoverable[str],
        "checks": Recoverable[FrozenList[str]],
        "test-env": Recoverable[FrozenList[str]],
        "test-files": Recoverable[FrozenList[str]],
        "test-trees": Recoverable[FrozenList[str]],
    },
    total=False,
    extra_items=TomlValue,
)


@with_config(strict=True)
class PartDocument(TypedDict, total=False, extra_items=TomlValue):
    part: FrozenList[Recoverable[PartFields]]
    specs: Recoverable[str]
    fixtures: Recoverable[FrozenList[str]]


def optional[T](value: Iterable[T] | None) -> FrozenList[T] | None:
    return FrozenList(value) if value is not None else None


def part_table(fields: PartFields) -> PartTable:
    return PartTable(
        language=fields.get("language"),
        path=relative_path(fields.get(PATH)),
        checks=optional(fields.get("checks", ())),
        test_env=optional(fields.get("test-env", ())),
        test_file_variables=optional(fields.get("test-files", ())),
        test_trees=optional(fields.get("test-trees", ())),
        unknown=FrozenList(key for key in fields if key not in PART_KEYS),
    )


def specs_setting(document: PartDocument) -> Specs | UnfitSpecs | None:
    if SPECS not in document:
        return None
    match relative_path(document.get(SPECS)):
        case PurePosixPath() as folder if folder.parts:
            return Specs(folder=folder)
        case _:
            return UnfitSpecs()


def fixture_folders(document: PartDocument) -> FrozenList[PurePosixPath] | None:
    given = document.get(FIXTURES, FrozenList())
    if given is None:
        return None
    paths = FrozenList(map(relative_path, given))
    fitted = FrozenList(path for path in paths if path and path.parts)
    return fitted if len(fitted) == len(paths) else None


def parts_file(document: PartDocument) -> PartsFile:
    return PartsFile(
        parts=FrozenList(
            part_table(fields) if fields is not None else None
            for fields in document.get("part", ())
        ),
        specs=specs_setting(document),
        fixtures=fixture_folders(document),
    )


class CommandCheckFields(TypedDict, total=False, extra_items=TomlValue):
    name: Recoverable[str]
    command: Recoverable[FrozenList[str]]
    tools: Recoverable[FrozenList[str]]
    reads: Recoverable[FrozenList[str]]
    paths: Recoverable[FrozenList[str]]
    packages: Recoverable[FrozenList[str]]
    cases: Recoverable[str]


class EndToEndFields(TypedDict, total=False, extra_items=TomlValue):
    path: Recoverable[str]


@with_config(strict=True)
class ChecksDocument(TypedDict, total=False, extra_items=TomlValue):
    check: FrozenList[Recoverable[CommandCheckFields]]
    e2e: FrozenList[Recoverable[EndToEndFields]]


def command_check_table(fields: CommandCheckFields) -> CommandCheckTable:
    reads = fields.get("reads", FrozenList[str]())
    paths = fields.get("paths", FrozenList[str]())
    return CommandCheckTable(
        name=fields.get("name"),
        command=optional(fields.get("command")),
        tools=optional(fields.get("tools", ())),
        reads=optional(places(reads)),
        paths=optional(places(paths)),
        packages=optional(fields.get("packages", ())),
        cases=(
            place(fields.get("cases") or "")
            or InvalidPlace(text=fields.get("cases") or "")
        )
        if "cases" in fields
        else None,
        unknown=FrozenList(
            key for key in fields if key not in COMMAND_CHECK_KEYS
        ),
    )


def end_to_end_table(fields: EndToEndFields) -> EndToEndTable:
    return EndToEndTable(
        path=relative_path(fields.get(PATH)),
        unknown=FrozenList(key for key in fields if key != PATH),
    )


def checks_file(document: ChecksDocument) -> ChecksFile:
    return ChecksFile(
        checks=FrozenList(
            command_check_table(fields) if fields is not None else None
            for fields in document.get("check", ())
        ),
        e2e=FrozenList(
            end_to_end_table(fields) if fields is not None else None
            for fields in document.get("e2e", ())
        ),
        tables=FrozenList(document),
    )


class WorkspacePackages(TypedDict, total=False, extra_items=JsonValue):
    packages: FrozenList[str]


class PackageStandards(TypedDict, total=False, extra_items=JsonValue):
    layer: FrozenJsonValue


class PackageDocument(TypedDict, total=False, extra_items=JsonValue):
    name: Recoverable[str]
    standards: Recoverable[PackageStandards]
    version: str
    workspaces: FrozenList[str] | WorkspacePackages
    imports: Recoverable[FrozenOrderedDict[str, FrozenJsonValue]]
    dependencies: Recoverable[FrozenOrderedDict[str, FrozenJsonValue]]
    devDependencies: Recoverable[FrozenOrderedDict[str, FrozenJsonValue]]


def package_manifest(document: PackageDocument) -> PackageManifest:
    standards = document.get("standards") or PackageStandards()
    workspaces = document.get("workspaces")
    patterns = (
        workspaces.get("packages")
        if isinstance(workspaces, dict)
        else workspaces
    )
    return PackageManifest(
        name=document.get("name"),
        layer=standards.get("layer"),
        workspaces=patterns or FrozenList(),
        imports=document.get("imports") or FrozenOrderedDict(),
        dependencies=document.get("dependencies") or FrozenOrderedDict(),
        dev_dependencies=document.get("devDependencies") or FrozenOrderedDict(),
    )


class RuleMatcher(TypedDict, total=False, extra_items=JsonValue):
    kind: str
    any: FrozenList[RuleMatcher]
    all: FrozenList[RuleMatcher]


class RuleMetadata(TypedDict, extra_items=JsonValue):
    topic: NotRequired[str]


class RuleDefinition(TypedDict, extra_items=JsonValue):
    id: RuleId
    language: NotRequired[str]
    severity: NotRequired[Recoverable[str]]
    note: NotRequired[Recoverable[str]]
    metadata: NotRequired[Recoverable[RuleMetadata]]
    fix: NotRequired[JsonValue]
    rule: NotRequired[RuleMatcher]


class Captured(TypedDict, extra_items=JsonValue):
    text: str


class Metadata(TypedDict, extra_items=JsonValue):
    min_file_count: NotRequired[int]


class ItemBindings(TypedDict, extra_items=JsonValue):
    NAME: Captured


class ItemVariables(TypedDict, extra_items=JsonValue):
    single: ItemBindings


class PositionPayload(TypedDict, extra_items=JsonValue):
    line: int
    column: int


class SpanPayload(TypedDict, extra_items=JsonValue):
    start: PositionPayload
    end: PositionPayload


def position_of(payload: PositionPayload) -> Position:
    return Position(line=payload.get("line"), column=payload.get("column"))


def span_of(record: AstGrepRecord | ItemRecord) -> Span:
    payload = record.get("range")
    return Span(
        start=position_of(payload.get("start")),
        end=position_of(payload.get("end")),
    )


class ItemRecord(TypedDict, extra_items=JsonValue):
    file: str
    range: SpanPayload
    metaVariables: ItemVariables


class AstGrepRecord(TypedDict, extra_items=JsonValue):
    file: str
    range: SpanPayload
    ruleId: str
    message: str
    note: NotRequired[str | None]
    severity: NotRequired[str]
    replacement: NotRequired[str]
    metadata: NotRequired[Metadata]
    metaVariables: NotRequired[JsonValue]


def file_count(record: AstGrepRecord) -> int:
    match record.get("metadata"):
        case None:
            return 0
        case metadata:
            return metadata.get("min_file_count", 0)


def ast_grep_match(record: AstGrepRecord) -> Match:
    message = fixed(record.get("message"), note=record.get("note"))
    match = parse_match(
        file=record.get("file"),
        span=span_of(record),
        rule=record.get("ruleId"),
        message=message,
        min_file_count=file_count(record),
    )
    match record.get("metaVariables"):
        case {"single": {"MACRO": {"text": str(macro)}}}:
            return replace(match, macro=macro)
        case _:
            return match


def captured_name(variables: ItemVariables) -> str:
    bindings = variables.get("single")
    name = bindings.get("NAME")
    return name.get("text")


def ast_grep_item(record: ItemRecord) -> Item:
    name = captured_name(record.get("metaVariables"))
    return parse_item(
        file=record.get("file"),
        span=span_of(record),
        name=name,
    )


class Step(TypedDict, total=False, extra_items=JsonValue):
    run: str
    shell: str


class RunDefaults(TypedDict, total=False, extra_items=JsonValue):
    shell: str


class Defaults(TypedDict, total=False, extra_items=JsonValue):
    run: RunDefaults


Job: Final = TypedDict(
    "Job",
    {
        "steps": FrozenList[Step],
        "defaults": Defaults,
        "name": str,
        "uses": str,
        "if": str | bool,
    },
    total=False,
)


class Runs(TypedDict, total=False, extra_items=JsonValue):
    using: str
    steps: FrozenList[Step]


class Trigger(TypedDict, total=False, extra_items=JsonValue):
    workflows: str | FrozenList[str]


type Triggers = (
    str
    | FrozenList[str]
    | FrozenOrderedDict[
        str, Trigger | FrozenList[FrozenOrderedDict[str, str]] | None
    ]
)


class StepFile(TypedDict, total=False, extra_items=JsonValue):
    name: str
    on: Triggers
    jobs: FrozenOrderedDict[str, Job]
    defaults: Defaults
    runs: Runs


def trigger_events(on: Iterable[str]) -> FrozenList[str]:
    return FrozenList((on,)) if isinstance(on, str) else FrozenList(on)


def default_shell(defaults: Defaults | None) -> str | None:
    run = defaults.get("run") if defaults else None
    return run.get("shell") if run else None


def workflow_step(step: Step) -> WorkflowStep:
    return WorkflowStep(run=step.get("run"), shell=step.get("shell"))


def workflow_condition(job: Job) -> str | LiteralCondition | None:
    match job.get("if"):
        case True:
            return LiteralCondition.ENABLED
        case False:
            return LiteralCondition.DISABLED
        case expression:
            return expression


def workflow_job(job: Job) -> WorkflowJob:
    return WorkflowJob(
        name=job.get("name"),
        condition=workflow_condition(job),
        shell=default_shell(job.get("defaults")),
        steps=FrozenList(workflow_step(step) for step in job.get("steps", ())),
    )


def workflow(file: StepFile) -> Workflow:
    runs = file.get("runs", Runs())
    return Workflow(
        events=trigger_events(file.get("on", ())),
        shell=default_shell(file.get("defaults")),
        using=runs.get("using"),
        steps=FrozenList(workflow_step(step) for step in runs.get("steps", ())),
        jobs=FrozenOrderedDict(
            (name, workflow_job(job))
            for name, job in file.get(
                "jobs",
                FrozenOrderedDict[str, Job](),
            ).items()
        ),
    )


class ActionlintPayload(TypedDict, extra_items=JsonValue):
    message: str
    filepath: str
    line: int
    column: int
    kind: str


def actionlint_error(payload: ActionlintPayload) -> ActionlintError:
    return ActionlintError(
        message=payload.get("message"),
        filepath=payload.get("filepath"),
        line=payload.get("line"),
        column=payload.get("column"),
        kind=payload.get("kind"),
    )
