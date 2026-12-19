from enum import Enum
from json import dumps
from pathlib import PurePosixPath
from typing import Final, Literal, final
lazy from collections.abc import Iterator

from checks.base.exceptions import FLAKY
from checks.base.globs import Glob, InvalidGlob
from checks.base.schema import Schema
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions

from standards_rust.rules.cargo import StandardsMetadata

type LintLevel = Literal["allow", "warn", "expect", "deny", "forbid"]


@final
@record
class LintSetting:
    level: LintLevel
    priority: int = 0


type Lints = FrozenOrderedDict[str, LintSetting]


class CargoInheritance(Enum):
    LOCAL = "local"
    WORKSPACE = "workspace"


class PublishPolicy(Enum):
    UNRESTRICTED = "unrestricted"
    DISABLED = "disabled"


class BuildScript(Enum):
    DEFAULT = "default"
    DISABLED = "disabled"


class TargetDiscovery(Enum):
    AUTOMATIC = "automatic"
    EXPLICIT = "explicit"


class RetryDeclaration(Enum):
    ABSENT = "absent"
    PRESENT = "present"


@final
@record
class CargoLints:
    rust: Lints = FrozenOrderedDict()
    clippy: Lints = FrozenOrderedDict()
    inheritance: CargoInheritance = CargoInheritance.LOCAL

    def declares(self) -> bool:
        return bool(self.rust or self.clippy)


NO_LINTS: Final = CargoLints()


@final
@record
class LocalDependency:
    path: PurePosixPath | None = None


@final
@record
class WorkspaceDependency:
    path: PurePosixPath | None = None


type Dependency = LocalDependency | WorkspaceDependency


type Dependencies = FrozenOrderedDict[str, Dependency]


@final
@record
class FromWorkspace: ...


type Publish = PublishPolicy | FrozenList[str]


@final
@record
class OrdinaryTarget:
    name: str | None = None
    path: PurePosixPath | None = None
    crate_types: FrozenList[str] = FrozenList()


@final
@record
class ProcMacroTarget:
    name: str | None = None
    path: PurePosixPath | None = None
    crate_types: FrozenList[str] = FrozenList()


type CargoTarget = OrdinaryTarget | ProcMacroTarget


@final
@record
class CargoPackageTable:
    name: str | None = None
    publish: Publish | FromWorkspace = PublishPolicy.UNRESTRICTED
    build: BuildScript | PurePosixPath | None = None
    automatic: FrozenOrderedDict[str, TargetDiscovery] = FrozenOrderedDict()
    standards: StandardsMetadata | None = None


@final
@record
class CargoWorkspace:
    lints: CargoLints | None = None
    members: FrozenList[str] = FrozenList()
    dependencies: Dependencies = FrozenOrderedDict()
    publish: Publish = PublishPolicy.UNRESTRICTED


@final
@record
class CargoManifest:
    lints: CargoLints | None = None
    workspace: CargoWorkspace | None = None
    package: CargoPackageTable | None = None
    lib: CargoTarget | None = None
    targets: FrozenOrderedDict[str, FrozenList[CargoTarget]] = (
        FrozenOrderedDict()
    )
    dependencies: FrozenList[Dependencies] = FrozenList()


@final
@record
class CargoConfig:
    proptest_cases: str | int | None = None
    forced_proptest_settings: FrozenList[str] = FrozenList()


@final
@record
class MutantsConfig:
    exclude_globs: FrozenList[Glob | InvalidGlob] = FrozenList()
    exclude_re: FrozenList[str] = FrozenList()
    examine_globs: FrozenList[Glob | InvalidGlob] = FrozenList()
    examine_re: FrozenList[str] = FrozenList()


@final
@record
class NextestProfile:
    retries: RetryDeclaration = RetryDeclaration.ABSENT
    overrides: FrozenList[RetryDeclaration] = FrozenList()


@final
@record
class NextestConfig:
    retries: RetryDeclaration = RetryDeclaration.ABSENT
    profiles: FrozenList[NextestProfile] = FrozenList()


