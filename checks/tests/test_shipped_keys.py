from dataclasses import replace
from pathlib import Path
from typing import Final
lazy from collections.abc import Mapping

import pygit2
from librarian.core.tree import RepoPath, parse_path
from standards_testkit.helpers import PINS
from standards_testkit.shells import context
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from checks.languages.shared import duplication, repository_checks
from checks.plan import reads
from checks.plan.reads import Body, Checker, Claims, Grain, named
from checks.runtime.holds import (
    Claiming,
    Opened,
    claims_of,
    files_in,
    keyed,
    opened,
    pins_of,
)
from checks.runtime.overreach import Parent
from checks.runtime.runner import Owned, claiming_of, overreaching, wanted_of
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context

RULES_CONFIG: Final = "ruleDirs:\n  - rules\n"
JUDGES: Final = """\
def helper():
    return 1


def first():
    return helper()


def second():
    return helper() + 1


def third():
    return 3


def tested():
    return 4
"""
PYPROJECT: Final = """\
[project]
name = "shipped"

[tool.uv.sources]
librarian = {{ git = "https://example.invalid/librarian.git", rev = "{rev}" }}
"""
LOCK: Final = """\
[[package]]
name = "librarian"
source = {{ git = "https://example.invalid/librarian.git?rev={rev}#{rev}" }}
"""
SOURCES: Final = FrozenOrderedDict({
    "pyproject.toml": PYPROJECT.format(rev="aaa"),
    "uv.lock": LOCK.format(rev="aaa"),
    "jscpd.json": '{"threshold": 0}\n',
    "judges.py": JUDGES,
    "lint/sgconfig.yml": RULES_CONFIG,
    "lint/rules/py.yml": "id: py\nlanguage: Python\n",
    "lint/rules/rs.yml": "id: rs\nlanguage: rust\n",
    "app/a.py": "a = 1\n",
    "app/c.py": "c = 1\n",
    "app/b.rs": "fn b() {}\n",
})
PART: Final = "app"


def unjudged(_context: Context) -> Verdict:
    raise AssertionError


def judge(name: str) -> FrozenList[Checker]:
    return FrozenList((Checker(module="judges", qualname=name),))


def code(path: str) -> bool:
    return path.endswith((".py", ".rs"))


def declared(root: Path) -> FrozenList[Claiming]:
    given = replace(context(root / PART), standards=str(root))
    rules = next(
        check
        for check in repository_checks(given, policy=unjudged, scan=unjudged)
        if check.name == "rules"
    )
    shipped = FrozenList(
        replace(
            claiming_of(check, language="python", root=root, home=root),
            checkers=judge("third"),
        )
        for check in (rules, duplication(given, formats="python"))
    )
    judged = FrozenList(
        Claiming(
            check=name,
            keying=Claims(grain=Grain.FILE, readings=FrozenList((Body(),))),
            checkers=judge(name),
        )
        for name in ("first", "second", "third")
    )
    tests = Claiming(
        check="tested", keying=reads.TestRuns(), checkers=judge("tested")
    )
    return FrozenList((*shipped, *judged, tests))


def library(root: Path) -> Opened:
    tracked(root)
    found = opened(root / PART, root=root)
    assert isinstance(found, Opened)
    return found


def owned(root: Path, *, found: Opened) -> FrozenList[Owned]:
    return FrozenList(
        Owned(claiming=claiming, claim=claim)
        for claiming in declared(root)
        for claim in claims_of(
            claiming,
            library=found,
            files=files_in(
                found.keys.tree,
                part=found.part,
                wanted=wanted_of(claiming.keying, otherwise=code),
            ),
            pins=pins_of(claiming.tools, pins=PINS, toolchain=None),
        )
    )


def unit_keys(root: Path, *, found: Opened) -> FrozenOrderedDict[str, str]:
    batch = keyed(
        FrozenList(each.claim for each in owned(root, found=found)),
        keys=found.keys,
    )
    assert not batch.unknown
    return FrozenOrderedDict(
        (f"{each.unit.check} {named(each.unit.subject)}", each.key)
        for each in batch.keyed
    )


def repo_path(text: str) -> RepoPath:
    found = parse_path(text)
    assert isinstance(found, RepoPath)
    return found


def changed(
    tmp_path: Path, *, edits: Mapping[str, str]
) -> tuple[FrozenList[str], FrozenList[str]]:
    root = repository(tmp_path)
    write(root, files=SOURCES)
    before = unit_keys(root, found=library(root))
    write(root, files=edits)
    after_library = library(root)
    after = unit_keys(root, found=after_library)
    assert before.keys() == after.keys()
    moved = FrozenList(
        sorted(unit for unit, key in before.items() if after.get(unit) != key)
    )
    parent = Parent(
        paths=FrozenOrderedSet(map(repo_path, edits)),
        pins=pins_of((), pins=PINS, toolchain=None),
    )
    overreached = overreaching(
        owned(root, found=after_library), library=after_library, parent=parent
    )
    return moved, overreached


def test_a_rule_edit_rekeys_only_the_files_that_rule_scans(
    tmp_path: Path,
) -> None:
    edit = FrozenOrderedDict({
        "lint/rules/rs.yml": "id: rs\nlanguage: rust\nseverity: error\n"
    })
    assert changed(tmp_path, edits=edit) == (
        FrozenList(("python rules app/b.rs",)),
        FrozenList(),
    )


