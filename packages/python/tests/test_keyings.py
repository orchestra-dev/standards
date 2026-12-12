from collections.abc import Mapping
from pathlib import Path
from typing import Final, final

import pytest
from checks.plan.reads import Held, Keying, WholeFile
from checks.runtime.holds import Claiming, Opened, claims_of, keyed, opened
from librarian.core.tree import File, RepoPath, parse_path
from librarian.shell.interfaces.library import Keys
from standards_testkit.shells import context
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record

from standards_python.languages import keyings

PYPROJECT: Final = """\
[project]
name = "sample"

[tool.ruff]
line-length = 80

[tool.ruff.format]
quote-style = "double"

[tool.ruff.lint]
select = ["E"]

[tool.ruff.lint.per-file-ignores]
"src/a.py" = ["E501"]
"src/b.py" = ["E402"]

[tool.basedpyright]
typeCheckingMode = "strict"

[tool.vulture]
min_confidence = 60
"""
EXCEPTIONS: Final = """\
names = ["kept"]

[[exception]]
path = "src/a.py"
rule = "immutability"
reason = "a"

[[exception]]
path = "src/b.py"
rule = "immutability"
reason = "b"
"""
A_SOURCE: Final = """\
import os


def f():
    return 1


def g():
    return 2
"""
B_SOURCE: Final = "def h():\n    return 3\n"
SOURCES: Final = FrozenOrderedDict({
    "pyproject.toml": PYPROJECT,
    "exceptions.toml": EXCEPTIONS,
    "src/a.py": A_SOURCE,
    "src/b.py": B_SOURCE,
})
A: Final = FrozenList(("src/a.py::<toplevel>", "src/a.py::f", "src/a.py::g"))
B: Final = FrozenList(("src/b.py::<toplevel>", "src/b.py::h"))


def file_at(keys: Keys, text: str) -> File:
    path = parse_path(text)
    assert isinstance(path, RepoPath)
    found = keys.tree.file(path)
    assert isinstance(found, File)
    return found


def subject_name(subject: object) -> str:
    match subject:
        case Held(symbol=symbol):
            return str(symbol.id)
        case WholeFile(file=file):
            return str(file.path)
        case _:
            return repr(subject)


@final
@record
class Planted:
    root: Path
    project: str = "."
    paths: FrozenList[str] = FrozenList(("src/a.py", "src/b.py"))


def keys_of(
    library: Opened, *, keying: Keying, planted: Planted
) -> FrozenOrderedDict[str, str]:
    files = FrozenList(file_at(library.keys, path) for path in planted.paths)
    found = keyed(
        claims_of(
            Claiming(
                check="python check", keying=keying, checkers=FrozenList()
            ),
            library=library,
            files=files,
            pins=FrozenOrderedDict(),
        ),
        keys=library.keys,
    )
    return FrozenOrderedDict(
        (subject_name(each.unit.subject), each.key) for each in found.keyed
    )


def changed(
    keying: Keying, *, root: Path | Planted, edits: Mapping[str, str]
) -> FrozenList[str]:
    planted = root if isinstance(root, Planted) else Planted(root=root)
    first = opened(planted.root / planted.project, root=planted.root)
    assert isinstance(first, Opened)
    before = keys_of(first, keying=keying, planted=planted)
    write(planted.root, files=edits)
    fresh = first.keys.refreshed()
    assert isinstance(fresh, Keys)
    after = keys_of(
        Opened(keys=fresh, part=first.part), keying=keying, planted=planted
    )
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(name for name, old in before.items() if after.get(name) != old)
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tracked_project(tmp_path, files=SOURCES)


def edited(
    path: str, *, old: str, new: str, files: Mapping[str, str] = SOURCES
) -> FrozenOrderedDict[str, str]:
    text = files.get(path, "")
    assert old in text
    return FrozenOrderedDict({path: text.replace(old, new)})


def test_a_format_key_follows_its_file_and_the_format_settings(
    root: Path,
) -> None:
    assert changed(
        keyings.FORMAT,
        root=root,
        edits=edited("src/a.py", old="return 1", new="return 10"),
    ) == ("src/a.py",)
    assert (
        changed(
            keyings.FORMAT,
            root=root,
            edits=edited("pyproject.toml", old='["E"]', new='["E", "F"]'),
        )
        == ()
    )
    assert changed(
        keyings.FORMAT,
        root=root,
        edits=edited("pyproject.toml", old="80", new="90"),
    ) == ("src/a.py", "src/b.py")


def test_a_lint_key_follows_its_body_and_its_module_imports(root: Path) -> None:
    assert changed(
        keyings.LINT,
        root=root,
        edits=edited("src/a.py", old="return 2", new="return 20"),
    ) == ("src/a.py::g",)
    assert (
        changed(
            keyings.LINT,
            root=root,
            edits=edited("src/a.py", old="import os", new="import sys"),
        )
        == A
    )


def test_lint_keys_skip_format_settings_and_other_files_ignores(
    root: Path,
) -> None:
    assert (
        changed(
            keyings.LINT,
            root=root,
            edits=edited("pyproject.toml", old='"double"', new='"single"'),
        )
        == ()
    )
    assert (
        changed(
            keyings.LINT,
            root=root,
            edits=edited("pyproject.toml", old='["E402"]', new='["E731"]'),
        )
        == B
    )


def test_an_exception_entry_reaches_only_the_file_it_names(root: Path) -> None:
    assert (
        changed(
            keyings.SOURCED,
            root=root,
            edits=edited(
                "exceptions.toml", old='reason = "b"', new='reason = "c"'
            ),
        )
        == B
    )


