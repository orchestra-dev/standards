from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterable

from checks.base.globs import parse_glob
from checks.base.schema import EMPTY_MAPPING
from checks.runtime import schemas
from std.collections import FrozenList, FrozenOrderedDict
from std.schema import JsonValue
lazy from checks.runtime.schemas import Decode

from standards_typescript.rules.config import (
    OxlintConfig,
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
from standards_typescript.rules.tool_config import StrykerFields


class OverrideDocument(TypedDict, total=False, extra_items=JsonValue):
    files: list[str]
    rules: dict[str, JsonValue]


class OxlintDocument(TypedDict, total=False, extra_items=JsonValue):
    categories: dict[str, JsonValue]
    rules: dict[str, JsonValue]
    overrides: list[OverrideDocument]
    options: dict[str, JsonValue]
    ignorePatterns: list[str]


class InspectionDocument(TypedDict, extra_items=JsonValue):
    extendsStandard: bool
    project: NotRequired[list[OxlintDocument]]
    standard: NotRequired[list[OxlintDocument]]


def oxlint_override(document: OverrideDocument) -> OxlintOverride:
    return OxlintOverride(
        files=FrozenList(map(parse_glob, document.get("files", ()))),
        rules=FrozenOrderedDict.of(document.get("rules", EMPTY_MAPPING)),
    )


def oxlint_config(document: OxlintDocument) -> OxlintConfig:
    return OxlintConfig(
        categories=FrozenOrderedDict.of(
            document.get("categories", EMPTY_MAPPING)
        ),
        rules=FrozenOrderedDict.of(document.get("rules", EMPTY_MAPPING)),
        overrides=FrozenList(
            map(oxlint_override, document.get("overrides", ())),
        ),
        options=FrozenOrderedDict.of(document.get("options", EMPTY_MAPPING)),
        ignore_patterns=FrozenList(document.get("ignorePatterns", ())),
    )


def oxlint_inspection(document: InspectionDocument) -> OxlintInspection:
    return OxlintInspection(
        extends_standard=document.get("extendsStandard"),
        project=FrozenList(map(oxlint_config, document.get("project", ()))),
        standard=FrozenList(map(oxlint_config, document.get("standard", ()))),
    )


class WorkspaceDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | list[str]


class KnipDocument(TypedDict, total=False, extra_items=JsonValue):
    entry: str | list[str]
    workspaces: dict[str, WorkspaceDocument]
    ignore: str | list[str]
    ignoreFiles: str | list[str]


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
    mutate: list[str]
    vitest: dict[str, JsonValue]
    inPlace: bool


def stryker_fields(document: StrykerDocument) -> StrykerFields:
    return StrykerFields(
        mutate=FrozenList(document.get("mutate", ())),
        vitest=FrozenOrderedDict.of(document.get("vitest", EMPTY_MAPPING)),
        in_place=document.get("inPlace", False),
    )


class TsConfigDocument(TypedDict, total=False, extra_items=JsonValue):
    compilerOptions: dict[str, JsonValue]


def ts_config(document: TsConfigDocument) -> TsConfig:
    return TsConfig(
        compiler_options=FrozenOrderedDict.of(
            document.get("compilerOptions", EMPTY_MAPPING)
        ),
    )


class RuleDocument(TypedDict, extra_items=JsonValue):
    scope: str
    value: str
    type_aware: bool


def lint_rules(documents: Iterable[RuleDocument]) -> FrozenList[LintRule]:
    return FrozenList(
        LintRule(
            plugin=document.get("scope"),
            value=document.get("value"),
            type_aware=document.get("type_aware"),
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
