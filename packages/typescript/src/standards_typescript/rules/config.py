from dataclasses import field
from enum import StrEnum, auto
from pathlib import PurePosixPath
from typing import Final, Literal, assert_never, final
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base.globs import Glob, InvalidGlob
from checks.base.schema import FrozenJsonValue, Schema
from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

type RuleSetting = JsonValue
type Severity = Literal["off", "allow", "warn", "error", "deny"]

SEVERITIES: Final[FrozenList[Severity]] = FrozenList((
    "off",
    "allow",
    "warn",
    "error",
    "deny",
))
NUMERIC_LEVELS: Final[FrozenOrderedDict[int, Severity]] = FrozenOrderedDict.of({
    0: "off",
    1: "warn",
    2: "deny",
})


def oxlint_rank(severity: Severity) -> int:
    match severity:
        case "off" | "allow":
            return 0
        case "warn":
            return 1
        case "error" | "deny":
            return 2
        case _:
            assert_never(severity)


@final
@record
class OxlintOverride:
    files: FrozenList[Glob | InvalidGlob] = FrozenList()
    rules: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )


@final
@record
class OxlintConfig:
    categories: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )
    rules: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )
    overrides: FrozenList[OxlintOverride] = FrozenList()
    options: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )
    ignore_patterns: FrozenList[str] = FrozenList()


class ConfigPurpose(StrEnum):
    CHECK = auto()
    AUDIT = auto()


class OxlintAnalysis(StrEnum):
    TYPE_AWARE = auto()
    SYNTAX = auto()


class OxlintInheritance(StrEnum):
    EXTENDS_STANDARD = auto()
    STANDALONE = auto()


@final
@record
class OxlintInspection:
    inheritance: OxlintInheritance
    project: FrozenList[OxlintConfig] = FrozenList()
    standard: FrozenList[OxlintConfig] = FrozenList()


def severity(value: JsonValue) -> Severity | None:
    match value:
        case bool():
            return None
        case int():
            return NUMERIC_LEVELS.get(value)
        case _:
            return next((level for level in SEVERITIES if level == value), None)


def rule_severity(value: RuleSetting) -> Severity | None:
    setting = (
        next(iter(value), None) if isinstance(value, list | tuple) else value
    )
    return severity(setting)


def unknown_severities(
    config: OxlintConfig,
    *,
    path: PurePosixPath,
) -> Iterator[Malformed]:
    yield from (
        unknown_severity(path, setting=f"categories.{name}", value=value)
        for name, value in config.categories.items()
        if severity(value) is None
    )
    rule_groups = (
        ("rules", config.rules),
        *(
            (f"overrides[{index}].rules", override.rules)
            for index, override in enumerate(config.overrides)
        ),
    )
    yield from (
        unknown_severity(path, setting=f"{group}.{rule}", value=setting)
        for group, rules in rule_groups
        for rule, setting in rules.items()
        if rule_severity(setting) is None
    )


def unknown_severity(
    path: PurePosixPath,
    *,
    setting: str,
    value: JsonValue,
) -> Malformed:
    return Malformed(
        message=f"{path}: {setting} has unknown Oxlint severity in {value!r}",
    )


def checked_severities[T](
    config: T,
    *,
    checked: Iterable[tuple[OxlintConfig, PurePosixPath]],
) -> Result[T, Malformed]:
    unknown = next(
        (
            found
            for each, path in checked
            for found in unknown_severities(each, path=path)
        ),
        None,
    )
    return Err(unknown) if unknown is not None else Ok(config)


OXLINT_INSPECTION: Final[Schema[OxlintInspection]] = Schema(
    name="OxlintInspection",
)
OXLINT_SETTINGS: Final[Schema[OxlintConfig]] = Schema(name="OxlintConfig")


def oxlint_inspection_of(
    document: Result[OxlintInspection, Malformed],
    *,
    path: PurePosixPath,
    standard_path: PurePosixPath,
) -> Result[OxlintInspection, Malformed]:
    def validate(
        inspection: OxlintInspection,
    ) -> Result[OxlintInspection, Malformed]:
        return checked_severities(
            inspection,
            checked=(
                *((config, standard_path) for config in inspection.standard),
                *((config, path) for config in inspection.project),
            ),
        )

    match document:
        case std.result.Ok(config):
            return validate(config)
        case failure:
            return std.result.Err(failure.error)


def oxlint_config_of(
    document: Result[OxlintConfig, Malformed],
    *,
    path: PurePosixPath,
) -> Result[OxlintConfig, Malformed]:
    def validate(config: OxlintConfig) -> Result[OxlintConfig, Malformed]:
        return checked_severities(config, checked=((config, path),))

    match document:
        case std.result.Ok(config):
            return validate(config)
        case failure:
            return std.result.Err(failure.error)


@final
@record
class TsConfig:
    compiler_options: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict[str, FrozenJsonValue],
    )
