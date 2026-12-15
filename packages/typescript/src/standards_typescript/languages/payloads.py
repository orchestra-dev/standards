from collections.abc import Mapping, Sequence
from typing import Final, NotRequired, TypedDict

from checks.base.globs import parse_glob
from checks.base.schema import EMPTY_MAPPING
from checks.runtime import schemas
from std.collections import FrozenList, FrozenOrderedDict
from std.schema import JsonValue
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


class OverrideDocument(TypedDict, total=False, extra_items=JsonValue):
    files: Sequence[str]
    rules: Mapping[str, JsonValue]


class OxlintDocument(TypedDict, total=False, extra_items=JsonValue):
    categories: Mapping[str, JsonValue]
    rules: Mapping[str, JsonValue]
    overrides: Sequence[OverrideDocument]
    options: Mapping[str, JsonValue]
    ignorePatterns: Sequence[str]


class InspectionDocument(TypedDict, extra_items=JsonValue):
    extendsStandard: bool
    project: NotRequired[Sequence[OxlintDocument]]
    standard: NotRequired[Sequence[OxlintDocument]]


def oxlint_override(document: OverrideDocument) -> OxlintOverride:
    return OxlintOverride(
        files=FrozenList(map(parse_glob, document.get("files", ()))),
        rules=document.get("rules", EMPTY_MAPPING),
    )


def oxlint_config(document: OxlintDocument) -> OxlintConfig:
    return OxlintConfig(
        categories=document.get("categories", EMPTY_MAPPING),
        rules=document.get("rules", EMPTY_MAPPING),
        overrides=FrozenList(
            map(oxlint_override, document.get("overrides", ())),
        ),
        options=document.get("options", EMPTY_MAPPING),
        ignore_patterns=FrozenList(document.get("ignorePatterns", ())),
    )


def oxlint_inspection(document: InspectionDocument) -> OxlintInspection:
    return OxlintInspection(
        inheritance=(
            OxlintInheritance.EXTENDS_STANDARD
            if document.get("extendsStandard")
            else OxlintInheritance.STANDALONE
        ),
        project=FrozenList(map(oxlint_config, document.get("project", ()))),
        standard=FrozenList(map(oxlint_config, document.get("standard", ()))),
    )


class WorkspaceDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | Sequence[str]


class KnipDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | Sequence[str]
    workspaces: Mapping[str, WorkspaceDocument]
    ignore: str | Sequence[str]
    ignoreFiles: str | Sequence[str]


def workspace_fields(document: WorkspaceDocument) -> WorkspaceFields:
    return WorkspaceFields(entry=patterns(document.get("entry", ())))


def knip_fields(document: KnipDocument) -> KnipFields:
    return KnipFields(
        entry=patterns(document.get("entry", ())),
        workspaces=FrozenOrderedDict(
            (name, workspace_fields(workspace))
            for name, workspace in document.get(
                "workspaces",
                EMPTY_MAPPING,
            ).items()
        ),
        ignore=patterns(document.get("ignore", ())),
        ignore_files=FrozenList(
            map(parse_glob, patterns(document.get("ignoreFiles", ()))),
        ),
    )


class StrykerDocument(TypedDict, total=False, extra_items=JsonValue):
    mutate: Sequence[str]
    vitest: Mapping[str, JsonValue]
    inPlace: bool


def stryker_fields(document: StrykerDocument) -> StrykerFields:
    return StrykerFields(
        mutate=FrozenList(document.get("mutate", ())),
        vitest=document.get("vitest", EMPTY_MAPPING),
        location=(
            MutationLocation.IN_PLACE
            if document.get("inPlace", False)
            else MutationLocation.SANDBOX
        ),
    )


class TsConfigDocument(TypedDict, total=False, extra_items=JsonValue):
    compilerOptions: Mapping[str, JsonValue]


def ts_config(document: TsConfigDocument) -> TsConfig:
    return TsConfig(
        compiler_options=document.get("compilerOptions", EMPTY_MAPPING),
    )


class RuleDocument(TypedDict, extra_items=JsonValue):
    scope: str
    value: str
    type_aware: bool


def lint_rules(documents: Sequence[RuleDocument]) -> FrozenList[LintRule]:
    return FrozenList(
        LintRule(
            plugin=document.get("scope"),
            value=document.get("value"),
            analysis=(
                OxlintAnalysis.TYPE_AWARE
                if document.get("type_aware")
                else OxlintAnalysis.SYNTAX
            ),
        )
        for document in documents
    )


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
