from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final, Never, final
lazy from collections.abc import Callable, Iterable, Iterator

import std.effect
from librarian.core.hermetic import Isolation
from librarian.shell.process_inputs import process_store
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record, stateful
from std.result import Err, Ok, Result, Steps, catching, do
from std.schema import Malformed
lazy from librarian.core.process_inputs import ExecutionEvidence
lazy from librarian.core.verification import LocalBinding

from checks.base import ast_grep
from checks.base.exceptions import RULES, RuleId
from checks.base.items import UNNAMED
from checks.base.values import Outcome, Passed, Verdict, summarized
from checks.languages import syntax, syntax_inputs
from checks.languages.checkout import tracked_paths
from checks.languages.judging import (
    end_to_end_at,
    exceptions_at,
    readable,
    ruled,
    text_of,
    told,
    undecoded,
)
from checks.languages.rule_files import beside, head_of, rule_files, writes_in
from checks.languages.scan_process import RuleScan, declared_commands, run_scan
from checks.languages.tools import NO_UVX, ast_grep_cli
from checks.plan.end_to_end import SUITE_CONFIG, started
from checks.plan.units import EXCEPTED, PerRule, Units, config_names
from checks.plan.verdicts import FAILED, stopped
from checks.runtime.process import appended
from checks.runtime.runner import log_of
from checks.runtime.schemas import DECODERS, known
lazy from checks.base.ast_grep import RuleGrammar
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records
lazy from checks.plan.declaration import Context
lazy from checks.plan.end_to_end import EndToEndSuite
lazy from checks.plan.units import Config
lazy from checks.runtime.isolation import ToolProcess


@final
@record
class ProjectRule:
    path: PurePosixPath
    config: Path
    id: RuleId


def text_at(root: Path, *, path: PurePosixPath) -> str:
    match readable(root, path=path):
        case Ok(str() as found):
            return found
        case _:
            return ""


def rules_in(
    context: Context,
    *,
    shipped: Iterable[str],
) -> OrderedMapping[str, Path]:
    found = FrozenList((
        *(rule for folder in shipped for rule in rule_files(Path(folder))),
        *(
            context.project / rule
            for rule in ast_grep.rules(tracked_paths(context)).configs
        ),
    ))
    return FrozenOrderedDict(
        (head.id, rule)
        for rule in found
        if (head := head_of(text_of(rule))) is not None
    )


def rule_paths(
    context: Context,
    *,
    shipped: Iterable[str],
) -> OrderedMapping[str, PurePosixPath]:
    return FrozenOrderedDict(
        (rule, PurePosixPath(path))
        for rule, path in rules_in(context, shipped=shipped).items()
    )


def rule_inputs(context: Context, *, shipped: Iterable[str]) -> Iterator[str]:
    project = ast_grep.rules(tracked_paths(context))
    folders = FrozenOrderedSet((
        *(
            folder.parent
            for folder in map(Path, shipped)
            if folder.name == "rules"
        ),
        *(context.project / path.parent for path in project.configs.values()),
    ))
    yield from (
        (folder / name).as_posix()
        for folder in folders
        for name in (*ast_grep.CONFIGS, "utils")
    )


def rules_units(
    context: Context,
    *,
    shipped: Iterable[str],
    config: Iterable[Config],
) -> Units:
    return Units(
        grain=PerRule(rules=partial(rule_paths, context, shipped=shipped)),
        config=FrozenList((
            EXCEPTED,
            SUITE_CONFIG,
            *config,
        )),
        tool="ast-grep",
        configs=config_names(*ast_grep.CONFIGS),
    )


class ItemMatching(Enum):
    NAMED = auto()
    UNNAMED = auto()


@final
@record
class Scan:
    config: Path
    files: FrozenOrderedSet[PurePosixPath]
    item_matching: ItemMatching
    shipped: FrozenOrderedSet[str] | None = None
    grammar: RuleGrammar | None = None

    def command(self, selected: Iterable[str]) -> RuleScan:
        return RuleScan(
            config=self.config,
            files=self.files,
            selected=FrozenList(selected),
            shipped=self.shipped,
            grammar=self.grammar,
        )


type Scans = Callable[[Context], OrderedSequence[Scan] | Verdict]


@final
@stateful
class RuleInputs:
    scans: Scans
    config: FrozenList[Config] = FrozenList()


@final
@stateful
class ScanReport:
    text: str
    dependencies: ExecutionEvidence | None


