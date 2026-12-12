from dataclasses import field, replace
from json import dumps
from pathlib import PurePosixPath
from typing import Final, Literal, final
from urllib.parse import quote
lazy from collections.abc import Mapping, Sequence

from checks.base.exceptions import MUTATION, ExceptionEntry, Exceptions
from checks.base.schema import EMPTY_MAPPING, Schema
from checks.base.values import Outcome, absolute
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import JsonValue, Malformed
lazy from checks.base.package_json import Manifests

from standards_typescript.rules import layering
from standards_typescript.rules.catalog import oxlint_rule
from standards_typescript.rules.layering import Mapped

OXLINT_CONFIG: Final = "node_modules/.cache/standards/oxlint.config.mjs"

OXLINT_AUDIT: Final = "node_modules/.cache/standards/oxlint.audit.mjs"

OXLINT_AUDIT_IMPORTS: Final = (
    "node_modules/.cache/standards/oxlint.audit-imports.mjs"
)

OXLINT_IMPORTS: Final = "node_modules/.cache/standards/oxlint.imports.mjs"


def oxlint_override(entry: ExceptionEntry) -> str:
    rule = oxlint_rule(entry.rule)
    if not rule:
        return ""
    files, key = dumps(FrozenList((str(entry.path),))), dumps(rule)

    return f'\t\t{{ files: {files}, rules: {{ {key}: "off" }} }},\n'


def file_url(path: str) -> str:
    if path.startswith("/"):
        return f"file://{quote(path)}"
    drive, colon, rest = path.partition(":")
    return f"file:///{drive}{colon}{quote(rest)}"


def oxlint_inspection(path: str, *, shared: str, imports: str) -> Outcome:
    folder, _, _ = shared.rpartition("/")
    helper = file_url(f"{folder}/oxlint-inspection.config.mjs")
    source = (
        f"{imports}import {{ inspectConfig }} from {dumps(helper)};\n\n"
        f"inspectConfig({dumps(path)}, config, standard);\n"
        "export default config;\n"
    )
    wrapper = f"{path}.mjs"
    return Outcome(
        lines=FrozenList((wrapper,)),
        writes=FrozenOrderedDict({wrapper: source}),
    )


def oxlint_layer_config(
    imports: str, *, layer_rules: str, exceptions: Exceptions
) -> str:
    excepted = "".join(
        oxlint_override(entry)
        for entry in exceptions.entries
        if oxlint_rule(entry.rule) in layering.LAYER_LINT_RULES
    )
    return (
        f"{imports}\n"
        "export default {\n"
        '\tcategories: { correctness: "off" },\n'
        "\tignorePatterns: config.ignorePatterns,\n"
        "\toptions: { respectEslintDisableDirectives: "
        "config.options?.respectEslintDisableDirectives "
        "?? standard.options?.respectEslintDisableDirectives },\n"
        f"\toverrides: [\n{layer_rules}{excepted}\t],\n"
        "};\n"
    )


@final
@record
class OxlintSetup:
    config: str
    cwd: str
    standard: str = ""
    files: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    untyped: bool = False

    def scripts(self) -> FrozenList[str]:
        return FrozenList(file.as_posix() for file in self.files)

    def imports(self) -> str:
        config = dumps(file_url(absolute(self.config, cwd=self.cwd)))
        shared = dumps(file_url(self.shared()))
        return f"import config from {config};\nimport standard from {shared};\n"

    def shared(self) -> str:
        return absolute(self.standard or self.config, cwd=self.cwd)


def oxlint_paths(setup: OxlintSetup) -> FrozenList[str]:
    scripts = setup.scripts()
    return FrozenList((*layering.manifests(scripts), *scripts))


def oxlint_inspected(setup: OxlintSetup, *, inspection: str) -> Outcome:
    return oxlint_inspection(
        inspection, shared=setup.shared(), imports=setup.imports()
    )


@final
@record
class OxlintRead:
    texts: Mapping[str, str]
    manifests: Manifests


def oxlint_config(
    setup: OxlintSetup,
    *,
    read: OxlintRead,
    exceptions: Exceptions,
    audit: bool = False,
) -> Result[Outcome, Malformed]:
    texts = read.texts
    imports = setup.imports()
    options = (
        "\toptions: { ...standard.options, ...config.options,"
        + (" typeAware: false," if setup.untyped else "")
        + ' reportUnusedDisableDirectives: "error" },\n'
    )
    applied = replace(exceptions, entries=FrozenList()) if audit else exceptions
    found = layering.placed(setup.scripts(), manifests=read.manifests)
    if isinstance(found, Err):
        return Err(found.error)
    placed = found.value
    if issues := layering.layer_issues(placed.unknown):
        return Ok(Outcome(lines=issues, status=1))
    overrides = layering.shell_overrides(placed.placements) + "".join(
        oxlint_override(entry) for entry in applied.entries
    )
    source = (
        f"{imports}\n"
        "export default {\n"
        "\t...config,\n"
        f"{options}"
        f"\toverrides: [\n\t\t...(config.overrides ?? []),\n{overrides}\t],\n"
        "};\n"
    )
    layer = layering.import_overrides(
        placed.placements, exceptions=applied, texts=texts
    ) + layering.ui_overrides(placed.placements)
    layered = (
        FrozenOrderedDict({
            (OXLINT_AUDIT_IMPORTS if audit else OXLINT_IMPORTS): (
                oxlint_layer_config(
                    imports, layer_rules=layer, exceptions=applied
                )
            )
        })
        if layer
        else EMPTY_MAPPING
    )
    configs = FrozenOrderedDict({
        OXLINT_AUDIT if audit else OXLINT_CONFIG: source,
        **layered,
    })
    return Ok(Outcome(lines=FrozenList(configs), writes=configs))