def test_the_pure_list_reaches_purity_but_not_structure(root: Path) -> None:
    edits = edited(
        "pyproject.toml",
        old="[tool.vulture]",
        new='[tool.standards]\npure = ["a"]\n\n[tool.vulture]',
    )
    purity = keyings.purity(context(root))
    assert changed(purity, root=root, edits=edits) == (*A, *B)
    assert changed(keyings.SOURCED, root=root, edits=edits) == ()


def test_type_settings_reach_types_but_not_lint(root: Path) -> None:
    edits = edited("pyproject.toml", old='"strict"', new='"standard"')
    assert changed(keyings.TYPES, root=root, edits=edits) == (*A, *B)
    assert changed(keyings.LINT, root=root, edits=edits) == ()


def test_unused_keys_follow_vulture_settings_and_kept_names(root: Path) -> None:
    assert changed(
        keyings.UNUSED,
        root=root,
        edits=edited("pyproject.toml", old="= 60", new="= 80"),
    ) == (*A, *B)
    assert changed(
        keyings.UNUSED,
        root=root,
        edits=edited("exceptions.toml", old='["kept"]', new='["other"]'),
    ) == (*A, *B)


def test_a_new_caller_reaches_the_unused_key_of_what_it_calls(
    root: Path,
) -> None:
    calling = A_SOURCE.replace("return 2", "return h()")
    assert changed(
        keyings.UNUSED,
        root=root,
        edits=FrozenOrderedDict({"src/a.py": f"from b import h\n{calling}"}),
    ) == ("src/a.py::<toplevel>", "src/a.py::g", "src/b.py::h")


APP: Final = """\
[project]
name = "app"
dependencies = ["dep", "lib"]

[tool.uv.sources]
dep = { path = "../dep" }
lib = { git = "https://example.com/lib.git" }
"""
DEP: Final = """\
[project]
name = "dep"

[tool.ruff]
line-length = 80

[tool.importlinter]
root_package = "dep"

[tool.standards]
pure = ["dep.core"]
"""
LOCK: Final = """\
version = 1

[[package]]
name = "lib"
version = "1.0"
source = { git = "https://example.com/lib.git#aaaa" }

[[package]]
name = "other"
version = "1.0"
"""
WORKSPACE: Final = FrozenOrderedDict({
    "app/pyproject.toml": APP,
    "app/uv.lock": LOCK,
    "app/src/a.py": A_SOURCE,
    "dep/pyproject.toml": DEP,
    "dep/src/dep/core.py": B_SOURCE,
})
APP_A: Final = FrozenList((
    "app/src/a.py::<toplevel>",
    "app/src/a.py::f",
    "app/src/a.py::g",
))


@pytest.fixture
def workspace(tmp_path: Path) -> Planted:
    return Planted(
        root=tracked_project(tmp_path, files=WORKSPACE),
        project="app",
        paths=FrozenList(("app/src/a.py",)),
    )


@pytest.mark.parametrize(
    ("path", "old", "new"),
    FrozenList((
        ("dep/pyproject.toml", '"dep.core"', '"dep.other"'),
        ("dep/pyproject.toml", 'root_package = "dep"', 'root_package = "d"'),
        ("app/uv.lock", "#aaaa", "#bbbb"),
    )),
)
def test_a_dependencys_declared_core_reaches_purity_in_its_dependents(
    workspace: Planted, path: str, old: str, new: str
) -> None:
    edits = edited(path, old=old, new=new, files=WORKSPACE)
    purity = keyings.purity(context(workspace.root / workspace.project))
    assert changed(purity, root=workspace, edits=edits) == APP_A


@pytest.mark.parametrize(
    ("path", "old", "new"),
    FrozenList((
        ("dep/pyproject.toml", "80", "90"),
        (
            "app/uv.lock",
            'name = "other"\nversion = "1.0"',
            'name = "other"\nversion = "2.0"',
        ),
    )),
)
def test_the_rest_of_a_dependency_leaves_purity_alone(
    workspace: Planted, path: str, old: str, new: str
) -> None:
    edits = edited(path, old=old, new=new, files=WORKSPACE)
    purity = keyings.purity(context(workspace.root / workspace.project))
    assert changed(purity, root=workspace, edits=edits) == ()


APP_MODULE: Final = """\
from imported.lib import g


def f() -> int:
    return g() + 1
"""
OTHER_MODULE: Final = """\
from typing import Final

from imported.lib import g

VALUE: Final = g()


def k() -> int:
    return VALUE
"""
TYPED_MODULE: Final = """\
from imported import lib


def h() -> int:
    return lib.g()
"""
IMPORTED: Final = FrozenOrderedDict({
    "pyproject.toml": '[project]\nname = "imported"\nversion = "0.1.0"\n',
    "src/imported/__init__.py": "",
    "src/imported/lib.py": "def g() -> int:\n    return 1\n",
    "src/imported/app.py": APP_MODULE,
    "src/imported/other.py": OTHER_MODULE,
    "src/imported/typed.py": TYPED_MODULE,
})
IMPORTERS: Final = FrozenList((
    "src/imported/app.py",
    "src/imported/other.py",
    "src/imported/typed.py",
))


def test_a_signature_change_rekeys_the_types_of_every_importer(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=IMPORTED)
    moved = changed(
        keyings.TYPES,
        root=Planted(root=root, paths=IMPORTERS),
        edits=edited(
            "src/imported/lib.py", old="-> int", new="-> str", files=IMPORTED
        ),
    )

    assert moved == (
        "src/imported/app.py::f",
        "src/imported/other.py::VALUE",
        "src/imported/other.py::k",
        "src/imported/typed.py::h",
    )
