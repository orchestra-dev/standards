import re
from itertools import chain
from json import dumps
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base.globs import Glob, InvalidGlob
from checks.base.items import UNNAMED
from checks.base.schema import FrozenJsonValue, Records, Schema, Wanted, decoded
from checks.base.values import Outcome, text
from checks.rules.repository.drift import (
    Configuration,
    Snapshot,
    drift,
    extra,
    intensity,
    missing,
    recorded,
    refusal,
)
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions, Issue

from standards_typescript.rules import knip
from standards_typescript.rules.catalog import TYPESCRIPT_RULES
from standards_typescript.rules.config import (
    OXLINT_INSPECTION,
    OXLINT_SETTINGS,
    OxlintConfig,
    OxlintInheritance,
    OxlintInspection,
    RuleSetting,
    Severity,
    TsConfig,
    oxlint_config_of,
    oxlint_inspection_of,
    oxlint_rank,
    rule_severity,
)
from standards_typescript.rules.config_data import json_table
from standards_typescript.rules.jsonc import json_source
from standards_typescript.rules.knip import config_of, config_wanted, refusals
from standards_typescript.rules.tool_config import (
    STRYKER_FIELDS,
    MutationLocation,
    StrykerConfig,
    stryker_config_of,
)

VITEST_MODE_RUNS: Final = re.compile(r"\b(\w+):\s*\{[^{}]*?\bruns:\s*(\d+)")

VITEST_CONFIGS_IN_ORDER_READ: Final = FrozenList((
    "vitest.config.ts",
    "vite.config.ts",
))

PNPM_WORKSPACE: Final = "pnpm-workspace.yaml"

TYPESCRIPT_FILES: Final = FrozenList((
    "oxlint.config.ts",
    "tsconfig.json",
    "stryker.config.json",
    "knip.json",
    "knip.jsonc",
    "vitest.config.ts",
    "vite.config.ts",
))

PRINTED_PLUGIN_NAMES: Final = FrozenOrderedDict.of({
    "jsx_a11y": "jsx-a11y",
    "react_perf": "react-perf",
})

REACT_HOOKS_RULES: Final = FrozenOrderedSet((
    "rules-of-hooks",
    "exhaustive-deps",
))

RESTRICTED: Final = FrozenList((
    "no-restricted-globals",
    "no-restricted-imports",
))

STANDARD_OXLINT: Final = "#standards/oxlint"


def printed(configured: str) -> str:
    plugin, slash, name = configured.rpartition("/")
    if not slash:
        return f"eslint/{configured}"
    if plugin == "react" and name in REACT_HOOKS_RULES:
        return f"react-hooks/{name}"
    return f"{PRINTED_PLUGIN_NAMES.get(plugin, plugin)}/{name}"


def by_printed(
    rules: OrderedMapping[str, FrozenJsonValue],
) -> OrderedMapping[str, FrozenJsonValue]:
    return FrozenOrderedDict(
        (printed(rule), value) for rule, value in rules.items()
    )


def severity_of(value: RuleSetting | None) -> Severity:
    return rule_severity(value) or "off"


def weaker(
    path: PurePosixPath,
    *,
    key: str,
    standard: OrderedMapping[str, FrozenJsonValue],
    project: OrderedMapping[str, FrozenJsonValue],
) -> Iterator[Issue]:
    for name, value in standard.items():
        wanted, actual = severity_of(value), severity_of(project.get(name))
        if oxlint_rank(actual) >= oxlint_rank(wanted):
            continue
        label = f"{key}.{name}"
        yield drift(
            path,
            key=label,
            problem=f"{label} is `{actual}`, weaker than `{wanted}`",
            fix=f"set it to `{wanted}`",
        )


def option_names(option: JsonValue) -> Iterator[str]:
    match option:
        case str(name):
            yield name
        case _:
            fields = json_table(option)
            match fields.get("name"):
                case str(name):
                    yield name
                case _:
                    pass
            match fields.get("paths"):
                case list() | tuple() as paths:
                    yield from (
                        name for path in paths for name in option_names(path)
                    )
                case _:
                    return


def restricted(value: RuleSetting | None) -> OrderedSequence[str]:
    options = value[1:] if isinstance(value, list | tuple) else FrozenList()
    return FrozenList(
        name for option in options for name in option_names(option)
    )


@final
@record
class OxlintOverride:
    files: FrozenList[Glob]
    rule: str
    setting: Severity

    def scope(self) -> str:
        return ",".join(map(str, self.files))