@std.effect.do
def checked_scan(
    context: Context,
    *,
    report_suffix: str,
    scan: RuleScan,
    tool: ToolProcess | None,
) -> std.effect.Steps[ScanReport, Verdict]:
    output = context.logs / f"ast-grep-{report_suffix}.jsonl"
    result = yield from run_scan(context, scan=scan, output=output, tool=tool)
    done = result.finished
    if done.status < 0:
        yield from Err(FAILED)
    stop = stopped(done.status, missing=NO_UVX, failure=FAILED, tolerated=1)
    if stop is not None:
        yield from Err(stop)
    return ScanReport(
        text=done.stdout.decode(errors="replace"),
        dependencies=result.dependencies,
    )


@std.effect.do
def executed_scans(
    context: Context,
    *,
    planned: OrderedMapping[str, RuleScan],
) -> std.effect.Steps[FrozenList[ScanReport], Verdict]:
    if (
        context.process is not None
        and context.process.isolation is Isolation.NAMESPACES
    ):
        prepared = yield from syntax_inputs.plan(context, planned=planned)
        if prepared is not None:
            results = yield from syntax.reports(context, plan=prepared)
            return FrozenList(
                ScanReport(text=result.text, dependencies=result.evidence)
                for result in results
            )

    def execute(
        tools: OrderedMapping[str, ToolProcess],
    ) -> std.effect.Effect[FrozenList[ScanReport], Verdict]:
        return std.effect.collected(
            (
                checked_scan(
                    context, report_suffix=name, scan=scan, tool=tools.get(name)
                )
                for name, scan in planned.items()
            ),
            at_once=1,
        )

    group = (
        (yield from declared_commands(context, planned=planned))
        if context.process is not None
        and context.process.isolation is Isolation.NAMESPACES
        else None
    )
    if group is None:
        ordinary = yield from execute(FrozenOrderedDict())
        return ordinary
    reports = yield from group.run(
        context, log=log_of(context, name=RULES), execute=execute
    )
    return reports


@std.effect.do
def scan_report(
    context: Context,
    *,
    report_suffix: str,
    scan: RuleScan,
) -> std.effect.Steps[ScanReport, Verdict]:
    planned = FrozenOrderedDict(((report_suffix, scan),))
    (report,) = yield from executed_scans(context, planned=planned)
    return report


def commands(
    scans: OrderedSequence[Scan],
    *,
    exceptions: Exceptions | None,
) -> Iterator[tuple[str, RuleScan]]:
    yield from (
        (str(number), scan.command(ast_grep.WITHOUT_ITEMS))
        for number, scan in enumerate(scans)
        if scan.files
    )
    if exceptions is None:
        return
    named = (scan for scan in scans if scan.item_matching is ItemMatching.NAMED)
    for number, scan in enumerate(named):
        files = ast_grep.named_files(scan.files, exceptions=exceptions)
        items = replace(scan, files=FrozenOrderedSet(files))
        if items.files:
            yield f"items-{number}", items.command(ast_grep.ONLY_ITEMS)


@do
def planned_scans(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
) -> Steps[FrozenOrderedDict[str, RuleScan], Malformed]:
    if any(scan.item_matching is ItemMatching.NAMED for scan in scans):
        exceptions = yield from exceptions_at(context.project)
    else:
        exceptions = None
    return FrozenOrderedDict(commands(scans, exceptions=exceptions))


def recorded(
    context: Context,
    *,
    reports: OrderedSequence[ScanReport],
) -> Result[LocalBinding | None, Malformed]:
    if context.local is None:
        return Ok(None)
    store = process_store(context.project, check=context.local)
    evidence = FrozenList(report.dependencies for report in reports)
    if store is not None:
        match store.save(evidence):
            case Ok(binding) if binding is not None:
                return Ok(binding)
            case _:
                pass
    if not evidence or None in evidence:
        return Ok(None)
    return Err(
        Malformed(message="could not save the local rule process inputs")
    )


@std.effect.do
def ast_grep_report(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
) -> std.effect.Steps[ast_grep.Scanned, Verdict | Malformed]:
    planned = yield from blocking.call(
        partial(planned_scans, context, scans=scans)
    )
    reports = yield from executed_scans(context, planned=planned)
    regular = sum(
        command.selected == ast_grep.WITHOUT_ITEMS
        for command in planned.values()
    )
    binding = yield from blocking.call(
        partial(recorded, context, reports=reports)
    )
    return ast_grep.Scanned(
        report="".join(found.text for found in reports[:regular]),
        items="".join(found.text for found in reports[regular:]),
        local=binding,
        files=FrozenList(path for scan in scans for path in scan.files),
        rules=FrozenOrderedSet(
            rule.stem for scan in scans for rule in beside(scan.config)
        ),
    )


def unexcepted(
    rule: str,
    *,
    files: Iterable[PurePosixPath],
    exceptions: Exceptions,
) -> Iterator[PurePosixPath]:
    globs = FrozenList(exceptions.paths(rule))
    return (
        path
        for path in files
        if not exceptions.covers(rule, path=path, item=UNNAMED)
        and not any(glob.matches(path) for glob in globs)
    )


