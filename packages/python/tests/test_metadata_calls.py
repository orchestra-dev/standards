from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available, project_index
from standards_python.rules import std_api, symbol_rules

STEPS: Final = """\
file_stat = Pipeline(observed)
link_stat = Pipeline(linked)
file_size = file_stat >> size
file_kind = file_stat >> kind
"""
CONFIGURED: Final = """\
def file_stat(*, follow_symlinks): ...
file_size = file_stat(follow_symlinks=True) >> size
file_kind = file_stat(follow_symlinks=True) >> kind
"""
FUNCTIONS: Final = """\
def file_kind(path): ...
def file_size(path): ...
def file_stat(path, *, follow_symlinks): ...
"""
IMPORTS: Final = """\
import std.files as fs
from std.files import file_size as size, file_stat as inspect, file_kind
"""


def reports(root: Path, text: str, *, api: str = STEPS) -> Iterator[str]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/files.py": api,
        }),
    )
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({PurePosixPath("app.py"): IMPORTS + text}),
        exceptions=load(""),
        index=project_index(root),
        policy=symbol_rules.Policy(provided=provided),
    )
    return (
        f.message
        for f in outcome.findings
        if f.rule == "file-metadata-pipeline"
    )


@pytest.mark.parametrize(
    "text",
    FrozenList(
        "size(path)",
        "file_kind(folder)",
        "inspect(link, follow_symlinks=False)",
        "link >> inspect(follow_symlinks=False)",
        "fs.link_stat(link)",
        "fs.file_stat(path=link, follow_symlinks=False)",
        "fs.file_size(path)",
        "alias = fs.file_kind\nalias(folder)",
        "async def regular(path): return await fs.file_kind(path)",
    ),
)
def test_retired_metadata_calls_use_the_configured_link_policy(
    tmp_path: Path,
    text: str,
) -> None:
    [message] = reports(tmp_path, text)
    assert "path >> file_size" in message
    assert "path >> file_kind" in message
    assert "path >> link_stat" in message
    assert "OSError" in message


def test_an_older_pin_accepts_the_original_calls(tmp_path: Path) -> None:
    code = "size(path), file_kind(path), inspect(path, follow_symlinks=True)"
    assert not FrozenList.of(reports(tmp_path, code, api=FUNCTIONS))


def test_a_pin_with_a_configured_stat_accepts_its_calls(tmp_path: Path) -> None:
    code = "link >> inspect(follow_symlinks=False)"
    assert not FrozenList.of(reports(tmp_path, code, api=CONFIGURED))


def test_metadata_compositions_and_shadowed_calls_are_valid(
    tmp_path: Path,
) -> None:
    code = """\
from vendor import file_size
identify = fs.link_stat >> fingerprint
one = link >> identify
two = stream >> file_kind
three = name >> size
four = path >> fs.file_stat
five = published[write(bytes)](size)
def shadow(size, fs):
    return size(path), fs.file_kind(path), file_size(path)
"""
    assert not FrozenList.of(reports(tmp_path, code))
