from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pygit2
import pytest
from librarian.core.receipts import Receipt
from standards_testkit.helpers import GIT, decode_json
from standards_testkit.runner import (
    FakeLanguage,
    controlled,
    loadable,
    recorded_in,
)
from standards_testkit.shells import (
    PINNED,
    cache_at,
    committed,
    faked,
    shell,
)
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from checks.cli import commanded
from checks.plan import receipts
from checks.plan.declaration import Check, Command, Finished, Invocation
from checks.plan.units import PerRule, PerTest, Units
lazy from checks.plan.host import Shell

PART: Final = '[[part]]\nlanguage = "python"\npath = "."\ntest-env = ["MODE"]\n'


def evidence(supplied: Shell) -> Receipt:
    folder = Path(pygit2.Repository(supplied.folder).path)
    return decode_json((folder / receipts.RECEIPT).read_text(), schema=Receipt)


def example(folder: Path) -> Shell:
    project = folder / "project"
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PART,
            "main.py": "VALUE = 1\n",
        }),
    )
    return subject(project)


def subject(
    project: Path,
    *,
    mode: str = "one",
    program: str = "test",
) -> Shell:
    def invoke(invocation: Invocation) -> Finished:
        match invocation.argv:
            case [("lint" | "test" | "alternate") as name]:
                with (project.parent / "executed").open(
                    "a", encoding="utf-8"
                ) as log:
                    _ = log.write(f"{name}\n")
                if name == "test" and mode == "changed":
                    _ = (project / "main.py").write_text("VALUE = 3\n")
                return Finished(status=int(name == "test" and mode == "fail"))
            case _:
                return PINNED(invocation)

    checks = FrozenList(
        Check(
            name=name,
            run=Command(argv=FrozenList((command,))),
            checkers=FrozenList(),
        )
        for name, command in (("lint", "lint"), ("test", program))
    )
    return shell(
        project,
        tools=faked(invoke),
        environment=GIT
        | cache_at(project.parent / "cache")
        | FrozenOrderedDict.of({"MODE": mode}),
        known=FrozenOrderedDict.of({
            "python": partial(loadable, FakeLanguage(declared=checks))
        }),
    )


