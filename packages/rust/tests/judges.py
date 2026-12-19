from functools import partial
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Final
lazy from collections.abc import Callable

from checks.base import ast_grep
from checks.base.values import Outcome, Passed, Verdict
from checks.rules.repository.policy import Policy
from checks.runtime import schemas
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import checked, host_capabilities
from standards_rust.rules import core_crates, scip, unused_public
from standards_rust.rules.cargo import package_roots
from standards_rust.rules.drift import RUST
from standards_rust.rules.public_items import public_wanted, read_public
from standards_rust.rules.sources import RUST_CODE
from standards_rust.rules.tool_output import clippy_findings
from standards_rust.rules.verdicts import RunCompletion, nextest_verdict
from standards_testkit.helpers import excepted, ok, posix_paths
from standards_testkit.shells import real
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
lazy from standards_testkit.catalogued import Case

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
    return found.output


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
    return Outcome(status=int(bool(findings)), findings=findings)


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
        _ = source.write_text(project[LIBRARY])
        given = real(root, tools=SUBPROCESSES)
        verdict = (
            host_capabilities(given, libraries=("fixture",))
            if case.rule == "core-host-capability"
            else checked(given)
        )
        return Outcome(
            status=int(not isinstance(verdict.status, Passed)),
            findings=verdict.findings,
        )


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
