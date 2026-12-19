from ast import parse
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.host_paths import findings
from standards_python.rules.symbol_rules import run

HEADER: Final = """\
import io
import os
from pathlib import Path, PurePosixPath as TreeName, PureWindowsPath
from std.files import read_bytes as load
from std.record import record

type Entry = TreeName


@record
class Rule:
    config: Entry


def use(root: Path, name: TreeName, rule: Rule, native: PureWindowsPath):
"""


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "open(name)",
        "open(file=name)",
        "os.stat(name)",
        "os.path.exists(name)",
        "io.open(name)",
        "load(Path(name))",
        "os.rename(root, name)",
        "load(rule.config)",
        "load(native)",
        "open(name / 'file')",
        "load(name.with_suffix('.txt'))",
        "os.path.samefile(root, name)",
        "root.rename(name)",
        "Path('old').rename(name)",
        "root.replace(target=rule.config)",
        "(root / 'old').samefile(name)",
        "Path(name / 'child').read_bytes()",
        "load(TreeName('folder/file'))",
        "Path(name).read_text()",
        "Path(rule.config).parent.glob('*.yml')",
        "name.is_file()",
    )),
)
def test_pure_paths_cannot_stand_in_for_host_files(expression: str) -> None:
    tree = parse(f"{HEADER}    return {expression}\n")
    kinds = indexed(tree, PurePosixPath("consumer.py"), root=Path.cwd())
    (found,) = findings(tree, kinds=kinds)
    assert found.scope == "host-filesystem-path"
    assert found.line == len(HEADER.splitlines()) + 1
    assert "`Path`" in found.message
    assert "root /" in found.message


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "load(root / rule.config)",
        "(root / name).read_text()",
        "load(root)",
        "root.joinpath(name).read_text()",
        "root.rename(root / name)",
        "load(root / name.parent)",
        "load(Path(root / name))",
        "'text'.replace('suffix', name)",
        "name.with_suffix('.txt')",
        "name.with_name('new')",
        "load(Path('output.txt'))",
        "Path(root, name).stat()",
        "name.as_posix()",
        "name.relative_to('src')",
        "name.parent / 'rules'",
        "Path(name)",
        "os.path.join(root, name)",
        "os.fspath(name)",
        "open(root, mode=name.name)",
    )),
)
def test_repository_names_are_portable_until_located(expression: str) -> None:
    tree = parse(f"{HEADER}    return {expression}\n")
    kinds = indexed(tree, PurePosixPath("consumer.py"), root=Path.cwd())
    assert not FrozenList(findings(tree, kinds=kinds))


def test_local_lookalikes_and_shadowed_bindings_are_not_files() -> None:
    tree = parse("""
from pathlib import PurePosixPath
from std.files import read_bytes

def consume(name: PurePosixPath, open, read_bytes):
    return open(name), read_bytes(name)

def use(name: PurePosixPath):
    name = resolved()
    return read_bytes(name)

class PureWindowsPath:
    def is_file(self): ...

def local(path: PureWindowsPath):
    return path.is_file()
""")
    kinds = indexed(tree, PurePosixPath("consumer.py"), root=Path.cwd())
    assert not FrozenList(findings(tree, kinds=kinds))


def test_only_the_named_host_path_exception_is_used(tmp_path: Path) -> None:
    file = PurePosixPath("reader.py")
    source = """\
from pathlib import PurePosixPath
from std.files import read_bytes


def supplied(name: PurePosixPath):
    return read_bytes(name)


def missing(name: PurePosixPath):
    return read_bytes(name)
"""
    exception = entry("reader.py", rule="host-filesystem-path")
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({file: source}),
        exceptions=load(exception + 'names = ["supplied"]\n'),
        index=partial(indexed, root=tmp_path),
    )
    assert FrozenList(
        (found.path, found.line, found.rule) for found in outcome.findings
    ) == ((file, 10, "host-filesystem-path"),)
