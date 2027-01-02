from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterable

from checks.base.globs import parse_glob
from checks.base.schema import EMPTY_MAPPING, FrozenJsonValue
from checks.runtime import schemas
from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.runtime.schemas import Decode

from standards_typescript.rules.config import (
    OxlintAnalysis,
    OxlintConfig,
    OxlintInheritance,
    OxlintInspection,
    OxlintOverride,
    TsConfig,
)
from standards_typescript.rules.knip import (
    KnipFields,
    WorkspaceFields,
    patterns,
)
from standards_typescript.rules.staleness import LintRule
from standards_typescript.rules.tool_config import (
    MutationLocation,
    StrykerFields,
)

EMPTY_SETTINGS: Final = FrozenOrderedDict[str, FrozenJsonValue]()


class OverrideDocument(TypedDict, total=False, extra_items=JsonValue):
    files: FrozenList[str]
    rules: FrozenOrderedDict[str, FrozenJsonValue]


class OxlintDocument(TypedDict, total=False, extra_items=JsonValue):
    categories: FrozenOrderedDict[str, FrozenJsonValue]
    rules: FrozenOrderedDict[str, FrozenJsonValue]
    overrides: FrozenList[OverrideDocument]
    options: FrozenOrderedDict[str, FrozenJsonValue]
    ignorePatterns: FrozenList[str]


class InspectionDocument(TypedDict, extra_items=JsonValue):
    extendsStandard: bool
    project: NotRequired[FrozenList[OxlintDocument]]
    standard: NotRequired[FrozenList[OxlintDocument]]


def oxlint_override(document: OverrideDocument) -> OxlintOverride:
    return OxlintOverride(
        files=FrozenList.of(
            parse_glob(pattern) for pattern in document.get("files", ())
        ),
        rules=document.get("rules", EMPTY_SETTINGS),
    )


def oxlint_config(document: OxlintDocument) -> OxlintConfig:
    return OxlintConfig(
        categories=document.get("categories", EMPTY_SETTINGS),
        rules=document.get("rules", EMPTY_SETTINGS),
        overrides=FrozenList.of(
            (
                oxlint_override(override)
                for override in document.get("overrides", ())
            ),
        ),
        options=document.get("options", EMPTY_SETTINGS),
        ignore_patterns=FrozenList.of(document.get("ignorePatterns", ())),
    )


def oxlint_inspection(document: InspectionDocument) -> OxlintInspection:
    return OxlintInspection(
        inheritance=(
            OxlintInheritance.EXTENDS_STANDARD
            if document.get("extendsStandard")
            else OxlintInheritance.STANDALONE
        ),
        project=FrozenList.of(
            oxlint_config(config) for config in document.get("project", ())
        ),
        standard=FrozenList.of(
            oxlint_config(config) for config in document.get("standard", ())
        ),
    )


class WorkspaceDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | FrozenList[str]


class KnipDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | FrozenList[str]
    workspaces: FrozenOrderedDict[str, WorkspaceDocument]
    ignore: str | FrozenList[str]
    ignoreFiles: str | FrozenList[str]


def workspace_fields(document: WorkspaceDocument) -> WorkspaceFields:
    return WorkspaceFields(entry=patterns(document.get("entry", ())))


def knip_fields(document: KnipDocument) -> KnipFields:
    ignored = patterns(document.get("ignoreFiles", ()))
    return KnipFields(
        entry=patterns(document.get("entry", ())),
        workspaces=FrozenOrderedDict.of_pairs(
            (name, workspace_fields(workspace))
            for name, workspace in document.get(
                "workspaces",
                EMPTY_MAPPING,
            ).items()
        ),
        ignore=patterns(document.get("ignore", ())),
        ignore_files=FrozenList.of(
            map(parse_glob, ignored),
        ),
    )


class StrykerDocument(TypedDict, total=False, extra_items=JsonValue):
    mutate: FrozenList[str]
    vitest: FrozenOrderedDict[str, FrozenJsonValue]
    inPlace: bool


def stryker_fields(document: StrykerDocument) -> StrykerFields:
    return StrykerFields(
        mutate=FrozenList.of(document.get("mutate", ())),
        vitest=document.get("vitest", EMPTY_SETTINGS),
        location=(
            MutationLocation.IN_PLACE
            if document.get("inPlace", False)
            else MutationLocation.SANDBOX
        ),
    )


class TsConfigDocument(TypedDict, total=False, extra_items=JsonValue):
    compilerOptions: FrozenOrderedDict[str, FrozenJsonValue]


def ts_config(document: TsConfigDocument) -> TsConfig:
    return TsConfig(
        compiler_options=document.get("compilerOptions", EMPTY_SETTINGS),
    )


class RuleDocument(TypedDict, extra_items=JsonValue):
    scope: str
    value: str
    type_aware: bool


def lint_rule(document: RuleDocument) -> LintRule:
    return LintRule(
        plugin=document.get("scope"),
        value=document.get("value"),
        analysis=(
            OxlintAnalysis.TYPE_AWARE
            if document.get("type_aware")
            else OxlintAnalysis.SYNTAX
        ),
    )


def lint_rules(documents: Iterable[RuleDocument]) -> FrozenList[LintRule]:
    return FrozenList.of(map(lint_rule, documents))


decode_knip: Final[Decode[KnipFields]] = schemas.payload(
    "data",
    payload=KnipDocument,
    into=knip_fields,
)
decode_oxlint: Final[Decode[OxlintConfig]] = schemas.payload(
    "json",
    payload=OxlintDocument,
    into=oxlint_config,
)
decode_inspection: Final[Decode[OxlintInspection]] = schemas.payload(
    "json",
    payload=InspectionDocument,
    into=oxlint_inspection,
)
decode_stryker: Final[Decode[StrykerFields]] = schemas.payload(
    "json",
    payload=StrykerDocument,
    into=stryker_fields,
)
decode_tsconfig: Final[Decode[TsConfig]] = schemas.payload(
    "json",
    payload=TsConfigDocument,
    into=ts_config,
)
decode_lint_rules: Final[Decode[FrozenList[LintRule]]] = schemas.payload(
    "json",
    payload=list[RuleDocument],
    into=lint_rules,
)
