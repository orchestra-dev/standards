import re
from enum import StrEnum, auto
from json import dumps
from pathlib import PurePath, PurePosixPath
from typing import Final, final
from urllib.parse import quote
lazy from collections.abc import Iterable, Iterator
lazy from re import Match

import std.result
from checks.base.exceptions import ExceptionEntry, Exceptions
from checks.base.schema import EMPTY_MAPPING, FrozenJsonValue, Schema
from checks.base.values import Outcome, absolute
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.record import amend, field, record, to
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.package_json import PackageManifest

from standards_typescript.rules import layering
from standards_typescript.rules.catalog import oxlint_rule
from standards_typescript.rules.config import ConfigPurpose, OxlintAnalysis
from standards_typescript.rules.layering import Mapped

OXLINT_CONFIG: Final = "node_modules/.cache/standards/oxlint.config.mjs"

OXLINT_AUDIT: Final = "node_modules/.cache/standards/oxlint.audit.mjs"

OXLINT_AUDIT_IMPORTS: Final = (
    "node_modules/.cache/standards/oxlint.audit-imports.mjs"
)

OXLINT_IMPORTS: Final = "node_modules/.cache/standards/oxlint.imports.mjs"


TEMPLATE_SLOT: Final = re.compile(
    r'(?:"__([A-Z_]+?)__"|/\*__([A-Z_]+?)__\*/|__([A-Z_]+?)__)'
)


def render(template: str, *, slots: OrderedMapping[str, str]) -> str:
    def supplied(slot: Match[str]) -> str:
        name = next(group for group in slot.groups() if group is not None)
        return next(value for key, value in slots.items() if key == name)

    return TEMPLATE_SLOT.sub(supplied, template)


@final
@record
class OxlintTemplates:
    imports: str
    inspection: str
    layer: str
    active: str


@final
@record
class StrykerTemplates:
    config_import: str
    json_import: str
    profile: str
    wrapper: str


def oxlint_override(entry: ExceptionEntry) -> str:
    rule = oxlint_rule(entry.rule)
    if not rule:
        return ""
    files, key = dumps(FrozenList(str(entry.path))), dumps(rule)

    return f'\t\t{{ files: {files}, rules: {{ {key}: "off" }} }},\n'


def config_url(name: str, *, cwd: str) -> str:
    path = PurePosixPath(absolute(name, cwd=cwd))
    return dumps(file_url(path))


def file_url(path: PurePath) -> str:
    written = path.as_posix()
    if written.startswith("/"):
        return f"file://{quote(written)}"
    drive, colon, rest = written.partition(":")
    return f"file:///{drive}{colon}{quote(rest)}"


def oxlint_inspection(
    path: PurePath,
    *,
    shared: PurePosixPath,
    imports: str,
    template: str,
) -> Outcome:
    helper = file_url(shared.with_name("oxlint-inspection.config.mjs"))
    source = render(
        template,
        slots=FrozenOrderedDict.of({
            "IMPORTS": imports,
            "HELPER": dumps(helper),
            "PATH": dumps(path.as_posix()),
        }),
    )
    wrapper = f"{path}.mjs"
    return Outcome(
        lines=FrozenList(wrapper),
        writes=FrozenOrderedDict.of({wrapper: source}),
    )


def oxlint_layer_config(
    imports: str,
    *,
    layer_rules: str,
    exceptions: Exceptions,
    template: str,
) -> str:
    excepted = "".join(
        oxlint_override(entry)
        for entry in exceptions.entries
        if oxlint_rule(entry.rule) in layering.LAYER_LINT_RULES
    )
    return render(
        template,
        slots=FrozenOrderedDict.of({
            "IMPORTS": imports,
            "LAYER_RULES": layer_rules,
            "EXCEPTED": excepted,
        }),
    )


@final
@record
class OxlintSetup:
    config: str
    cwd: str
    standard: str = ""
    files: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    analysis: OxlintAnalysis = OxlintAnalysis.TYPE_AWARE

    def imports(self, template: str) -> str:
        config = config_url(self.config, cwd=self.cwd)
        standard = self.shared()
        shared = dumps(file_url(standard))
        return render(
            template,
            slots=FrozenOrderedDict.of({"CONFIG": config, "SHARED": shared}),
        )

    def shared(self) -> PurePosixPath:
        return PurePosixPath(
            absolute(self.standard or self.config, cwd=self.cwd)
        )