CARGO_MANIFEST: Final[Schema[CargoManifest]] = Schema(name="CargoManifest")
CARGO_CONFIG: Final[Schema[CargoConfig]] = Schema(name="CargoConfig")
NEXTEST_CONFIG: Final[Schema[NextestConfig]] = Schema(name="NextestConfig")
MUTANTS_CONFIG: Final[Schema[MutantsConfig]] = Schema(name="MutantsConfig")


def cargo_lints(manifest: CargoManifest) -> CargoLints:
    package = manifest.lints
    if (
        package is not None
        and package.declares()
        and package.inheritance is CargoInheritance.LOCAL
    ):
        return package
    workspace = manifest.workspace
    shared = workspace.lints if workspace is not None else None
    return shared if shared is not None else NO_LINTS


UNCOUNTED: Final = Malformed(
    message="env.PROPTEST_CASES must be a non-negative integer",
)


def proptest_cases(config: CargoConfig) -> Result[int | None, Malformed]:
    match config.proptest_cases:
        case None:
            return Ok(None)
        case int() as cases if cases >= 0:
            return Ok(cases)
        case str() as cases if cases.isdecimal():
            return Ok(int(cases))
        case _:
            return Err(UNCOUNTED)


def nextest_retries(config: NextestConfig) -> bool:
    return config.retries is RetryDeclaration.PRESENT or any(
        profile.retries is RetryDeclaration.PRESENT
        or RetryDeclaration.PRESENT in profile.overrides
        for profile in config.profiles
    )


def nextest_config(exceptions: Exceptions, *, junit: str) -> str:
    overrides = (
        line
        for glob in exceptions.paths(FLAKY)
        for line in (
            "[[profile.default.overrides]]",
            f"filter = {dumps(f'test(#{glob})')}",
            "retries = 1",
        )
    )
    return "".join(
        f"{line}\n"
        for line in (
            *overrides,
            "[profile.default.junit]",
            f"path = {dumps(junit)}",
        )
    )


BANS: Final = FrozenList((
    "-D",
    "clippy::disallowed_types",
    "-D",
    "clippy::disallowed_methods",
    "-D",
    "clippy::disallowed_macros",
))
FLAGS: Final = FrozenOrderedDict.of({
    "allow": "-A",
    "warn": "-W",
    "deny": "-D",
    "forbid": "-F",
})
OPTION_MATCH_ADVICE: Final = ("option_if_let_else", "map_unwrap_or")


def match_advice(
    project: CargoLints, *, standard: CargoLints
) -> Result[FrozenList[str], Malformed]:
    conflicting = FrozenList(
        name
        for name in OPTION_MATCH_ADVICE
        if any(
            (setting := policy.clippy.get(name)) is not None
            and setting.level != "allow"
            for policy in (project, standard)
        )
    )
    if conflicting:
        named = ", ".join(f"clippy::{name}" for name in conflicting)
        change = ", ".join(f'{name} = "allow"' for name in conflicting)
        return Err(
            Malformed(
                message=(
                    f"{named} recommends Option::map_or, which the shared "
                    f"disallowed-methods setting bans. Set {change} in the Clippy lint table."
                )
            )
        )
    return Ok(
        FrozenList(
            flag
            for name in OPTION_MATCH_ADVICE
            if name in standard.clippy
            for flag in ("-A", f"clippy::{name}")
        )
    )


def declares_lints(manifest: CargoManifest) -> bool:
    workspace = manifest.workspace
    return manifest.lints is not None or (
        workspace is not None and workspace.lints is not None
    )


def lint_flags(section: Lints, *, prefix: str) -> Iterator[str]:
    for name, setting in section.items():
        match FLAGS.get(setting.level):
            case None:
                continue
            case flag:
                yield from (flag, f"{prefix}{name}")


def fragment_lints(fragment: CargoManifest) -> FrozenList[str]:
    lints = fragment.lints if fragment.lints is not None else NO_LINTS
    return FrozenList((
        *lint_flags(lints.rust, prefix=""),
        *lint_flags(lints.clippy, prefix="clippy::"),
    ))
