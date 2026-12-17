from enum import Enum, auto
from pathlib import PurePosixPath

import pytest
from checks.base.comments import Comment
from checks.rules.repository.policy import is_source
from std.collections import FrozenList

from standards_python.rules.drift import PYTHON
from standards_python.rules.policy import parse


def found(file: PurePosixPath, text: str) -> FrozenList[Comment]:
    return parse(file.as_posix(), text=text).comments


class FileKind(Enum):
    SOURCE = auto()
    OTHER = auto()


@pytest.mark.parametrize(
    ("file", "kind"),
    FrozenList((
        (PurePosixPath("a.py"), FileKind.SOURCE),
        (PurePosixPath("a.pyw"), FileKind.SOURCE),
        (PurePosixPath("a.pyi"), FileKind.OTHER),
    )),
)
def test_is_source(file: PurePosixPath, *, kind: FileKind) -> None:
    assert is_source(PYTHON, file=file) is (kind is FileKind.SOURCE)


def test_python_comments_and_docstrings() -> None:
    text = (
        '"""Module."""\n'
        "x = '# not a comment'  # a comment\n"
        "class A:\n"
        "    '''Class.'''\n"
        "    async def f(self):\n"
        '        """Method."""\n'
        "        y = 1\n"
        '        "not a docstring"\n'
        "# last\n"
    )
    assert found(PurePosixPath("a.py"), text) == (
        Comment(line=1, kind="docstring", text='"""Module."""'),
        Comment(line=2, kind="line", text="# a comment"),
        Comment(line=4, kind="docstring", text="'''Class.'''"),
        Comment(line=6, kind="docstring", text='"""Method."""'),
        Comment(line=9, kind="line", text="# last"),
    )


def test_python_that_does_not_parse_has_no_docstrings() -> None:
    assert found(
        PurePosixPath("a.py"), '"""Doc."""\nx = = 1\ny = 2  # c\n'
    ) == (Comment(line=3, kind="line", text="# c"),)


def test_a_python_shebang_is_no_comment() -> None:
    assert found(
        PurePosixPath("a.py"), "#!/usr/bin/env python\nx = 1  # c\n"
    ) == (Comment(line=2, kind="line", text="# c"),)


def test_a_python_docstring_keeps_all_its_lines() -> None:
    assert found(PurePosixPath("a.py"), '"""Doc.\n\nMore."""\n') == (
        Comment(line=1, kind="docstring", text='"""Doc.\n\nMore."""'),
    )