NO_FIX_EXCLUSIONS: Final[
    OrderedMapping[str, FrozenOrderedSet[PurePosixPath]]
] = FrozenOrderedDict()


def fix_runs(
    scan: Scan,
    *,
    exceptions: Exceptions,
    excluded: OrderedMapping[
        str, FrozenOrderedSet[PurePosixPath]
    ] = NO_FIX_EXCLUSIONS,
) -> OrderedMapping[FrozenList[PurePosixPath], FrozenList[str]]:
    kept = FrozenList(
        (
            rule.stem,
            FrozenList(
                path
                for path in unexcepted(
                    rule.stem, files=scan.files, exceptions=exceptions
                )
                if path not in excluded.get(rule.stem, ())
            ),
        )
        for rule in beside(scan.config)
    )
    return FrozenOrderedDict(
        (
            files,
            FrozenList(
                rule for rule, kept_files in kept if kept_files == files
            ),
        )
        for files in FrozenOrderedSet(files for _, files in kept if files)
    )


@std.effect.do
def rewritten(
    context: Context,
    *,
    config: Path,
    rules: Iterable[str],
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict | None, Never]:
    ids = "|".join(escape(rule) for rule in rules)
    status = yield from appended(
        context,
        argv=(
            *ast_grep_cli(context),
            "scan",
            "--config",
            config.as_posix(),
            "--update-all",
            "--filter",
            f"^(?:{ids})$",
            "--",
            *map(str, files),
        ),
        log=log_of(context, name=RULES),
    )
    return stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)


@std.effect.do
def rules_fixed(
    context: Context,
    *,
    scans: Iterable[Scan],
    exceptions: Exceptions,
    excluded: OrderedMapping[
        str, FrozenOrderedSet[PurePosixPath]
    ] = NO_FIX_EXCLUSIONS,
) -> std.effect.Steps[Verdict, Never]:
    stops = (
        rewritten(context, config=scan.config, rules=rules, files=files)
        for scan in scans
        for files, rules in fix_runs(
            scan, exceptions=exceptions, excluded=excluded
        ).items()
    )
    for stop in stops:
        if (verdict := (yield from stop)) is not None:
            return verdict
    return Verdict(status=Passed())


def standards_ids(scans: Iterable[Scan]) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (head.id, rule.as_posix())
        for scan in scans
        for rule in beside(scan.config)
        if (head := head_of(text_of(rule))) is not None
    )