def oxlint_overrides(config: OxlintConfig) -> OrderedSet[OxlintOverride]:
    return FrozenOrderedSet(
        OxlintOverride(
            files=FrozenList(
                glob for glob in override.files if isinstance(glob, Glob)
            ),
            rule=rule,
            setting=severity_of(value),
        )
        for override in config.overrides
        for rule, value in override.rules.items()
    )


def invalid_globs(
    path: PurePosixPath,
    *,
    config: OxlintConfig,
) -> Iterator[Issue]:
    yield from (
        refusal(
            path,
            problem=(
                f"overrides[{index}].files has `{glob.text}`, which {glob.reason}"
            ),
            fix="write it as a relative glob",
        )
        for index, override in enumerate(config.overrides)
        for glob in override.files
        if isinstance(glob, InvalidGlob)
    )


def oxlint_drift(
    standard: OxlintConfig,
    *,
    project: OxlintConfig,
) -> Iterator[Issue]:
    path = PurePosixPath(OXLINT)
    yield from invalid_globs(path, config=project)
    yield from weaker(
        path,
        key="categories",
        standard=standard.categories,
        project=project.categories,
    )
    wanted, actual = standard.rules, project.rules
    yield from weaker(
        path,
        key="rules",
        standard=by_printed(wanted),
        project=by_printed(actual),
    )
    for rule in RESTRICTED:
        yield from missing(
            path,
            key=f"rules.{printed(rule)}",
            standard=restricted(wanted.get(rule)),
            project=restricted(actual.get(rule)),
        )
    standard_overrides = oxlint_overrides(standard)
    yield from (
        drift(
            path,
            key=f"overrides.{found.scope()}.{printed(found.rule)}",
            problem=(
                f"override for {found.scope()} sets {printed(found.rule)} to"
                f" `{found.setting}`"
            ),
            fix=f"remove {printed(found.rule)} from that override",
        )
        for found in oxlint_overrides(project)
        if found not in standard_overrides
        and oxlint_rank(found.setting)
        < oxlint_rank(severity_of(wanted.get(found.rule)))
    )
    options = project.options
    yield from (
        drift(
            path,
            key=f"options.{name}",
            problem=(
                f"options.{name} is `{dumps(options.get(name))}`, not `{dumps(value)}`"
            ),
            fix=f"set it to `{dumps(value)}`",
        )
        for name, value in standard.options.items()
        if options.get(name) != value
    )
    yield from extra(
        path,
        key="ignorePatterns",
        project=project.ignore_patterns,
        standard=standard.ignore_patterns,
    )


def oxlint_inspection_drift(
    path: PurePosixPath,
    *,
    inspected: OxlintInspection,
) -> Iterator[Issue]:
    if inspected.inheritance is OxlintInheritance.STANDALONE:
        yield drift(
            path,
            key="extends",
            problem=f"{path} doesn't extend the standard's",
            fix=f"import it from `{STANDARD_OXLINT}` and list it in `extends`",
        )


def typescript_oxlint_drift(
    snapshot: Snapshot,
) -> Result[FrozenList[Issue], Malformed]:
    path = PurePosixPath(OXLINT)
    if path.as_posix() not in snapshot.project:
        return Ok(FrozenList())
    standard_path = PurePosixPath(CONFIG) / path
    inspection = snapshot.resolved.get(f"{path}#inspection")
    match inspected := (
        oxlint_inspection_of(
            decoded(
                snapshot.records,
                schema=OXLINT_INSPECTION,
                source=inspection,
            ),
            path=path,
            standard_path=standard_path,
        )
        if inspection
        else None
    ):
        case Err(error):
            return Err(error)
        case _:
            extends = FrozenList(
                oxlint_inspection_drift(path, inspected=inspected.value)
                if inspected is not None
                else (),
            )
    match snapshot.resolved.get(path.as_posix()):
        case None:
            return Ok(extends)
        case resolved:
            settings = oxlint_settings_drift(
                snapshot,
                path=path,
                standard_path=standard_path,
                resolved=resolved,
            )
            match settings:
                case Err():
                    return settings
                case _:
                    return Ok(extends + settings.value)


def oxlint_settings_drift(
    snapshot: Snapshot,
    *,
    path: PurePosixPath,
    standard_path: PurePosixPath,
    resolved: str,
) -> Result[FrozenList[Issue], Malformed]:
    standard = snapshot.resolved.get(standard_path.as_posix())
    wanted = (
        oxlint_config_of(
            decoded(snapshot.records, schema=OXLINT_SETTINGS, source=standard),
            path=standard_path,
        )
        if standard is not None
        else Ok(OxlintConfig())
    )
    project = oxlint_config_of(
        decoded(snapshot.records, schema=OXLINT_SETTINGS, source=resolved),
        path=path,
    )
    match wanted & project:
        case Ok((wanted_config, project_config)):
            return Ok(
                FrozenList(oxlint_drift(wanted_config, project=project_config)),
            )
        case failed:
            return Err(failed.error)


