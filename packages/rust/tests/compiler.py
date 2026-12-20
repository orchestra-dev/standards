from pathlib import Path
from tempfile import TemporaryDirectory
from typing import assert_never
lazy from collections.abc import Iterable

from checks.base.values import Outcome, Passed, Verdict
from checks.languages.judging import undecoded
from checks.plan.declaration import Context
from checks.runtime.process import SUBPROCESSES
from checks.runtime.runner import completed
from standards_testkit.shells import real
from std import runtime
from std.codec import as_type, json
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

from standards_rust.languages.resolved import (
    AnalysisMode,
    ReportFields,
    analysed,
    checked,
    evidence_text,
    failed,
    report,
    reported,
)
from standards_rust.rules.resolved import CHECK, Report
from tests.cases import LIBRARY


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
        verdict = (
            host_capabilities(given, libraries=("fixture",))
            if case.rule == "core-host-capability"
            else completed(checked(given))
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
    rows = yield from json.decode(text) >> as_type[FrozenList[ReportFields]]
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
    match runtime.run(
        analysed(context, mode=AnalysisMode.INVENTORY), core_limit=1
    ):
        case Err(error):
            return undecoded(context, check=CHECK, error=error)
        case Ok(Verdict() as verdict):
            return verdict
        case _:
            pass
    match inventory := runtime.run(inventory_libraries(context), core_limit=1):
        case Err(error):
            return undecoded(context, check=CHECK, error=error)
        case Ok(reports):
            names = FrozenOrderedSet(libraries)
            chosen = FrozenList(row for row in reports if row.package in names)
            missing = names - FrozenOrderedSet(row.package for row in chosen)
            if missing:
                return failed(
                    f"missing resolved core library evidence for {', '.join(missing)}"
                )
            return completed(
                reported(
                    context, reports=chosen, rules=("core-host-capability",)
                )
            )
        case _:
            assert_never(inventory)
