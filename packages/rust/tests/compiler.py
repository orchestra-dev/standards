from atexit import register
from functools import cache
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import assert_never
lazy from collections.abc import Iterable

from checks.base.values import Failed, Finding, Outcome, Passed, Verdict
from checks.languages.judging import undecoded
from checks.plan.declaration import Context
from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import (
    AnalysisMode,
    ReportFields,
    analysed,
    compile_driver,
    evidence_text,
    failed,
    report,
)
from standards_rust.rules.resolved import (
    CHECK,
    RULES,
    Report,
    described,
    findings,
)
from standards_testkit.shells import real
from std import runtime
from std.codec import Json
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Steps, collected, do
from std.result import Err, Ok
from std.schema import Malformed
lazy from standards_testkit.catalogued import Case

from tests.cases import LIBRARY


@cache
def fixture_driver() -> Path:
    directory = TemporaryDirectory(prefix="standards-rust-driver-")
    _ = register(directory.cleanup)
    root = Path(directory.name)
    project = root / "project"
    project.mkdir()
    given = real(project, tools=SUBPROCESSES)
    binary = root / "standards-rust-driver"
    failure = completed(compile_driver(given, binary=binary))
    assert failure is None, failure
    return binary


def judged(
    context: Context,
    *,
    reports: Iterable[Report],
    rules: Iterable[str] = RULES,
) -> Verdict:
    project = PurePosixPath(context.project.absolute())
    active = FrozenOrderedSet.of(rules)
    found = FrozenList.of(
        Finding(
            rule=row.rule,
            message=described(row),
            path=row.site.path.relative_to(project),
            line=row.site.line,
        )
        for row in findings(reports, project=project)
        if row.rule in active
    )
    return Verdict(status=Failed() if found else Passed(), findings=found)


def compiler_check(
    context: Context,
    *,
    prebuilt: Path | None = None,
) -> Verdict:
    work = analysed(context, prebuilt=prebuilt)
    match work > runtime.run(core_limit=1):
        case Err(error):
            return completed(context >> undecoded(check=CHECK, error=error))
        case Ok(found):
            return (
                found
                if isinstance(found, Verdict)
                else judged(context, reports=found)
            )


def compiled(case: Case, project: OrderedMapping[str, str]) -> Outcome:
    with TemporaryDirectory(prefix="standards-rust-case-") as folder:
        root = Path(folder) / "project"
        source = root / LIBRARY
        source.parent.mkdir(parents=True)
        _ = (root / "Cargo.toml").write_text(
            """\
[package]
name = "fixture"
version = "0.1.0"
edition = "2024"
[lib]
path = "core/src/lib.rs"
"""
        )
        text = project.get(LIBRARY)
        assert text is not None
        _ = source.write_text(text)
        given = real(root, tools=SUBPROCESSES)
        driver = fixture_driver()
        verdict = (
            host_capabilities(given, libraries=("fixture",))
            if case.rule == "core-host-capability"
            else compiler_check(given, prebuilt=driver)
        )
        return Outcome(
            status=int(not isinstance(verdict.status, Passed)),
            findings=verdict.findings,
        )


@do
def inventory_libraries(
    context: Context,
) -> Steps[OrderedSequence[Report], Malformed]:
    text = yield from evidence_text(context.logs / "inventory.json")
    rows = yield from Json(FrozenList[ReportFields]).parse(text)
    reports = yield from collected(
        (
            report(row, project=context.project)
            for row in rows
            if row.get("artifact") == "library"
            and row.get("profile") == "build"
        ),
        at_once=1,
    )
    return reports


def host_capabilities(context: Context, *, libraries: Iterable[str]) -> Verdict:
    work = analysed(
        context, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver()
    )
    match work > runtime.run(core_limit=1):
        case Err(error):
            return completed(context >> undecoded(check=CHECK, error=error))
        case Ok(Verdict() as verdict):
            return verdict
        case _:
            pass
    match inventory := (
        inventory_libraries(context) > runtime.run(core_limit=1)
    ):
        case Err(error):
            return completed(context >> undecoded(check=CHECK, error=error))
        case Ok(reports):
            names = FrozenOrderedSet.of(libraries)
            chosen = FrozenList.of(
                row for row in reports if row.package in names
            )
            missing = names - FrozenOrderedSet.of(row.package for row in chosen)
            if missing:
                return failed(
                    f"missing resolved core library evidence for {', '.join(missing)}"
                )
            return judged(
                context, reports=chosen, rules=("core-host-capability",)
            )
        case _:
            assert_never(inventory)
