from ast import parse
from pathlib import PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList

from standards_python.rules.direct_io import io_judge, scanned_file
lazy from standards_python.rules.source import Finding

FILE: Final = PurePosixPath("src/app/shell/store.py")
IMPORTS: Final = """\
from pathlib import Path as Local
from io import open as opened
from os import replace as publish
from tempfile import NamedTemporaryFile as stage

def save(path: Local, data):
"""
STAGED: Final = """\
    with stage(dir=path.parent, delete=False) as pending:
        pending.write(data)
    Local(pending.name).replace(path)
"""


def detected(body: str) -> FrozenList[Finding]:
    tree = parse(IMPORTS + body)
    judge = io_judge(tree)
    return FrozenList(scanned_file(tree, path=FILE, judge=judge))


@pytest.mark.parametrize(
    ("manager", "expected"),
    FrozenList((
        ('path.open("a", encoding="utf-8")', 'write(str, mode="append")'),
        ('path.open(mode="xb")', 'write(bytes, mode="exclusive")'),
        ('opened(path, "ab")', 'write(bytes, mode="append")'),
        ('open(path, mode="xt")', 'write(str, mode="exclusive")'),
        ('Local("marker").open("x")', 'write(str, mode="exclusive")'),
    )),
)
def test_a_single_write_keeps_its_publication_mode(
    manager: str,
    expected: str,
) -> None:
    (finding,) = detected(
        f"    with {manager} as output:\n        _ = output.write(data)\n"
    )
    assert finding.scope == "direct-io"
    assert finding.line == 7
    assert expected in finding.message
    if "append" in expected:
        assert "newline" in finding.message
        assert "partial" in finding.message
    else:
        assert "FileExistsError" in finding.message


@pytest.mark.parametrize(
    ("mode", "kind", "publication"),
    FrozenList((
        ("", "bytes", "Local(pending.name).replace(path)"),
        (
            'mode="w", encoding="utf-8", ',
            "str",
            "_ = Local(pending.name).replace(path)",
        ),
        ('"wb", ', "bytes", "publish(pending.name, path)"),
    )),
)
def test_staging_next_to_the_destination_reports_one_replacement(
    mode: str,
    kind: str,
    publication: str,
) -> None:
    code = (
        "    if data:\n"
        f"        with stage({mode}dir=path.parent, delete=False) as pending:\n"
        "            _ = pending.write(data)\n"
        f"        {publication}\n"
    )
    (finding,) = detected(code)
    assert finding.scope == "direct-io"
    assert finding.line == 8
    assert f'write({kind}, mode="replace")' in finding.message
    assert "ownership" in finding.message
    assert "durability" in finding.message


@pytest.mark.parametrize(
    "body",
    FrozenList((
        '    with path.open("wb") as out:\n        out.write(data)\n',
        "    with path.open(mode) as out:\n        out.write(data)\n",
        '    with path.open("a+") as out:\n        out.write(data)\n',
        '    with path.open("a") as out:\n        other.write(data)\n',
        '    with path.open("a") as out:\n        out.write(data)\n        out.flush()\n',
        '    with path.open("a") as out:\n        for row in data:\n            out.write(row)\n',
        '    with path.open("xb") as out:\n        size = out.write(data)\n',
        '    with path.open("xb") as out:\n        out.write(data)\n        os.fsync(out.fileno())\n',
        '    with path.open("a", encoding="latin1") as out:\n        out.write(data)\n',
        '    with path.open("a", opener=secure) as out:\n        out.write(data)\n',
        '    with path.open("a", **options) as out:\n        out.write(data)\n',
        "    path.rename(directory)\n",
        "    path.replace(directory)\n",
        STAGED.replace("delete=False", "delete=True"),
        STAGED.replace("dir=path.parent", "dir=other.parent"),
        STAGED.replace("pending.name", "other.name"),
        STAGED.replace("replace(path)", "replace(other)"),
        STAGED.replace(
            "    Local", "    os.chmod(pending.name, mask)\n    Local"
        ),
        STAGED.replace("    Local", "    another_step()\n    Local"),
        STAGED.replace("delete=False", "mode=mode, delete=False"),
    )),
)
def test_general_io_does_not_imply_a_publication_mode(body: str) -> None:
    found = detected(body)
    assert found
    assert all('mode="' not in finding.message for finding in found)


def test_plain_writes_and_other_writers_keep_their_behaviour() -> None:
    (finding,) = detected("    path.write_text(data)\n")
    assert "write(str)" in finding.message
    body = """\
    from std.files import write
    with other.open("a") as stream:
        stream.write(data)
    return data >> write(str, mode="append") >> path
"""
    assert not detected(body)


def test_an_append_does_not_hide_an_independent_operation() -> None:
    body = """\
    with path.open("a") as stream:
        stream.write(data)
    path.replace(other)
"""
    append, moved = detected(body)
    assert 'mode="append"' in append.message
    assert "pathlib.Path.replace" in moved.message
    assert 'mode="' not in moved.message