@final
@record
class StrykerFields:
    mutate: Sequence[str] = ()
    vitest: Mapping[str, JsonValue] = field(
        default_factory=FrozenOrderedDict[str, JsonValue]
    )
    in_place: bool = False


@final
@record
class StrykerConfig:
    fields: StrykerFields
    mutate: FrozenList[str]
    vitest: Mapping[str, JsonValue]


type LayerMaps = Mapping[str, Result[Sequence[Mapped], Malformed]]

STRYKER_FIELDS: Final[Schema[StrykerFields]] = Schema(name="StrykerFields")


def stryker_config_of(
    document: Result[StrykerFields, Malformed] | None,
    *,
    path: str = "stryker.config.json",
) -> Result[StrykerConfig, Malformed]:
    match document:
        case None:
            return Ok(fields_config(StrykerFields()))
        case Err(error):
            return Err(error.at(path))
        case _:
            return Ok(fields_config(document.value))


def fields_config(fields: StrykerFields) -> StrykerConfig:
    return StrykerConfig(
        fields=fields, mutate=FrozenList(fields.mutate), vitest=fields.vitest
    )


def mutation_exclusions(
    exceptions: Exceptions, *, layer_maps: LayerMaps, audit: bool
) -> Result[FrozenList[str], Malformed]:
    outer = collected(
        FrozenList(
            layering.outer_files(source, path=path)
            for path, source in layer_maps.items()
        )
    )
    if isinstance(outer, Err):
        return Err(outer.error)
    excepted = () if audit else exceptions.paths(MUTATION)
    return Ok(
        FrozenList(
            f"!{glob}"
            for glob in (
                *excepted,
                *(file for files in outer.value for file in files),
            )
        )
    )


STRYKER_JS_CONFIG: Final = "node_modules/.cache/standards/stryker.config.mjs"

STRYKER_AUDIT_CONFIG: Final = "node_modules/.cache/standards/stryker.audit.mjs"

TEXT_MUTATORS: Final = FrozenList(("StringLiteral",))

ENFORCED: Final = ", " + ", ".join((
    "inPlace: false",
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


def stryker_audit(report: str) -> str:
    return ", " + ", ".join((
        'reporters: ["json", "standards-mutation-scope"]',
        'appendPlugins: [...(config?.appendPlugins ?? []), "./node_modules/.cache/standards/stryker-scope.config.mjs"]',
        f"jsonReporter: {{ fileName: {dumps(report)} }}",
    ))


def stryker_wrapper(
    setup: StrykerSetup,
    *,
    excluded: Sequence[str],
    report: tuple[Literal["audit", "report"], str],
) -> Outcome:
    json_config = setup.config.endswith(".json")
    config = dumps(file_url(absolute(setup.config, cwd=setup.cwd)))
    import_attributes = ' with { type: "json" }' if json_config else ""
    configured = (
        (f"configFile: {dumps(setup.vitest)}",)
        if json_config and setup.vitest
        else ()
    )
    partial = ("related: false",) if setup.skipped else ()
    options = (*configured, *partial)
    vitest_options = f"{{ ...config.vitest, {', '.join(options)} }}"
    vitest = (
        f', ...(config?.testRunner === "vitest" ? {{ vitest: {vitest_options} }} : {{}})'
        if options
        else ""
    )
    kind, report_path = report
    audit = (
        stryker_audit(report_path)
        if kind == "audit"
        else stryker_report(report_path)
    )
    written = STRYKER_AUDIT_CONFIG if kind == "audit" else STRYKER_JS_CONFIG
    source = (
        f"import config from {config}{import_attributes};\n"
        'import schema from "../../@stryker-mutator/core/schema/stryker-schema.json"'
        ' with { type: "json" };\n'
        "const configured = config?.mutate;\n"
        "const mutate = configured === undefined ? schema.properties.mutate.default : configured;\n"
        'export default (config === null || typeof config === "object") && Array.isArray(mutate)\n'
        f"  ? {{ ...config, mutate: [...mutate, ...{dumps(excluded)}]{vitest}{ENFORCED}{audit} }}\n"
        "  : config;\n"
    )
    return Outcome(
        lines=FrozenList((written,)),
        writes=FrozenOrderedDict({written: source}),
    )


@final
@record
class StrykerSetup:
    config: str
    vitest: str
    cwd: str
    layer_maps: LayerMaps = field(
        default_factory=FrozenOrderedDict[
            str, "Result[Sequence[Mapped], Malformed]"
        ]
    )
    skipped: Sequence[str] = ()


def stryker_config(
    setup: StrykerSetup,
    *,
    report: tuple[Literal["audit", "report"], str],
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    kind, _ = report
    excluded = mutation_exclusions(
        exceptions, layer_maps=setup.layer_maps, audit=kind == "audit"
    )
    if isinstance(excluded, Err):
        return Err(excluded.error)
    return Ok(
        stryker_wrapper(
            setup,
            excluded=(*excluded.value, *(f"!{path}" for path in setup.skipped)),
            report=report,
        )
    )