def test_a_check_function_edit_rekeys_only_that_checks_units(
    tmp_path: Path,
) -> None:
    edit = FrozenOrderedDict({
        "judges.py": JUDGES.replace("helper() + 1", "helper() + 2")
    })
    assert changed(tmp_path, edits=edit) == (
        FrozenList(("second app/a.py", "second app/b.rs", "second app/c.py")),
        FrozenList(),
    )


def test_a_shared_helper_edit_rekeys_exactly_its_callers(
    tmp_path: Path,
) -> None:
    edit = FrozenOrderedDict({
        "judges.py": JUDGES.replace("return 1", "return 10")
    })
    assert changed(tmp_path, edits=edit) == (
        FrozenList((
            "first app/a.py",
            "first app/b.rs",
            "first app/c.py",
            "second app/a.py",
            "second app/b.rs",
            "second app/c.py",
        )),
        FrozenList(),
    )


def test_a_duplication_config_edit_rekeys_only_the_duplication_check(
    tmp_path: Path,
) -> None:
    edit = FrozenOrderedDict({"jscpd.json": '{"threshold": 1}\n'})
    assert changed(tmp_path, edits=edit) == (
        FrozenList(("python duplication app",)),
        FrozenList(),
    )


def test_a_librarian_pin_change_rekeys_no_unit(tmp_path: Path) -> None:
    edits = FrozenOrderedDict({
        "pyproject.toml": PYPROJECT.format(rev="bbb"),
        "uv.lock": LOCK.format(rev="bbb"),
    })
    assert changed(tmp_path, edits=edits) == (FrozenList(), FrozenList())


def test_a_test_runner_edit_rekeys_the_test_units(tmp_path: Path) -> None:
    edit = FrozenOrderedDict({
        "judges.py": JUDGES.replace("return 4", "return 40")
    })
    assert changed(tmp_path, edits=edit) == (
        FrozenList(("tested app/a.py", "tested app/b.rs", "tested app/c.py")),
        FrozenList(),
    )


SHIPPED: Final = FrozenOrderedDict({
    "jscpd.json": '{"threshold": 0}\n',
    "drift.toml": "[drift]\n",
})


def committed(root: Path) -> None:
    repo = pygit2.Repository(str(root))
    tracked(root)
    who = pygit2.Signature("lane", "lane@example.invalid")
    tree = repo.index.write_tree()
    _ = repo.create_commit(
        "HEAD",
        who,
        who,
        "shipped",
        tree,
        [] if repo.head_is_unborn else [repo.head.target],
    )


def consumer_claimings(root: Path, *, home: Path) -> FrozenList[Claiming]:
    given = replace(context(root / PART), standards=str(home))
    exceptions = next(
        check
        for check in repository_checks(
            given,
            policy=unjudged,
            scan=unjudged,
            shipped=(str(home / "drift.toml"),),
        )
        if check.name == "exceptions"
    )
    return FrozenList(
        claiming_of(check, language="python", root=root, home=home)
        for check in (exceptions, duplication(given, formats="python"))
    )


def consumer_owned(
    root: Path, *, home: Path, found: Opened
) -> FrozenList[Owned]:
    return FrozenList(
        Owned(claiming=claiming, claim=claim)
        for claiming in consumer_claimings(root, home=home)
        for claim in claims_of(
            claiming,
            library=found,
            files=files_in(found.keys.tree, part=found.part, wanted=code),
            pins=pins_of(claiming.tools, pins=PINS, toolchain=None),
        )
    )


def consumer_keys(root: Path, *, home: Path) -> FrozenOrderedDict[str, str]:
    found = library(root)
    units = consumer_owned(root, home=home, found=found)
    batch = keyed(FrozenList(each.claim for each in units), keys=found.keys)
    assert not batch.unknown
    parent = Parent(
        paths=FrozenOrderedSet(), pins=pins_of((), pins=PINS, toolchain=None)
    )
    assert not overreaching(units, library=found, parent=parent)
    return FrozenOrderedDict(
        (f"{each.unit.check} {named(each.unit.subject)}", each.key)
        for each in batch.keyed
    )


def consumer_moved(
    tmp_path: Path, *, edits: Mapping[str, str], commit: bool
) -> FrozenList[str]:
    root = repository(tmp_path)
    write(root, files=FrozenOrderedDict({"app/a.py": "a = 1\n"}))
    home = tmp_path / "standards"
    _ = pygit2.init_repository(str(home))
    write(home, files=SHIPPED)
    committed(home)
    before = consumer_keys(root, home=home)
    write(home, files=edits)
    if commit:
        committed(home)
    after = consumer_keys(root, home=home)
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(unit for unit, key in before.items() if after.get(unit) != key)
    )


def test_a_standards_commit_rekeys_every_consumer_unit(tmp_path: Path) -> None:
    edit = FrozenOrderedDict({"README.md": "standards\n"})
    assert consumer_moved(tmp_path, edits=edit, commit=True) == FrozenList((
        "python duplication app",
        "python exceptions app",
    ))


def test_an_outside_shipped_file_edit_rekeys_only_the_checks_loading_it(
    tmp_path: Path,
) -> None:
    edit = FrozenOrderedDict({"jscpd.json": '{"threshold": 1}\n'})
    assert consumer_moved(tmp_path, edits=edit, commit=False) == FrozenList((
        "python duplication app",
    ))
