from typing import Final, assert_never
lazy from collections.abc import Iterator

from checks.base.exceptions import Issue
from checks.base.schema import Wanted, decoded
from checks.base.values import text
from checks.rules.repository.drift import (
    Configuration,
    Snapshot,
    drift,
    hidden_settings,
    missing,
    refusal,
)
from std.collections import FrozenList, ReadableMapping
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.comments import Source

from standards_rust.rules.catalog import RUST_RULES
from standards_rust.rules.clippy import CLIPPY, ClippyConfig
from standards_rust.rules.config import (
    CARGO_CONFIG,
    CARGO_MANIFEST,
    MUTANTS_CONFIG,
    NEXTEST_CONFIG,
    cargo_lints,
    nextest_retries,
    proptest_cases,
)
from standards_rust.rules.determinism import test_input_issues
from standards_rust.rules.policy import source_issues, test_module_issues
from standards_rust.rules.syntax import assertion_issues, type_issues
lazy from standards_rust.rules.config import CargoLints, LintLevel, LintSetting

ALLOW_RANK: Final = 0
DENY_RANK: Final = 2
PROPTEST_CASES: Final = 16

RUST_FILES: Final = FrozenList((
    "Cargo.toml",
    "clippy.toml",
    ".clippy.toml",
    ".cargo/mutants.toml",
    ".cargo/config.toml",
    ".cargo/config",
    ".config/nextest.toml",
))


def rank(level: LintLevel) -> int:
    match level:
        case "allow":
            return ALLOW_RANK
        case "warn" | "expect":
            return 1
        case "deny":
            return DENY_RANK
        case "forbid":
            return 3
        case _:
            assert_never(level)


def overridden(
    lints: ReadableMapping[str, LintSetting], *, value: LintSetting
) -> bool:
    return any(
        rank(other.level) > ALLOW_RANK and other.priority > value.priority
        for other in lints.values()
    )


def rust_lint_problem(
    key: str,
    *,
    value: LintSetting,
    setting: LintSetting | None,
    actual: ReadableMapping[str, LintSetting],
) -> Iterator[Issue]:
    needed = rank(value.level)
    current = rank(setting.level) if setting is not None else None
    if needed == ALLOW_RANK and (
        setting is None
        or current != needed
        or overridden(actual, value=setting)
    ):
        yield drift(
            "Cargo.toml",
            key=key,
            problem=f"{key} is stricter than the standard's `allow`",
            fix="set it to `allow`, at a priority no lower than any stricter entry",
        )
    elif current is None or current < needed:
        yield drift(
            "Cargo.toml",
            key=key,
            problem=f"{key} is weaker than `{value.level}`",
            fix=f"set it to `{value.level}`",
        )


def rust_lint_drift(
    standard: CargoLints,
    *,
    project: CargoLints,
) -> Iterator[Issue]:
    for group, wanted, actual in (
        ("rust", standard.rust, project.rust),
        ("clippy", standard.clippy, project.clippy),
    ):
        key = f"lints.{group}"
        for name, value in wanted.items():
            yield from rust_lint_problem(
                f"{key}.{name}",
                value=value,
                setting=actual.get(name),
                actual=actual,
            )
        yield from (
            drift(
                "Cargo.toml",
                key=f"{key}.{name}",
                problem=f"{key}.{name} relaxes a lint",
                fix="remove it",
            )
            for name, value in actual.items()
            if name not in wanted and rank(value.level) < DENY_RANK
        )


def clippy_drift(
    standard: ClippyConfig,
    *,
    project: ClippyConfig,
) -> Iterator[Issue]:
    for key, wanted, actual in (
        (
            "disallowed-types",
            standard.disallowed_types,
            project.disallowed_types,
        ),
        (
            "disallowed-methods",
            standard.disallowed_methods,
            project.disallowed_methods,
        ),
        (
            "disallowed-macros",
            standard.disallowed_macros,
            project.disallowed_macros,
        ),
    ):
        yield from missing(
            "clippy.toml",
            key=key,
            standard=FrozenList(str(entry.path) for entry in wanted),
            project=FrozenList(str(entry.path) for entry in actual),
        )


CONFIG: Final = "packages/rust/config"
CARGO_FRAGMENT: Final = f"{CONFIG}/Cargo.fragment.toml"
CLIPPY_STANDARD: Final = f"{CONFIG}/clippy.toml"
MUTANTS: Final = ".cargo/mutants.toml"
NEXTEST: Final = ".config/nextest.toml"
CARGO_SETTINGS: Final = ".cargo/config.toml"
LEGACY_CARGO_SETTINGS: Final = ".cargo/config"


def project_clippy(snapshot: Snapshot) -> str | None:
    return snapshot.project.get(
        "clippy.toml",
        snapshot.project.get(".clippy.toml"),
    )


def cargo_settings_file(snapshot: Snapshot) -> str:
    if LEGACY_CARGO_SETTINGS in snapshot.project:
        return LEGACY_CARGO_SETTINGS
    return CARGO_SETTINGS


def rust_wanted(snapshot: Snapshot) -> Iterator[Wanted]:
    clippy = project_clippy(snapshot)
    return iter((
        Wanted(
            schema=CARGO_MANIFEST,
            text=snapshot.standards.get(CARGO_FRAGMENT) or "",
        ),
        Wanted(
            schema=CARGO_MANIFEST,
            text=snapshot.project.get("Cargo.toml") or "",
        ),
        Wanted(
            schema=CLIPPY,
            text=snapshot.standards.get(CLIPPY_STANDARD) or "",
        ),
        *((Wanted(schema=CLIPPY, text=clippy),) if clippy is not None else ()),
        Wanted(
            schema=MUTANTS_CONFIG,
            text=text(snapshot.project, path=MUTANTS),
        ),
        Wanted(schema=NEXTEST_CONFIG, text=snapshot.project.get(NEXTEST) or ""),
        Wanted(
            schema=CARGO_CONFIG,
            text=snapshot.project.get(cargo_settings_file(snapshot)) or "",
        ),
    ))