def vitest_runs(source: str) -> OrderedMapping[str, int]:
    return FrozenOrderedDict(
        (match.group(1), int(match.group(2)))
        for match in VITEST_MODE_RUNS.finditer(source)
    )


def stryker_drift(
    standard: StrykerConfig,
    *,
    project: StrykerConfig,
) -> Iterator[Issue]:
    yield from extra(
        PurePosixPath("stryker.config.json"),
        key="mutate",
        project=FrozenList(
            glob for glob in project.mutate if glob.startswith("!")
        ),
        standard=standard.mutate,
    )
    if project.fields.location is MutationLocation.IN_PLACE:
        yield refusal(
            PurePosixPath("stryker.config.json"),
            problem=(
                "inPlace is true, so Stryker writes its mutants over the"
                " part's sources in the worktree"
            ),
            fix="remove inPlace, so Stryker mutates a copy in its sandbox",
        )


TSCONFIG: Final[Schema[TsConfig]] = Schema(name="TsConfig")

OXLINT: Final = "oxlint.config.ts"

CONFIG: Final = "config"

TSCONFIG_BASE: Final = f"{CONFIG}/tsconfig.base.json"

STRYKER: Final = "stryker.config.json"

STRYKER_STANDARD: Final = f"{CONFIG}/{STRYKER}"


def tsconfig_text(source: str | None) -> str | None:
    return json_source(source) if source is not None else None


@std.result.do
def compiler_options(
    source: str | None,
    *,
    records: Records,
) -> std.result.Steps[OrderedMapping[str, FrozenJsonValue], Malformed]:
    if source is None:
        return FrozenOrderedDict[str, FrozenJsonValue]()

    def options(config: TsConfig) -> OrderedMapping[str, FrozenJsonValue]:
        return config.compiler_options

    config = yield from decoded(
        records, schema=TSCONFIG, source=json_source(source)
    )
    return options(config)


def knip_sources(snapshot: Snapshot) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict(
        (path, text)
        for path in knip.FILES
        if (text := snapshot.project.get(path.as_posix())) is not None
    )


def typescript_wanted(snapshot: Snapshot) -> Iterator[Wanted]:
    sources = FrozenList[tuple[Schema[object], str | None]]((
        (OXLINT_INSPECTION, snapshot.resolved.get(f"{OXLINT}#inspection")),
        (OXLINT_SETTINGS, snapshot.resolved.get(OXLINT)),
        (OXLINT_SETTINGS, snapshot.resolved.get(f"{CONFIG}/{OXLINT}")),
        (TSCONFIG, tsconfig_text(snapshot.project.get("tsconfig.json"))),
        (TSCONFIG, tsconfig_text(snapshot.standards.get(TSCONFIG_BASE))),
        (STRYKER_FIELDS, snapshot.project.get(STRYKER)),
        (STRYKER_FIELDS, snapshot.standards.get(STRYKER_STANDARD)),
    ))
    configured = config_wanted(knip_sources(snapshot), records=snapshot.records)
    return chain(
        (
            Wanted(schema=schema, text=source)
            for schema, source in sources
            if source is not None
        ),
        configured,
    )


def tsconfig_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    compiler = "compilerOptions"
    found = compiler_options(
        snapshot.project.get("tsconfig.json"),
        records=snapshot.records,
    )
    match found:
        case Err(error):
            return Err(error)
        case _:
            standard = compiler_options(
                snapshot.standards.get(TSCONFIG_BASE),
                records=snapshot.records,
            )
    match standard:
        case Err(error):
            return Err(error)
        case _:
            options, base = found.value, standard.value
    switches = FrozenOrderedSet((
        "strict",
        *(key for key, value in base.items() if isinstance(value, bool)),
    ))
    mistyped = next(
        (
            switch
            for switch in switches
            if switch in options and not isinstance(options.get(switch), bool)
        ),
        None,
    )
    if mistyped is not None:
        message = f"tsconfig.json: {compiler}.{mistyped} must be a boolean"
        return Err(Malformed(message=message))
    turned_off = FrozenList(
        name
        for name, value in base.items()
        if value is True and options.get(name) is False
    )
    switched_off = (
        FrozenList(("strict", *turned_off))
        if options.get("strict") is False and "strict" not in turned_off
        else turned_off
    )
    return Ok(
        FrozenList(
            drift(
                PurePosixPath("tsconfig.json"),
                key=f"{compiler}.{name}",
                problem=f"{compiler}.{name} is false",
                fix="set it to true",
            )
            for name in switched_off
        ),
    )