def foreign_rules(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> Iterator[tuple[PurePosixPath, Path]]:
    own = FrozenOrderedSet(scan.config.resolve() for scan in scans)
    for rule, config in ast_grep.rules(tracked_paths(context)).configs.items():
        local: Path = context.project / config
        if local.resolve() not in own:
            yield rule, local


def applying(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
    files: Iterable[PurePosixPath],
) -> OrderedSequence[ProjectRule]:
    suffixes = FrozenOrderedSet(path.suffix for path in files)
    return FrozenList(
        ProjectRule(path=rule, config=config, id=head.id)
        for rule, config in foreign_rules(context, scans=scans)
        if (head := head_of(text_at(context.project, path=rule))) is not None
        and writes_in(head, suffixes=suffixes)
    )


def reused(
    applied: Iterable[ProjectRule],
    *,
    taken: OrderedMapping[str, str],
) -> Iterator[str]:
    return (
        (
            f"{rule.path}: project rule `{rule.id}` reuses the id of the"
            f" standards rule {standard}; fix: give the project rule its"
            " own id"
        )
        for rule in applied
        if (standard := taken.get(rule.id)) is not None
    )


def with_project(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
) -> FrozenList[Scan] | Verdict:
    files = FrozenOrderedSet(path for scan in scans for path in scan.files)
    applied = applying(context, scans=scans, files=files)
    if applied:
        taken = standards_ids(scans)
        clashes = FrozenList(reused(applied, taken=taken))
        if clashes:
            return told(context, check=RULES, outcome=summarized(clashes))
    return FrozenList((
        *(
            replace(
                scan,
                shipped=FrozenOrderedSet(
                    rule.stem for rule in beside(scan.config)
                ),
            )
            if context.process is not None or context.local is not None
            else scan
            for scan in scans
        ),
        *(
            Scan(
                config=config,
                files=files,
                item_matching=ItemMatching.UNNAMED,
            )
            for config in FrozenOrderedSet(rule.config for rule in applied)
        ),
    ))


def picked(
    files: Iterable[PurePosixPath],
    *,
    selected: Iterable[str],
) -> Iterator[PurePosixPath]:
    wanted = FrozenOrderedSet(map(PurePosixPath, selected))
    if not wanted:
        return iter(files)
    return (path for path in files if path in wanted)


def selected_scans(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> FrozenList[Scan] | Verdict:
    standard = scans(context)
    match standard:
        case Verdict():
            return standard
        case _:
            pass

    def chosen(scan: Scan) -> Scan:
        files = picked(scan.files, selected=selected)
        return replace(scan, files=FrozenOrderedSet(files))

    narrowed = FrozenList(map(chosen, standard))
    return with_project(context, scans=narrowed)


def as_scan_result[T](found: T | Verdict) -> Result[T, Verdict]:
    match found:
        case Verdict():
            return Err(found)
        case _:
            return Ok(found)


@std.effect.do
def scan_reports(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> std.effect.Steps[ast_grep.Scanned, Verdict | Malformed]:
    found = yield from as_scan_result(
        selected_scans(context, scans=scans, selected=selected)
    )
    result = yield from ast_grep_report(context, scans=found)
    return result


@catching(OSError, ValueError, RuntimeError)
def replanned(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> FrozenOrderedDict[str, RuleScan] | None:
    match selected_scans(context, scans=scans, selected=selected):
        case Verdict():
            return None
        case found:
            pass
    match planned_scans(context, scans=found):
        case Ok(planned):
            return planned
        case _:
            return None


@std.effect.do
def validate_scans(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> std.effect.Steps[LocalBinding | None, Never]:
    lookup = partial(process_store, context.project, check=context.local)
    store = yield from blocking.call(lookup)
    if store is None:
        return None
    plan = partial(replanned, context, scans=scans, selected=selected)
    match (yield from blocking.call(plan).merged()):
        case FrozenOrderedDict() as planned:
            pass
        case _:
            return None
    prepared = yield from syntax_inputs.plan(context, planned=planned)
    if prepared is not None:
        inputs = prepared.inputs()
        binding = yield from blocking.call(partial(store.confirmed, inputs))
        return binding
    commands = yield from declared_commands(context, planned=planned)
    if commands is None or len(commands.inputs) != len(planned):
        return None
    group = yield from commands.captured(None)
    if group is None:
        return None
    evidence = FrozenList(group.evidence())
    current = yield from blocking.call(partial(store.confirmed, evidence))
    return current


def scan_failed(context: Context, *, error: Verdict | Malformed) -> Verdict:
    match error:
        case Verdict():
            return error
        case _:
            return undecoded(context, check=RULES, error=error)


type MatchAdjustment = Callable[
    [OrderedSequence[ast_grep.Match]], OrderedSequence[ast_grep.Match]
]


@final
@stateful
class ScanPolicy:
    allowed: Callable[[ast_grep.Match], bool] | None = None
    adjust: MatchAdjustment | None = None
    additional_rules: FrozenOrderedSet[str] = FrozenOrderedSet[str]()

    def adjusted(
        self,
        matched: OrderedSequence[ast_grep.Match],
    ) -> OrderedSequence[ast_grep.Match]:
        kept = (
            FrozenList(match for match in matched if not allowed(match))
            if (allowed := self.allowed) is not None
            else matched
        )
        return self.adjust(kept) if self.adjust is not None else kept


STANDARD_SCAN: Final = ScanPolicy()


@std.effect.do
def scanned(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
    policy: ScanPolicy = STANDARD_SCAN,
) -> std.effect.Steps[Verdict, Never]:
    match end_to_end_at(context):
        case Err(error):
            return undecoded(context, check=RULES, error=error)
        case loaded:
            suites = loaded.value
    if suites.problems:
        return told(context, check=RULES, outcome=summarized(suites.problems))
    match (
        yield from scan_reports(
            context, scans=scans, selected=selected
        ).merged()
    ):
        case Verdict() | Malformed() as error:
            return scan_failed(context, error=error)
        case judged:
            pass

    @do
    def scan_outcome() -> Steps[Outcome, Malformed]:
        exceptions = yield from exceptions_at(context.project)
        required = ast_grep.wanted(judged.report, items=judged.items)
        outcome = yield from rules_outcome(
            judged,
            exceptions=exceptions,
            records=known(DECODERS, wanted=required),
            suites=suites.suites,
            policy=policy,
        )
        return outcome

    verdict = yield from blocking.call(
        partial(ruled, context, check=RULES, judge=scan_outcome)
    )
    return replace(verdict, local=judged.local)


@do
def rules_outcome(
    scanned: ast_grep.Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
    suites: OrderedSequence[EndToEndSuite],
    policy: ScanPolicy,
) -> Steps[Outcome, Malformed]:
    matched = yield from ast_grep.named(
        scanned.report,
        items=scanned.items,
        records=records,
    )
    adjusted = policy.adjusted(matched)
    return ast_grep.judged(
        started(adjusted, suites=suites),
        scanned=replace(scanned, rules=scanned.rules | policy.additional_rules),
        exceptions=exceptions,
    )