def oxlint_paths(setup: OxlintSetup) -> FrozenList[PurePosixPath]:
    return FrozenList(*layering.manifests(setup.files), *setup.files)


def oxlint_inspected(
    setup: OxlintSetup,
    *,
    inspection: PurePath,
    templates: OxlintTemplates,
) -> Outcome:
    return oxlint_inspection(
        inspection,
        shared=setup.shared(),
        imports=setup.imports(templates.imports),
        template=templates.inspection,
    )


@final
@record
class OxlintRead:
    texts: FrozenOrderedDict[PurePosixPath, str]
    manifests: FrozenOrderedDict[
        PurePosixPath, Result[PackageManifest, Malformed]
    ]


def oxlint_config(
    setup: OxlintSetup,
    *,
    read: OxlintRead,
    templates: OxlintTemplates,
    exceptions: Exceptions,
    purpose: ConfigPurpose = ConfigPurpose.CHECK,
) -> Result[Outcome, Malformed]:
    audit = purpose is ConfigPurpose.AUDIT
    texts = read.texts
    imports = setup.imports(templates.imports)
    options = (
        "\toptions: { ...standard.options, ...config.options,"
        + (
            " typeAware: false,"
            if setup.analysis is OxlintAnalysis.SYNTAX
            else ""
        )
        + ' reportUnusedDisableDirectives: "error" },\n'
    )
    applied = (
        amend(exceptions, to(Exceptions, entries=FrozenList()))
        if audit
        else exceptions
    )
    match found := layering.placed(setup.files, manifests=read.manifests):
        case Err(error):
            return Err(error)
        case _:
            placed = found.value
            if issues := FrozenList.of(layering.layer_issues(placed.unknown)):
                return Ok(Outcome(lines=issues, status=1))
    overrides = layering.shell_overrides(placed.placements) + "".join(
        oxlint_override(entry) for entry in applied.entries
    )
    source = render(
        templates.active,
        slots=FrozenOrderedDict.of({
            "IMPORTS": imports,
            "OPTIONS": options,
            "OVERRIDES": overrides,
        }),
    )
    layer = layering.import_overrides(
        placed.placements,
        exceptions=applied,
        texts=texts,
    ) + layering.ui_overrides(placed.placements)
    layered = (
        FrozenOrderedDict.of({
            (OXLINT_AUDIT_IMPORTS if audit else OXLINT_IMPORTS): (
                oxlint_layer_config(
                    imports,
                    layer_rules=layer,
                    template=templates.layer,
                    exceptions=applied,
                )
            ),
        })
        if layer
        else EMPTY_MAPPING
    )
    configs = FrozenOrderedDict.of({
        OXLINT_AUDIT if audit else OXLINT_CONFIG: source,
        **layered,
    })
    return Ok(Outcome(lines=FrozenList.of(configs), writes=configs))


class MutationLocation(StrEnum):
    SANDBOX = auto()
    IN_PLACE = auto()


@final
@record
class StrykerFields:
    mutate: FrozenList[str] = FrozenList()
    vitest: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )
    location: MutationLocation = MutationLocation.SANDBOX


@final
@record
class StrykerConfig:
    fields: StrykerFields
    mutate: FrozenList[str]
    vitest: FrozenOrderedDict[str, FrozenJsonValue]


type LayerMaps = FrozenOrderedDict[
    PurePath, Result[FrozenList[Mapped], Malformed]
]

STRYKER_SETTINGS: Final = PurePosixPath("stryker.config.json")

STRYKER_FIELDS: Final[Schema[StrykerFields]] = Schema(name="StrykerFields")


def stryker_config_of(
    document: Result[StrykerFields, Malformed] | None,
    *,
    path: PurePath = STRYKER_SETTINGS,
) -> Result[StrykerConfig, Malformed]:
    match document:
        case None:
            return Ok(fields_config(StrykerFields()))
        case Err(error):
            failure = error.at(path.as_posix())
            return Err(failure)
        case _:
            return Ok(fields_config(document.value))


def fields_config(fields: StrykerFields) -> StrykerConfig:
    return StrykerConfig(
        fields=fields,
        mutate=FrozenList.of(fields.mutate),
        vitest=fields.vitest,
    )


