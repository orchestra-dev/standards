from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pygit2
import pytest
import std.effect
from checks.cli import commanded
from checks.plan import receipts
from checks.plan.declaration import Check, Command
from checks.plan.stream import CheckLine
from librarian.core.receipts import Receipt
from pygit2.enums import ResetMode
from standards_testkit.helpers import GIT, decode_json
from standards_testkit.runner import FakeLanguage, loadable, recorded_in
from standards_testkit.shells import cache_at, committed, shell
from standards_testkit.worktrees import with_origin, write
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Outcome
lazy from checks.plan.declaration import Context
lazy from checks.plan.host import Shell
lazy from std.collections import OrderedSequence
lazy from std.schema import Malformed

from standards_python.languages import clean_scans
from standards_python.languages.python import (
    bool_rules_judged,
    rule_check,
    rules,
    sides_of,
)
from standards_python.rules.scans import FileScan

PART: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
SOURCES: Final = FrozenOrderedDict.of({
    "checks.toml": PART,
    "pyproject.toml": "",
    "shared.py": "from builtins import int as Flag\n",
    "main.py": "from shared import Flag\ndef use(value: Flag): ...\n",
    "unrelated.py": "def run(name: str) -> str: return name\n",
})


@std.effect.do
def observed_scan(
    given: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    trace: Path,
) -> std.effect.Steps[Outcome, Malformed]:
    scan = yield from blocking.call(
        partial(
            bool_rules_judged,
            given,
            files=files,
        )
    )
    outcome = clean_scans.result(scan, context=given)
    if outcome.status:
        (finding,) = outcome.findings
        assert (finding.path, finding.rule) == (
            PurePosixPath("main.py"),
            "bool-parameter",
        )
    assert FrozenList(scan.files) == files
    visits = FrozenList(
        str(path)
        for path, entry in scan.files.items()
        if isinstance(entry, FileScan)
    )
    _ = trace.write_text("\n".join(visits), encoding="utf-8")
    return outcome


def boolean_check(given: Context, *, trace: Path | None) -> Check:
    rule = rules(given).get("bool-rules")
    assert rule is not None
    selected = (
        replace(rule, judge=partial(observed_scan, trace=trace))
        if trace is not None
        else rule
    )
    return rule_check("bool-rules", row=selected, found=sides_of(given))


def command(root: Path, *, trace: Path | None = None) -> Shell:
    lint = Check(
        name="lint",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
    )
    language = FakeLanguage(
        declared=FrozenList((lint,)),
        made=FrozenList((partial(boolean_check, trace=trace),)),
    )
    return shell(
        root,
        environment=GIT | cache_at(root.parent / "cache"),
        known=FrozenOrderedDict.of({"python": partial(loadable, language)}),
    )


def receipt(root: Path) -> Receipt:
    path = Path(pygit2.Repository(root).path) / receipts.RECEIPT
    return decode_json(path.read_text(), schema=Receipt)


def verified_run(supplied: Shell, *, trace: Path, visits: int) -> Receipt:
    assert commanded(supplied, given=("run",)) == 0
    assert len(trace.read_text(encoding="utf-8").splitlines()) == visits
    trace.unlink()
    current = receipt(supplied.folder)
    assert len(current.coverage.executions) == 2
    assert not current.coverage.bindings
    assert not recorded_in(supplied.folder)
    assert commanded(supplied, given=("verify",)) == 0
    assert not trace.exists()
    return current


@pytest.mark.parametrize("remote", FrozenList(("local", "origin")))
def test_mixed_boolean_coverage_is_bound_to_the_run_and_checkout(
    tmp_path: Path,
    remote: str,
) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    if remote == "origin":
        _ = with_origin(root)
    trace = tmp_path / "trace"
    supplied = command(root, trace=trace)
    first = verified_run(supplied, trace=trace, visits=3)
    write(
        root,
        files=FrozenOrderedDict.of({
            "shared.py": "from builtins import int as Flag\nx = 1\n",
        }),
    )
    assert commanded(supplied, given=("verify",)) == 1
    mixed = verified_run(supplied, trace=trace, visits=2)
    assert mixed.run != first.run
    assert mixed.checkout != first.checkout
    queue = replace(
        supplied,
        environment=supplied.environment
        | FrozenOrderedDict.of({"GITHUB_EVENT_NAME": "merge_group"}),
    )
    assert commanded(queue, given=("verify",)) == 1
    write(
        root,
        files=FrozenOrderedDict.of({
            "shared.py": "from builtins import bool as Flag\n"
        }),
    )
    assert commanded(supplied, given=("run",)) == 1
    assert "main.py" in trace.read_text(encoding="utf-8").splitlines()
    assert commanded(supplied, given=("verify",)) == 1