def lint_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    fragment = decoded(
        snapshot.records,
        schema=CARGO_MANIFEST,
        source=snapshot.standards.get(CARGO_FRAGMENT) or "",
    )
    if isinstance(fragment, Err):
        return Err(fragment.error)
    manifest = decoded(
        snapshot.records,
        schema=CARGO_MANIFEST,
        source=snapshot.project.get("Cargo.toml") or "",
    )
    if isinstance(manifest, Err):
        return Err(manifest.error)
    lints = cargo_lints(manifest.value)
    return Ok(
        FrozenList(
            rust_lint_drift(cargo_lints(fragment.value), project=lints)
            if lints.declares()
            else (),
        ),
    )


def clippy_drifts(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    standard = decoded(
        snapshot.records,
        schema=CLIPPY,
        source=snapshot.standards.get(CLIPPY_STANDARD) or "",
    )
    if isinstance(standard, Err):
        return Err(standard.error)
    clippy = project_clippy(snapshot)
    if clippy is None:
        return Ok(FrozenList())
    project = decoded(snapshot.records, schema=CLIPPY, source=clippy)
    if isinstance(project, Err):
        return Err(project.error)
    return Ok(FrozenList(clippy_drift(standard.value, project=project.value)))


def mutants_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    mutants = decoded(
        snapshot.records,
        schema=MUTANTS_CONFIG,
        source=text(snapshot.project, path=MUTANTS),
    )
    if isinstance(mutants, Err):
        return Err(mutants.error)
    return Ok(
        FrozenList(
            hidden_settings(
                MUTANTS,
                prefix="mutants",
                settings=FrozenList((
                    ("exclude_globs", mutants.value.exclude_globs),
                    ("exclude_re", mutants.value.exclude_re),
                    ("examine_globs", mutants.value.examine_globs),
                    ("examine_re", mutants.value.examine_re),
                )),
            ),
        ),
    )


def nextest_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    nextest = decoded(
        snapshot.records,
        schema=NEXTEST_CONFIG,
        source=snapshot.project.get(NEXTEST) or "",
    )
    if isinstance(nextest, Err):
        return Err(nextest.error)
    if not nextest_retries(nextest.value):
        return Ok(FrozenList())
    return Ok(
        FrozenList((
            Issue(
                location=NEXTEST,
                message=(
                    "retries hide failing tests; fix: remove them and make each"
                    " test deterministic, or, if one can't be, a `flaky`"
                    " exception naming it with its reason"
                ),
                rule="drift:nextest.retries",
            ),
        )),
    )


def proptest_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    file = cargo_settings_file(snapshot)
    settings = decoded(
        snapshot.records,
        schema=CARGO_CONFIG,
        source=snapshot.project.get(file) or "",
    )
    if isinstance(settings, Err):
        return Err(settings.error)
    if settings.value.forced_proptest_settings:
        return Ok(
            FrozenList(
                drift(
                    file,
                    key=f"env.{key}.force",
                    problem="Cargo overrides the shared proptest profile",
                    fix="remove force = true",
                )
                for key in settings.value.forced_proptest_settings
            )
        )
    match proptest_cases(settings.value):
        case Ok(int() as cases) if cases < PROPTEST_CASES:
            return Ok(
                FrozenList((
                    drift(
                        file,
                        key="env.PROPTEST_CASES",
                        problem=f"PROPTEST_CASES is below {PROPTEST_CASES}",
                        fix=f"set it to at least {PROPTEST_CASES}",
                    ),
                )),
            )
        case Err(uncounted):
            return Ok(
                FrozenList((
                    refusal(
                        file,
                        problem=uncounted.message,
                        fix=f"set it to a whole number of at least {PROPTEST_CASES}",
                    ),
                )),
            )
        case _:
            return Ok(FrozenList())


RUST_DRIFTS: Final = (
    lint_drift,
    clippy_drifts,
    mutants_drift,
    nextest_drift,
    proptest_drift,
)


def rust_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    found = collected(part(snapshot) for part in RUST_DRIFTS)
    if isinstance(found, Err):
        return Err(found.error)
    return Ok(FrozenList(issue for issues in found.value for issue in issues))


def rust_sources(
    snapshot: Snapshot,
    *,
    parsed: ReadableMapping[str, Source],
) -> Iterator[Issue]:
    standard = decoded(
        snapshot.records,
        schema=CLIPPY,
        source=snapshot.standards.get(CLIPPY_STANDARD) or "",
    )
    if isinstance(standard, Err):
        return
    bans = standard.value
    yield from source_issues(parsed)
    yield from type_issues(parsed, bans=bans.disallowed_types)
    yield from assertion_issues(parsed)
    yield from test_input_issues(parsed)
    yield from test_module_issues(parsed)


RUST: Final = Configuration(
    extensions=FrozenList((".rs",)),
    project=RUST_FILES,
    standards=FrozenList((CARGO_FRAGMENT, CLIPPY_STANDARD)),
    rules=RUST_RULES,
    rule_folders=FrozenList((
        f"{CONFIG}/rules/rules",
        f"{CONFIG}/rules-core/rules",
    )),
)