@std.result.do
def mutation_exclusions(
    layer_maps: OrderedMapping[PurePath, Result[FrozenList[Mapped], Malformed]],
) -> std.result.Steps[FrozenList[str], Malformed]:
    outer = collected(
        FrozenList.of(
            layering.outer_files(source, path=path)
            for path, source in layer_maps.items()
        ),
    )

    def exclusions(groups: Iterable[Iterable[str]]) -> Iterator[str]:
        return (f"!{file}" for files in groups for file in files)

    groups = yield from outer
    return FrozenList[str].of(exclusions(groups))


STRYKER_JS_CONFIG: Final = "node_modules/.cache/standards/stryker.config.mjs"

TEXT_MUTATORS: Final = FrozenList("StringLiteral")

ENFORCED: Final = ", " + ", ".join((
    "inPlace: false",
    "allowEmpty: true",
    "thresholds: { ...config?.thresholds, break: null }",
    (
        "mutator: { ...config?.mutator, excludedMutations:"
        f" [...(config?.mutator?.excludedMutations ?? []), ...{dumps(TEXT_MUTATORS)}] }}"
    ),
))


def stryker_report(report: str) -> str:
    reporters = "config?.reporters ?? schema.properties.reporters.default"
    return ", " + ", ".join((
        f'reporters: [...new Set([...({reporters}), "json"])]',
        f"jsonReporter: {{ fileName: {dumps(report)} }}",
    ))


def stryker_source(
    setup: StrykerSetup,
    *,
    excluded: Iterable[str],
    report: str,
    templates: StrykerTemplates,
) -> str:
    json_config = setup.config.suffix == ".json"
    config = config_url(setup.config.as_posix(), cwd=setup.cwd)
    binding = templates.json_import if json_config else templates.config_import
    config_import = render(
        binding, slots=FrozenOrderedDict.of({"CONFIG": config})
    )
    options = (
        (f"configFile: {dumps(setup.vitest)}",)
        if setup.vitest and (json_config or setup.profiled_vitest)
        else ()
    )
    vitest_options = f"{{ ...config.vitest, {', '.join(options)} }}"
    vitest = (
        f', ...(config?.testRunner === "vitest" ? {{ vitest: {vitest_options} }} : {{}})'
        if options
        else ""
    )
    cwd = dumps(setup.cwd)
    expected = dumps(setup.profiled_vitest)
    message = (
        "The shared fast-check profile requires the Vitest config selected"
        " from the project root. Move your Vitest config to a standard"
        " filename at the project root and remove Stryker vitest.configFile."
    )
    profile = (
        render(
            templates.profile,
            slots=FrozenOrderedDict.of({
                "CWD": cwd,
                "EXPECTED": expected,
                "MESSAGE": dumps(message),
            }),
        )
        if setup.profiled_vitest
        else ""
    )
    return render(
        templates.wrapper,
        slots=FrozenOrderedDict.of({
            "CONFIG_IMPORT": config_import,
            "PROFILE": profile,
            "BASE": dumps(FrozenList.of(setup.mutate))
            if setup.mutate
            else "mutate",
            "EXCLUDED": dumps(excluded),
            "VITEST": vitest,
            "ENFORCED": ENFORCED,
            "REPORTED": stryker_report(report),
        }),
    )


def stryker_wrapper(
    setup: StrykerSetup,
    *,
    excluded: Iterable[str],
    report: str,
    templates: StrykerTemplates,
) -> Outcome:
    source = stryker_source(
        setup, excluded=excluded, report=report, templates=templates
    )
    return Outcome(
        lines=FrozenList(STRYKER_JS_CONFIG),
        writes=FrozenOrderedDict.of({STRYKER_JS_CONFIG: source}),
    )


@final
@record
class StrykerSetup:
    config: PurePath
    vitest: str
    cwd: str
    profiled_vitest: str = ""
    layer_maps: LayerMaps = field(
        default_factory=FrozenOrderedDict[
            PurePath,
            "Result[FrozenList[Mapped], Malformed]",
        ],
    )
    mutate: FrozenList[str] = FrozenList()


@std.result.do
def stryker_config(
    setup: StrykerSetup,
    *,
    report: str,
    templates: StrykerTemplates,
) -> std.result.Steps[Outcome, Malformed]:
    def wrapped(excluded: Iterable[str]) -> Outcome:
        return stryker_wrapper(
            setup, excluded=excluded, report=report, templates=templates
        )

    ignored = yield from mutation_exclusions(setup.layer_maps)
    return wrapped(ignored)