def private_record(root: Path) -> Path:
    folder = Path(pygit2.Repository(root).path)
    (record,) = (folder / "librarian/python-clean-v1").glob("*.json")
    return record


def test_linked_worktree_rechecks_copied_or_missing_proofs(
    tmp_path: Path,
) -> None:
    first = tmp_path / "project"
    peer = tmp_path / "peer"
    _ = committed(first, files=SOURCES)
    _ = pygit2.Repository(first).add_worktree("peer", str(peer))
    trace = tmp_path / "trace"
    supplied = command(first, trace=trace)
    _ = verified_run(supplied, trace=trace, visits=3)
    _ = verified_run(supplied, trace=trace, visits=0)
    separate = tmp_path / "peer-trace"
    linked = command(peer, trace=separate)
    assert commanded(linked, given=("verify",)) == 1
    _ = verified_run(linked, trace=separate, visits=3)
    target = private_record(peer)
    _ = target.write_bytes(private_record(first).read_bytes())
    _ = verified_run(linked, trace=separate, visits=3)
    _ = verified_run(linked, trace=separate, visits=0)
    target.unlink()
    _ = verified_run(linked, trace=separate, visits=3)
    _ = verified_run(supplied, trace=trace, visits=0)


def shared_origin(root: Path, *, commit: str) -> Path:
    origin = with_origin(root)
    remote = pygit2.Repository(origin)
    source = remote.remotes.create("source", str(root))
    _ = source.fetch()
    _ = remote.references.create("refs/heads/main", commit)
    return origin


