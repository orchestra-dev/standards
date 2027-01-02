from enum import Enum, auto
from functools import partial
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final, Never, final
lazy from collections.abc import Callable, Iterable, Iterator

import std.effect
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, record, stateful, to
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed
from std.stream import step

from checks.base import ast_grep
from checks.base.ast_grep import Scanned
from checks.base.exceptions import RULES, RuleId
from checks.base.items import UNNAMED
from checks.base.values import Outcome, Passed, Verdict, summarized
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
from checks.languages.tools import NO_UVX, ast_grep_cli, report_text
from checks.plan.end_to_end import SUITE_CONFIG, started
from checks.plan.units import EXCEPTED, PerRule, Units, config_names
from checks.plan.verdicts import FAILED, stopped
from checks.runtime.process import appended, captured
from checks.runtime.runner import log_of
from checks.runtime.schemas import DECODERS, known
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records
lazy from checks.plan.declaration import Context
lazy from checks.plan.end_to_end import EndToEndSuite
lazy from checks.plan.units import Config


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
    found = FrozenList(
        *(rule for folder in shipped for rule in rule_files(Path(folder))),
        *(
            context.project / rule
            for rule in ast_grep.rules(tracked_paths(context)).configs
        ),
    )
    return FrozenOrderedDict.of_pairs(
        (head.get("id"), rule)
        for rule in found
        if (head := head_of(text_of(rule))) is not None
    )


def rule_paths(
    context: Context,
    *,
    shipped: Iterable[str],
) -> OrderedMapping[str, PurePosixPath]:
    return FrozenOrderedDict.of_pairs(
        (rule, PurePosixPath(path))
        for rule, path in rules_in(context, shipped=shipped).items()
    )


def rule_inputs(context: Context, *, shipped: Iterable[str]) -> Iterator[str]:
    project = ast_grep.rules(tracked_paths(context))
    folders = FrozenOrderedSet(
        *(
            folder.parent
            for folder in map(Path, shipped)
            if folder.name == "rules"
        ),
        *(context.project / path.parent for path in project.configs.values()),
    )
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
        config=FrozenList(EXCEPTED, SUITE_CONFIG, *config),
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


type Scans = Callable[[Context], OrderedSequence[Scan] | Verdict | Malformed]
type ScanFailure = Verdict | Outcome | Malformed


@std.effect.do
def scan_report(
    context: Context,
    *,
    report_suffix: str,
    scan: Scan,
    selected: Iterable[str],
) -> std.effect.Steps[str, Verdict]:
    output = context.logs / f"ast-grep-{report_suffix}.jsonl"
    status = yield from captured(
        context,
        argv=(
            *ast_grep_cli(context),
            "scan",
            "--config",
            scan.config.as_posix(),
            *selected,
            "--json=stream",
            "--include-metadata",
            "--",
            *map(str, scan.files),
        ),
        output=output,
        log=log_of(context, name=RULES),
    )
    stop = stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)
    if stop is not None:
        yield from Err(stop)
    text = yield from report_text(output)
    return text


