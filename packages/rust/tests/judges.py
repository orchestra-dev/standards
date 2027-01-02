from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Callable

from checks.base import ast_grep
from checks.base.values import Outcome, Passed, Verdict
from checks.runtime import schemas
from standards_rust.languages.payloads import staged
from standards_rust.rules import core_crates, scip, unused_public
from standards_rust.rules.cargo import package_roots
from standards_rust.rules.public_items import public_wanted, read_public
from standards_rust.rules.sources import RUST_CODE
from standards_rust.rules.tool_output import clippy_findings
from standards_rust.rules.verdicts import RunCompletion, nextest_verdict
from standards_testkit.helpers import excepted, ok, posix_paths
from standards_testkit.scans import scan_judged
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
lazy from standards_testkit.catalogued import Case

from tests.cases import (
    DIAGNOSTICS,
    INDEX,
    JUNIT,
    LINT,
    METADATA_JSON,
    ROOT,
    RUSTDOC,
    SCAN,
)
from tests.texts import (
    api_run,
    compiler_messages,
    core_run,
    nextest_run,
    read_metadata,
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
    sources = FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), source) for path, source in project.items()
    )
    ran = core_run(
        metadata,
        text(case, DIAGNOSTICS),
        completed=RunCompletion.COMPLETE,
    )
    result = core_crates.run(
        ran,
        found=core_crates.libraries(metadata),
        files=FrozenList.of(sources),
        sources=sources,
        exceptions=excepted(project),
    )
    return ok(result)


def linted(case: Case, _: Project) -> Outcome:
    messages = compiler_messages(text(case, LINT))
    findings = clippy_findings(
        PurePosixPath(ROOT),
        messages=messages,
    )
    return Outcome(status=int(bool(findings)), findings=FrozenList.of(findings))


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
    metadata = read_metadata(text(case, METADATA_JSON))
    roots = package_roots(metadata)
    source = text(case, RUSTDOC)
    records = staged(partial(public_wanted, (source,)))
    items = read_public(
        source,
        records=records,
    )
    encoded = bytes.fromhex(text(case, INDEX))
    documents = ok(scip.index(encoded))
    texts = FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), source) for path, source in project.items()
    )
    entries = FrozenList(("core", ok(items)))
    rooted = unused_public.rooted_libraries(entries, roots=roots)
    return unused_public.run(
        unused_public.workspace(documents, roots=roots, texts=texts),
        libraries=ok(rooted),
        exceptions=excepted(project),
        completed=RunCompletion.COMPLETE,
    )


def scanned(case: Case, project: Project) -> Outcome:
    report = text(case, SCAN)
    files = FrozenList.of(
        path for path in posix_paths(project) if RUST_CODE.side(path)
    )
    records = schemas.known(
        schemas.DECODERS,
        wanted=ast_grep.wanted(report),
    )
    result = scan_judged(
        ast_grep.Scanned(
            report=report,
            files=files,
        ),
        exceptions=excepted(project),
        records=records,
    )
    return ok(result)


JUDGES: Final = FrozenOrderedDict[str, Judge](
    ("api", documented),
    ("core", cored),
    ("lint", linted),
    ("rules", scanned),
    ("test", tested),
    ("unused-public", unused),
)


def judged(case: Case, project: Project) -> Outcome:
    judge = JUDGES.get(case.check)
    assert judge is not None
    return judge(case, project)
