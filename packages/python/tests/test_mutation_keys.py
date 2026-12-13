from collections.abc import Callable, Mapping
from pathlib import Path
from sys import executable
from typing import Final

from checks.plan.reads import Checker, Held, Matching
from checks.runtime.holds import (
    Claiming,
    Opened,
    claims_of,
    files_in,
    keyed,
    opened,
    pins_of,
)
from checks.runtime.process import run
from librarian.shell.interfaces.library import Keys
from standards_testkit.helpers import PINS
from standards_testkit.shells import committed
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages import keyings

LIBRARY: Final = """\
def f():
    return 1


def g():
    return 2


class Box:
    def put(self):
        return 3
"""
RUNS_F_AND_PUT: Final = """\
from app import Box, f


def test_f():
    assert f() == 1
    assert Box().put() == 3
"""
RUNS_G: Final = """\
from app import g


def test_g():
    assert g() == 2
"""
CHECKER: Final = """\
def mutated():
    return 0
"""
CHECKERS: Final = FrozenList((
    Checker(module="tests.checker", qualname="mutated"),
))
PYPROJECT: Final = """\
[project]
name = "app"

[tool.pytest]
pythonpath = ["src"]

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
    "src/app.py": LIBRARY,
    "tests/test_f.py": RUNS_F_AND_PUT,
    "tests/test_g.py": RUNS_G,
    "tests/checker.py": CHECKER,
})
MUTABLE: Final = FrozenList(("src/app.py",))
RECORDER: Final = "librarian.shell.interfaces.recorder"
UNITS: Final = ("src/app.py::f", "src/app.py::g", "src/app.py::Box.put")


def recorded(root: Path) -> None:
    ran = run(
        executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        RECORDER,
        "-p",
        "no:cacheprovider",
        "tests",
        cwd=str(root),
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr


def project(tmp_path: Path) -> Opened:
    root = tmp_path / "work"
    _ = committed(root, files=SOURCES)
    recorded(root)
    found = opened(root, root=root)
    assert isinstance(found, Opened)
    return found


def every_file(_path: str) -> bool:
    return True


def mutation_keys(
    found: Opened, *, wanted: Callable[[str], bool] | None = None
) -> FrozenOrderedDict[str, str]:
    keying = keyings.mutation(MUTABLE)
    assert isinstance(keying.files, Matching)
    units = keyed(
        claims_of(
            Claiming(
                check="python mutation",
                keying=keying,
                checkers=CHECKERS,
                toolchain=True,
            ),
            library=found,
            files=files_in(
                found.keys.tree,
                part=found.part,
                wanted=wanted or keying.files.wanted,
            ),
            pins=pins_of((), pins=PINS, toolchain="uv 1"),
        ),
        keys=found.keys,
    )
    assert not units.unknown
    return FrozenOrderedDict(
        (str(each.unit.subject.symbol.id), each.key)
        for each in units.keyed
        if isinstance(each.unit.subject, Held)
    )


def edited(found: Opened, *, root: Path, edits: Mapping[str, str]) -> Opened:
    write(root, files=edits)
    keys = found.keys.refreshed()
    assert isinstance(keys, Keys)
    return Opened(keys=keys, part=found.part)


def changed(
    before: Mapping[str, str], after: Mapping[str, str]
) -> FrozenList[str]:
    assert before.keys() == after.keys()
    return FrozenList(
        name for name, key in before.items() if after.get(name) != key
    )


def test_mutation_units_are_the_functions_and_methods_of_the_module(
    tmp_path: Path,
) -> None:
    assert FrozenList(mutation_keys(project(tmp_path))) == UNITS


def test_a_body_edit_rekeys_only_the_function_it_edits(tmp_path: Path) -> None:
    found = project(tmp_path)
    before = mutation_keys(found)
    after = mutation_keys(
        edited(
            found,
            root=tmp_path / "work",
            edits=FrozenOrderedDict({
                "src/app.py": LIBRARY.replace("return 2", "return 20")
            }),
        )
    )
    assert changed(before, after) == ("src/app.py::g",)


def test_a_test_edit_rekeys_only_the_functions_that_test_ran(
    tmp_path: Path,
) -> None:
    found = project(tmp_path)
    before = mutation_keys(found)
    after = mutation_keys(
        edited(
            found,
            root=tmp_path / "work",
            edits=FrozenOrderedDict({
                "tests/test_f.py": RUNS_F_AND_PUT.replace("== 1", "== 1.0")
            }),
        )
    )
    assert changed(before, after) == ("src/app.py::f", "src/app.py::Box.put")


def test_a_librarian_pin_change_rekeys_no_mutation_unit(tmp_path: Path) -> None:
    found = project(tmp_path)
    before = mutation_keys(found)
    after = mutation_keys(
        edited(
            found,
            root=tmp_path / "work",
            edits=FrozenOrderedDict({
                "pyproject.toml": PYPROJECT.format(rev="bbb"),
                "uv.lock": LOCK.format(rev="bbb"),
            }),
        )
    )
    assert changed(before, after) == ()


def test_no_mutation_unit_falls_outside_the_parts_own_source(
    tmp_path: Path,
) -> None:
    units = mutation_keys(project(tmp_path), wanted=every_file)
    assert FrozenList(units) == UNITS


def test_a_checker_edit_rekeys_every_mutation_unit(tmp_path: Path) -> None:
    found = project(tmp_path)
    before = mutation_keys(found)
    after = mutation_keys(
        edited(
            found,
            root=tmp_path / "work",
            edits=FrozenOrderedDict({
                "tests/checker.py": CHECKER.replace("0", "1")
            }),
        )
    )
    assert changed(before, after) == UNITS