def dead_code_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    match found_config := config_of(
        knip_sources(snapshot), records=snapshot.records
    ):
        case Err(error):
            return Err(error)
        case _:
            configured = found_config.value
    refused = FrozenList(
        refusal(
            configured.path,
            problem=(
                f"{found.where} {found.problem} `{found.pattern}`,"
                " which takes files out of the dead-code checks"
            ),
            fix=(
                f"{found.fix}, or, if they must stay out, an `unused`"
                " exception for them with its reason"
            ),
        )
        for found in refusals(
            configured.table, files=FrozenList(map(str, snapshot.files))
        )
    )
    pnpm = FrozenList(
        (
            refusal(
                PurePosixPath(PNPM_WORKSPACE),
                problem=(
                    "declares pnpm workspaces, which knip reads in place of"
                    " package.json's, though the standard is npm-only"
                ),
                fix="remove it, and list the workspaces in package.json",
            ),
        )
        if PurePosixPath(PNPM_WORKSPACE) in snapshot.files
        else (),
    )
    return Ok(refused + pnpm)


def stryker_config_drift(
    snapshot: Snapshot,
) -> Result[FrozenList[Issue], Malformed]:
    if STRYKER not in snapshot.project:
        return Ok(FrozenList())
    standard = stryker_config_of(
        recorded(
            snapshot,
            schema=STRYKER_FIELDS,
            source=snapshot.standards.get(STRYKER_STANDARD),
        ),
    )
    match standard:
        case Err(error):
            return Err(error)
        case _:
            project = stryker_config_of(
                recorded(
                    snapshot,
                    schema=STRYKER_FIELDS,
                    source=snapshot.project.get(STRYKER),
                ),
            )
    match project:
        case Err(error):
            return Err(error)
        case _:
            return Ok(
                FrozenList(stryker_drift(standard.value, project=project.value))
            )


def vitest_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    folder = f"{CONFIG}/"
    vitest = next(
        (
            path
            for path in VITEST_CONFIGS_IN_ORDER_READ
            if path in snapshot.project
        ),
        None,
    )

    if vitest is None:
        return Ok(FrozenList())
    return Ok(
        FrozenList(
            intensity(
                PurePosixPath(vitest),
                key="arbitrary",
                setting="runs",
                standard=vitest_runs(
                    text(snapshot.standards, path=f"{folder}vitest.config.ts"),
                ),
                project=vitest_runs(text(snapshot.project, path=vitest)),
            ),
        ),
    )


TYPESCRIPT_DRIFTS: Final = (
    typescript_oxlint_drift,
    tsconfig_drift,
    stryker_config_drift,
    vitest_drift,
    dead_code_drift,
)


@std.result.do
def typescript_drift(
    snapshot: Snapshot,
) -> std.result.Steps[FrozenList[Issue], Malformed]:
    def issues(parts: Iterable[Iterable[Issue]]) -> Iterator[Issue]:
        return (issue for part in parts for issue in part)

    sections = yield from collected(
        part(snapshot) for part in TYPESCRIPT_DRIFTS
    )
    return FrozenList[Issue](issues(sections))


TYPESCRIPT: Final = Configuration(
    extensions=FrozenList((
        ".ts",
        ".tsx",
        ".mts",
        ".cts",
        ".js",
        ".jsx",
        ".mjs",
    )),
    project=TYPESCRIPT_FILES,
    standards=FrozenList((
        f"{CONFIG}/oxlint.config.ts",
        TSCONFIG_BASE,
        STRYKER_STANDARD,
        f"{CONFIG}/vitest.config.ts",
    )),
    rules=TYPESCRIPT_RULES,
    rule_folders=FrozenList((f"{CONFIG}/rules/rules",)),
)


def oxlint_validate(
    inspection: Result[OxlintInspection, Malformed],
    *,
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    path = PurePosixPath(OXLINT)
    match inspected := oxlint_inspection_of(
        inspection,
        path=path,
        standard_path=PurePosixPath(CONFIG) / path,
    ):
        case Err(error):
            return Err(error)
        case _:
            lines = FrozenList(
                f"{issue.location}: {issue.message}"
                for issue in oxlint_inspection_drift(
                    path, inspected=inspected.value
                )
                if not exceptions.covers(
                    issue.rule, path=PurePosixPath(issue.location), item=UNNAMED
                )
            )
    return Ok(Outcome(lines=lines, status=int(bool(lines))))