def test_two_parts_and_both_stages_keep_separate_receipt_entries(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    _ = committed(
        project,
        files=FrozenOrderedDict.of({
            "checks.toml": PART + PART.replace('path = "."', 'path = "viewer"'),
            "main.py": "VALUE = 1\n",
            "viewer/app.py": "VALUE = 2\n",
        }),
    )
    supplied = subject(project)
    assert commanded(supplied, given=("run",)) == 0
    receipt = evidence(supplied)
    assert len(receipt.coverage.executions) == 4
    assert commanded(supplied, given=("verify",)) == 0
    assert evidence(supplied) == receipt
    assert (tmp_path / "executed").read_text() == "lint\nlint\ntest\ntest\n"
    _ = (project / "viewer/app.py").write_text("VALUE = 3\n")
    assert commanded(supplied, given=("verify",)) != 0


def test_a_receipt_verifies_the_last_full_run_without_ever_skipping_execution(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("verify",)) == 1
    assert commanded(supplied, given=("run",)) == 0
    first = evidence(supplied)
    assert len(first.coverage.executions) == 2
    assert not recorded_in(supplied.folder)
    assert commanded(supplied, given=("verify",)) == 0
    assert evidence(supplied) == first
    assert (tmp_path / "executed").read_text() == "lint\ntest\n"
    assert commanded(supplied, given=("run",)) == 0
    second = evidence(supplied)
    assert first.run != second.run
    assert (tmp_path / "executed").read_text() == "lint\ntest\nlint\ntest\n"
    assert commanded(supplied, given=("verify",)) == 0


@pytest.mark.parametrize(
    "later", FrozenList((("run", "--static"), ("run", "."), ("run", "missing")))
)
def test_a_partial_rerun_retires_the_previous_receipt(
    tmp_path: Path,
    later: tuple[str, str],
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    first = evidence(supplied)
    _ = commanded(supplied, given=later)
    folder = Path(pygit2.Repository(supplied.folder).path)
    assert (folder / receipts.CURRENT).read_text() != first.run
    assert commanded(supplied, given=("verify",)) == 1


def test_a_failure_invalidates_every_check_even_when_inputs_are_restored(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(subject(supplied.folder, mode="fail"), given=("run",)) == 1
    assert commanded(supplied, given=("verify",)) == 1


def test_a_changed_checkout_cannot_issue_a_receipt(tmp_path: Path) -> None:
    supplied = example(tmp_path)
    assert (
        commanded(subject(supplied.folder, mode="changed"), given=("run",)) == 2
    )
    folder = Path(pygit2.Repository(supplied.folder).path)
    assert not (folder / receipts.RECEIPT).exists()
    assert commanded(supplied, given=("verify",)) == 1


def test_verification_binds_the_invocation_declared_input_index_and_tree(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    project = supplied.folder
    assert commanded(supplied, given=("run",)) == 0
    assert commanded(subject(project, mode="two"), given=("verify",)) == 1
    assert (
        commanded(subject(project, program="alternate"), given=("verify",)) == 1
    )
    _ = (project / "main.py").write_text("VALUE = 2\n")
    assert commanded(supplied, given=("verify",)) == 1
    index = pygit2.Repository(project).index
    index.add("main.py")
    index.write()
    _ = (project / "main.py").write_text("VALUE = 1\n")
    assert commanded(supplied, given=("verify",)) == 1


def test_unreadable_or_superseded_run_information_is_unproven(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    folder = Path(pygit2.Repository(supplied.folder).path)
    run = (folder / receipts.CURRENT).read_text()
    _ = (folder / receipts.CURRENT).write_text("new")
    assert commanded(supplied, given=("verify",)) == 1
    _ = (folder / receipts.CURRENT).write_text(run)
    _ = (folder / receipts.RECEIPT).write_text("{}")
    assert commanded(supplied, given=("verify",)) == 1


def test_a_local_receipt_cannot_stand_in_for_a_merge_group_run(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    event = FrozenOrderedDict.of({"GITHUB_EVENT_NAME": "merge_group"})
    merge = replace(supplied, environment=supplied.environment | event)
    assert commanded(merge, given=("verify",)) == 1
    assert commanded(supplied, given=("verify",)) == 0


def test_a_fresh_scan_proves_the_rule_config_and_helpers_but_excludes_examples(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    base = tmp_path / "package"
    write(
        base,
        files=FrozenOrderedDict.of({
            "sgconfig.yml": "ruleDirs: [rules]\nutilDirs: [utils]\n",
            "utils/helper.yml": "id: helper\n",
            "rules/sample.yml": "id: sample\nlanguage: python\n",
            "tests/sample-test.yml": "valid: []\n",
        }),
    )

    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        return FrozenOrderedDict.of({
            "sample": PurePosixPath(base / "rules/sample.yml")
        })

    check = Check(
        name="rules",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
        shipped=FrozenList((str(base / "sgconfig.yml"), str(base / "utils"))),
        units=Units(grain=PerRule(rules=rules)),
    )
    fake = FakeLanguage(declared=FrozenList((check,)))
    scan = replace(
        supplied,
        languages=FrozenOrderedDict.of({"python": partial(loadable, fake)}),
    )
    assert commanded(scan, given=("run",)) == 0
    (stamp,) = evidence(scan).coverage.executions
    assert stamp
    _ = (base / "tests/sample-test.yml").write_text("invalid: []\n")
    assert commanded(scan, given=("verify",)) == 0
    for name in ("sgconfig.yml", "utils/helper.yml", "rules/sample.yml"):
        path = base / name
        original = path.read_text()
        _ = path.write_text(f"{original}\n")
        assert commanded(scan, given=("verify",)) == 1
        _ = path.write_text(original)
        assert commanded(scan, given=("verify",)) == 0
    assert (tmp_path / "executed").read_text() == "lint\n"


def configured(supplied: Shell, *checks: Check) -> Shell:
    fake = FakeLanguage(declared=FrozenList(checks))
    return replace(
        supplied,
        languages=FrozenOrderedDict.of({"python": partial(loadable, fake)}),
    )


def test_verification_rejects_receipt_entries_for_removed_checks(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    assert commanded(supplied, given=("run",)) == 0
    lint = Check(
        name="lint",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
    )
    assert commanded(configured(supplied, lint), given=("verify",)) == 1
    assert commanded(supplied, given=("verify",)) == 0
    assert (tmp_path / "executed").read_text() == "lint\ntest\n"


def test_duplicate_definitions_cannot_erase_a_selected_check(
    tmp_path: Path,
) -> None:
    supplied = example(tmp_path)
    lint = Check(
        name="lint",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
    )
    duplicate = configured(supplied, lint, lint)
    assert commanded(duplicate, given=("run",)) == 2
    assert commanded(duplicate, given=("verify",)) == 2
    assert not (tmp_path / "executed").exists()


def test_a_missing_rule_definition_blocks_execution_and_verification(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    supplied = example(tmp_path)

    def rules() -> FrozenOrderedDict[str, PurePosixPath]:
        return FrozenOrderedDict.of({
            "missing": PurePosixPath(tmp_path / "missing.yml")
        })

    check = Check(
        name="rules",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
        units=Units(grain=PerRule(rules=rules)),
    )
    scan = configured(supplied, check)
    assert commanded(scan, given=("run",)) == 2
    assert commanded(scan, given=("verify",)) == 2
    assert "missing.yml" in capsys.readouterr().err
    assert not (tmp_path / "executed").exists()


def test_a_receipt_cannot_drop_a_reusable_check_from_a_mixed_plan(
    tmp_path: Path,
) -> None:
    supplied = replace(example(tmp_path), profile=controlled("checks.toml"))
    lint = Check(
        name="lint",
        run=Command(argv=FrozenList(("lint",))),
        checkers=FrozenList(),
    )
    test = Check(
        name="test",
        run=Command(argv=FrozenList(("test",))),
        checkers=FrozenList(),
        units=Units(grain=PerTest()),
    )
    mixed = configured(supplied, lint, test)
    assert commanded(mixed, given=("run",)) == 0
    proof = evidence(mixed)
    assert len(proof.coverage.executions) == 1
    assert len(proof.coverage.bindings) == 1
    assert commanded(mixed, given=("verify",)) == 0
    assert commanded(configured(supplied, test), given=("verify",)) == 1
    assert (tmp_path / "executed").read_text() == "lint\ntest\n"