def test_private_proof_never_enters_origin(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    commit = committed(root, files=SOURCES)
    origin = shared_origin(root, commit=commit)
    trace = tmp_path / "trace"
    supplied = command(root, trace=trace)
    scoped = replace(
        supplied,
        environment=supplied.environment
        | FrozenOrderedDict.of({"LIBRARIAN_OUTCOME_SCOPE": "main"}),
    )
    _ = verified_run(scoped, trace=trace, visits=3)
    _ = verified_run(scoped, trace=trace, visits=0)
    assert private_record(root).is_file()
    assert not any(
        ref.startswith(("refs/notes/", "refs/librarian/", "refs/worktree/"))
        for ref in pygit2.Repository(origin).references
    )
    assert not (origin / "librarian/python-clean-v1").exists()
    second = tmp_path / "clone"
    fresh = pygit2.init_repository(second)
    fetch = fresh.remotes.create("origin", str(origin))
    _ = fetch.fetch()
    fresh.reset(commit, ResetMode.HARD)
    independent = tmp_path / "clone-trace"
    clone = command(second, trace=independent)
    assert commanded(clone, given=("verify",)) == 1
    _ = verified_run(clone, trace=independent, visits=3)


def test_run_rejects_provider_drift_after_inventory(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    trace = tmp_path / "trace"
    supplied = command(root, trace=trace)
    _ = verified_run(supplied, trace=trace, visits=3)
    previous = private_record(root).read_bytes()

    def changed(given: Context) -> Check:
        check = boolean_check(given, trace=trace)
        _ = (root / "shared.py").write_text(
            "from builtins import str as Flag\n"
        )
        return check

    language = FakeLanguage(declared=FrozenList(), made=FrozenList((changed,)))
    interrupted = shell(
        root,
        environment=supplied.environment,
        known=FrozenOrderedDict.of({"python": partial(loadable, language)}),
    )
    assert commanded(interrupted, given=("run",)) != 0
    assert not trace.exists()
    assert private_record(root).read_bytes() == previous
    assert commanded(supplied, given=("verify",)) == 1
    _ = verified_run(supplied, trace=trace, visits=2)


def test_mixed_run_rejects_an_index_change_and_partial_rerun(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    trace = tmp_path / "trace"
    supplied = command(root, trace=trace)
    _ = verified_run(supplied, trace=trace, visits=3)
    target = root / "unrelated.py"
    _ = target.write_text("answer = 1\n")
    _ = verified_run(supplied, trace=trace, visits=1)
    index = pygit2.Repository(root).index
    index.add("unrelated.py")
    index.write()
    assert commanded(supplied, given=("verify",)) == 1
    _ = verified_run(supplied, trace=trace, visits=0)
    assert commanded(supplied, given=("run", "--static")) == 0
    assert commanded(supplied, given=("verify",)) == 1


def test_merge_group_executes_without_using_the_local_proof(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    trace = tmp_path / "trace"
    _ = verified_run(command(root, trace=trace), trace=trace, visits=3)
    proof = private_record(root)
    old = proof.stat().st_mtime_ns
    local = command(root)
    supplied = replace(
        local,
        environment=local.environment | FrozenOrderedDict.of({"CI": "true"}),
    )
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(supplied, given=("verify",)) == 0
    queue = replace(
        supplied,
        environment=supplied.environment
        | FrozenOrderedDict.of({
            "GITHUB_EVENT_NAME": "merge_group",
            "CI": "true",
        }),
    )
    assert commanded(queue, given=("verify",)) == 1
    _ = capsys.readouterr()
    assert commanded(queue, given=("verify", "--reuse-proof")) == 0
    observed = capsys.readouterr().out
    assert '"check":"bool-rules"' in observed
    assert '"check":"lint"' in observed
    assert "reused complete pass" not in observed
    assert not trace.exists()
    assert proof.stat().st_mtime_ns == old


def declared_rule(given: Context, *, name: str) -> Check:
    rule = rules(given).get(name)
    assert rule is not None
    return rule_check(name, row=rule, found=sides_of(given))


def local_rules(root: Path) -> Shell:
    language = FakeLanguage(
        declared=FrozenList(),
        made=FrozenList(
            partial(declared_rule, name=name)
            for name in ("bool-rules", "symbol-rules")
        ),
    )
    return shell(
        root,
        environment=GIT | cache_at(root.parent / "cache"),
        known=FrozenOrderedDict.of({"python": partial(loadable, language)}),
    )


def reported_checks(
    capsys: pytest.CaptureFixture[str],
) -> OrderedSequence[CheckLine]:
    lines = capsys.readouterr().out.splitlines()
    return FrozenList(
        decode_json(line, schema=CheckLine)
        for line in lines
        if '"record":"check"' in line
    )


def checked_logs(
    supplied: Shell,
    *,
    capsys: pytest.CaptureFixture[str],
    expected: str,
) -> Receipt:
    _ = capsys.readouterr()
    assert commanded(supplied, given=("run",)) == 0
    checks = reported_checks(capsys)
    assert FrozenList(row.check for row in checks) == (
        "bool-rules",
        "symbol-rules",
    )
    for row in checks:
        assert row.logged is not None
        assert expected in Path(row.logged.log).read_text(encoding="utf-8")
    current = receipt(supplied.folder)
    assert not current.coverage.bindings
    assert len(current.coverage.executions) == 2
    assert not recorded_in(supplied.folder)
    assert commanded(supplied, given=("verify",)) == 0
    return current


def test_regular_local_command_validates_each_private_scan(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    supplied = local_rules(root)
    cold = checked_logs(
        supplied, capsys=capsys, expected="Scanned 3 files, reused 0"
    )
    warm = checked_logs(
        supplied, capsys=capsys, expected="Scanned 0 files, reused 3"
    )
    assert cold.coverage == warm.coverage
    write(root, files=FrozenOrderedDict.of({"unrelated.py": "answer = 1\n"}))
    mixed = checked_logs(
        supplied, capsys=capsys, expected="Scanned 1 files, reused 2"
    )
    assert mixed.coverage.executions != warm.coverage.executions
    private = Path(pygit2.Repository(root).path) / "librarian/python-clean-v1"
    first, second = private.glob("*.json")
    first.unlink()
    _ = capsys.readouterr()
    assert commanded(supplied, given=("verify",)) == 1
    checks = reported_checks(capsys)
    assert sorted(row.status for row in checks) == ["recorded", "unproven"]
    assert not first.exists()
    assert second.is_file()
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(supplied, given=("verify",)) == 0


@pytest.mark.parametrize(
    "variable",
    FrozenList((
        "CI",
        "GITHUB_ACTIONS",
        "GITHUB_EVENT_NAME",
        "STANDARDS_QUEUE_EVIDENCE",
    )),
)
def test_nonlocal_runs_do_not_read_or_replace_checkout_proofs(
    tmp_path: Path,
    variable: str,
) -> None:
    root = tmp_path / "project"
    _ = committed(root, files=SOURCES)
    trace = tmp_path / "trace"
    supplied = command(root, trace=trace)
    local = verified_run(supplied, trace=trace, visits=3)
    proof = private_record(root)
    old = proof.stat().st_mtime_ns
    remote = replace(
        supplied,
        environment=supplied.environment
        | FrozenOrderedDict.of({variable: "push"}),
    )
    assert commanded(remote, given=("verify",)) == 1
    assert commanded(remote, given=("run",)) == 0
    assert len(trace.read_text(encoding="utf-8").splitlines()) == 3
    fresh = receipt(root)
    assert not fresh.coverage.bindings
    assert fresh.coverage.executions != local.coverage.executions
    assert proof.stat().st_mtime_ns == old
