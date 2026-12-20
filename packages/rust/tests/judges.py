from functools import partial
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Final, assert_never
lazy from collections.abc import Callable, Iterable

from checks.base import ast_grep
from checks.base.values import Outcome, Passed, Verdict
from checks.languages.judging import undecoded
from checks.plan.declaration import Context
from checks.rules.repository.policy import Policy
from checks.runtime import schemas
from checks.runtime.process import SUBPROCESSES
from checks.runtime.runner import completed
from standards_testkit.helpers import excepted, ok, posix_paths
from standards_testkit.shells import real
from std import runtime
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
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
from standards_rust.rules import core_crates, scip, unused_public
from standards_rust.rules.cargo import package_roots
from standards_rust.rules.drift import RUST
from standards_rust.rules.public_items import public_wanted, read_public
from standards_rust.rules.resolved import CHECK, Report
from standards_rust.rules.sources import RUST_CODE
from standards_rust.rules.tool_output import clippy_findings
from standards_rust.rules.verdicts import RunCompletion, nextest_verdict
from tests.cases import (
    DIAGNOSTICS,
    INDEX,
    JUNIT,
    LIBRARY,
    LINT,
    METADATA_JSON,
    RESOLVED,
    ROOT,
    RUSTDOC,
    SCAN,
)
from tests.texts import (
    api_run,
    compiler_messages,
    core_run,
    nextest_run,
    policy_run,
    read_metadata,
    staged,
)

type Project = OrderedMapping[str, str]
type Judge = Callable[[Case, Project], Outcome]


def text(case: Case, name: str) -> str:
    found = case.recorded.get(name)
    assert found is not None
    return found.text


def documented(case: Case, project: Project) -> Outcome:
    return api_run(
        (text(case, RUSTDOC),),
        excepted(project),
        completed=RunCompletion.COMPLETE,
    )


def cored(case: Case, project: Project) -> Outcome:
    metadata = read_metadata(text(case, METADATA_JSON))
    sources = FrozenOrderedDict(
        (PurePosixPath(path), source) for path, source in project.items()
    )
    return ok(
        core_crates.run(
            core_run(
                metadata,
                text(case, DIAGNOSTICS),
                completed=RunCompletion.COMPLETE,
            ),
            found=core_crates.libraries(metadata),
            files=FrozenList(sources),
            sources=sources,
            exceptions=excepted(project),
        ),
    )


def policed(_: Case, project: Project) -> Outcome:
    asked = Policy(
        configuration=RUST,
        standards="/std",
        files=posix_paths(project),
    )
    return policy_run(asked, project)


def linted(case: Case, _: Project) -> Outcome:
    findings = clippy_findings(
        PurePosixPath(ROOT),
        messages=compiler_messages(text(case, LINT)),
    )
    return Outcome(status=int(bool(findings)), findings=FrozenList(findings))


def tested(case: Case, _: Project) -> Outcome:
    found = nextest_run(text(case, JUNIT))
    verdict = nextest_verdict(
        found.findings,
        stale=Verdict(status=Passed()),
        stability=found.stability,
    )
    return Outcome(
        status=int(not isinstance(verdict.status, Passed)),
        findings=verdict.findings,
    )


def unused(case: Case, project: Project) -> Outcome:
    roots = package_roots(read_metadata(text(case, METADATA_JSON)))
    source = text(case, RUSTDOC)
    items = read_public(
        source,
        records=staged(partial(public_wanted, (source,))),
    )
    documents = ok(scip.index(bytes.fromhex(text(case, INDEX))))
    texts = FrozenOrderedDict(
        (PurePosixPath(path), source) for path, source in project.items()
    )
    return unused_public.run(
        unused_public.workspace(documents, roots=roots, texts=texts),
        libraries=ok(
            unused_public.rooted_libraries(
                FrozenList((("core", ok(items)),)), roots=roots
            ),
        ),
        exceptions=excepted(project),
        completed=RunCompletion.COMPLETE,
    )


def scanned(case: Case, project: Project) -> Outcome:
    report = text(case, SCAN)
    return ok(
        ast_grep.run(
            ast_grep.Scanned(
                report=report,
                files=FrozenList(
                    path
                    for path in posix_paths(project)
                    if RUST_CODE.side(path)
                ),
            ),
            exceptions=excepted(project),
            records=schemas.known(
                schemas.DECODERS,
                wanted=ast_grep.wanted(report),
            ),
        ),
    )


def compiled(case: Case, project: Project) -> Outcome:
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


JUDGES: Final = FrozenOrderedDict[str, Judge]((
    ("api", documented),
    ("core", cored),
    ("exceptions", policed),
    ("lint", linted),
    ("rules", scanned),
    (RESOLVED, compiled),
    ("test", tested),
    ("unused-public", unused),
))


def judged(case: Case, project: Project) -> Outcome:
    judge = JUDGES.get(case.check)
    assert judge is not None
    return judge(case, project)