@std.effect.do
def ast_grep_report(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> std.effect.Steps[str, Verdict]:
    reports = std.effect.collected(
        (
            scan_report(
                context,
                report_suffix=str(number),
                scan=scan,
                selected=ast_grep.WITHOUT_ITEMS,
            )
            for number, scan in enumerate(scans)
            if scan.files
        ),
        at_once=1,
    )
    return "".join((yield from reports))


@std.effect.do
def item_report(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> std.effect.Steps[str, Verdict | Malformed]:
    exceptions = yield from blocking.call(
        partial(exceptions_at, context.project)
    )

    def named_scan(scan: Scan) -> Scan:
        files = ast_grep.named_files(scan.files, exceptions=exceptions)
        return amend(scan, to(Scan, files=FrozenOrderedSet.of(files)))

    named = (
        named_scan(scan)
        for scan in scans
        if scan.item_matching is ItemMatching.NAMED
    )
    reports = std.effect.collected(
        (
            scan_report(
                context,
                report_suffix=f"items-{number}",
                scan=scan,
                selected=ast_grep.ONLY_ITEMS,
            )
            for number, scan in enumerate(named)
            if scan.files
        ),
        at_once=1,
    )
    return "".join((yield from reports))


def unexcepted(
    rule: str,
    *,
    files: Iterable[PurePosixPath],
    exceptions: Exceptions,
) -> Iterator[PurePosixPath]:
    globs = FrozenList.of(exceptions.paths(rule))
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
    kept = FrozenList.of(
        (
            rule.stem,
            FrozenList.of(
                path
                for path in unexcepted(
                    rule.stem, files=scan.files, exceptions=exceptions
                )
                if path not in excluded.get(rule.stem, ())
            ),
        )
        for rule in beside(scan.config)
    )
    return FrozenOrderedDict.of_pairs(
        (
            files,
            FrozenList.of(
                rule for rule, kept_files in kept if kept_files == files
            ),
        )
        for files in FrozenOrderedSet.of(files for _, files in kept if files)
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
    return FrozenOrderedDict.of_pairs(
        (head.get("id"), rule.as_posix())
        for scan in scans
        for rule in beside(scan.config)
        if (head := head_of(text_of(rule))) is not None
    )


def foreign_rules(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> Iterator[tuple[PurePosixPath, Path]]:
    own = FrozenOrderedSet.of(scan.config.resolve() for scan in scans)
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
    suffixes = FrozenOrderedSet.of(path.suffix for path in files)
    return FrozenList.of(
        ProjectRule(path=rule, config=config, id=head.get("id"))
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
) -> Result[FrozenList[Scan], Outcome]:
    files = FrozenOrderedSet.of(path for scan in scans for path in scan.files)
    applied = applying(context, scans=scans, files=files)
    taken = standards_ids(scans)
    if clashes := FrozenList.of(reused(applied, taken=taken)):
        return Err(summarized(clashes))
    widened = FrozenList(
        *scans,
        *(
            Scan(
                config=config,
                files=files,
                item_matching=ItemMatching.UNNAMED,
            )
            for config in FrozenOrderedSet.of(rule.config for rule in applied)
        ),
    )
    return Ok(widened)


def picked(
    files: Iterable[PurePosixPath],
    *,
    selected: Iterable[str],
) -> Iterator[PurePosixPath]:
    wanted = FrozenOrderedSet.of(map(PurePosixPath, selected))
    if not wanted:
        return iter(files)
    return (path for path in files if path in wanted)


def selected_scans(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> Result[FrozenList[Scan], ScanFailure]:
    standard = scans(context)
    match standard:
        case Verdict() | Malformed():
            return Err(standard)
        case _:
            pass

    def chosen(scan: Scan) -> Scan:
        files = picked(scan.files, selected=selected)
        return amend(scan, to(Scan, files=FrozenOrderedSet.of(files)))

    narrowed = FrozenList.of(map(chosen, standard))
    return with_project(context, scans=narrowed)


@std.effect.do
def scan_reports(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> std.effect.Steps[ast_grep.Scanned, ScanFailure]:
    found = yield from selected_scans(context, scans=scans, selected=selected)
    report = yield from ast_grep_report(context, scans=found)
    items = yield from item_report(context, scans=found)
    return ast_grep.Scanned(
        report=report,
        files=FrozenList.of(path for scan in found for path in scan.files),
        rules=FrozenOrderedSet.of(
            rule.stem for scan in found for rule in beside(scan.config)
        ),
        items=items,
    )


@step
@std.effect.do
def scan_failed(
    context: Context,
    *,
    error: ScanFailure,
) -> std.effect.Steps[Verdict, Never]:
    match error:
        case Verdict():
            return error
        case Outcome():
            verdict = yield from (context >> told(check=RULES, outcome=error))
        case _:
            verdict = yield from (
                context >> undecoded(check=RULES, error=error)
            )
    return verdict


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
            FrozenList.of(match for match in matched if not allowed(match))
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
            failure = yield from (
                context >> undecoded(check=RULES, error=error)
            )
            return failure
        case loaded:
            suites = loaded.value
    if suites.problems:
        verdict = yield from (
            context >> told(check=RULES, outcome=summarized(suites.problems))
        )
        return verdict
    match (
        yield from scan_reports(
            context, scans=scans, selected=selected
        ).merged()
    ):
        case Verdict() | Malformed() | Outcome() as error:
            failed = yield from (context >> scan_failed(error=error))
            return failed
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

    verdict = yield from (context >> ruled(check=RULES, judge=scan_outcome))
    return verdict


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
        scanned=amend(
            scanned, to(Scanned, rules=scanned.rules | policy.additional_rules)
        ),
        exceptions=exceptions,
    )
