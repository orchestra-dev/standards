from pathlib import Path
from sys import executable
from typing import Final

import pytest
from checks.plan import reads
from checks.runtime.holds import Claiming, Opened, claims_of, keyed, opened
from checks.runtime.process import run
from librarian.core.tree import SEPARATOR, File
from librarian.shell.interfaces.library import Keys
from standards_testkit.shells import committed
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages import keyings
from standards_python.languages.python import RECORDER

APP: Final = """\
import sys


def dispatch(name):
    return getattr(sys.modules[__name__], name)()


def f():
    return 1


def g():
    return 2
"""
SOURCES: Final = FrozenOrderedDict({
    "app.py": APP,
    "tests/test_a.py": (
        'import app\n\n\ndef test_f():\n    assert app.dispatch("f") == 1\n'
    ),
    "tests/test_b.py": (
        "import app\n\n\ndef test_g():\n    assert app.g() == 2\n"
    ),
    "tests/helpers.py": "VALUE = 1\n",
})
EDITED: Final = FrozenOrderedDict({
    "app.py": APP.replace("return 1", "return 1.0")
})


@pytest.fixture
def root(tmp_path: Path) -> Path:
    assert committed(tmp_path, files=SOURCES)
    return tmp_path


def recorded(root: Path) -> None:
    done = run(
        executable, "-m", "pytest", "-q", "-p", RECORDER, "tests", cwd=str(root)
    )
    assert done.returncode == 0, done.stdout


def units_of(library: Opened) -> FrozenOrderedDict[str, str]:
    files = FrozenList(
        node
        for path, node in library.keys.tree.nodes.items()
        if isinstance(node, File)
        and keyings.collected_test(SEPARATOR.join(path.parts))
    )
    found = keyed(
        claims_of(
            Claiming(
                check="python test", keying=keyings.TESTS, checkers=FrozenList()
            ),
            library=library,
            files=files,
            pins=FrozenOrderedDict(),
        ),
        keys=library.keys,
    )
    return FrozenOrderedDict(
        (str(file.path), each.key)
        for each in found.keyed
        if isinstance(subject := each.unit.subject, reads.TestFile)
        for file in (subject.file,)
    )


def changed_after_edit(root: Path) -> FrozenList[str]:
    first = opened(root, root=root)
    assert isinstance(first, Opened)
    before = units_of(first)
    write(root, files=EDITED)
    fresh = first.keys.refreshed()
    assert isinstance(fresh, Keys)
    after = units_of(Opened(keys=fresh, part=first.part))
    assert FrozenList(before) == ("tests/test_a.py", "tests/test_b.py")
    assert after.keys() == before.keys()
    return FrozenList(
        sorted(path for path, key in before.items() if after.get(path) != key)
    )


def test_an_edited_function_rekeys_only_the_test_file_that_ran_it(
    root: Path,
) -> None:
    recorded(root)
    assert changed_after_edit(root) == ("tests/test_a.py",)


def test_without_a_recording_a_test_file_is_keyed_by_what_it_names(
    root: Path,
) -> None:
    assert not changed_after_edit(root)
