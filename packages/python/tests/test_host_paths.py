from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import indexed
from standards_python.rules.host_paths import findings
from standards_python.rules.symbol_rules import run
from tests.symbols import in_memory

HEADER: Final = """\
import io
import os
from pathlib import Path, PurePosixPath as TreeName, PureWindowsPath
from std.files import read as load, write, file_stat, resolved_path
from std.files import file_kind as kind, file_size, file_stat as metadata
from std.files import file_lines as rows, published
from std.stream import streamed
from std.codec import Json
import std.files as files
from std.record import record

type Entry = TreeName
identify = metadata(follow_symlinks=True) >> fingerprint
size = file_size
inspect_size = size >> render


@record
class Rule:
    config: Entry


def use(root: Path, name: TreeName, rule: Rule, native: PureWindowsPath):
"""


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "name >> files.read(Json(Config))",
        "file_stat(rule.config, follow_symlinks=False)",
        "files.renamed(root, to=name)",
        "files.renamed(name, to=root)",
        "files.file_lines(name)",
        "rows(rule.config, block_size=512)",
        "name >> (load(bytes) >> decode(Utf8))",
        "name >> (load(bytes) >> write(bytes) >> root)",
        "name >> resolved_path",
        "name >> kind",
        "rule.config >> files.file_size",
        "name >> metadata(follow_symlinks=False)",
        "name >> identify",
        "name >> inspect_size",
        "name >> (file_size >> render)",
        "name >> files.unlinked",
        "name >> files.shared()",
        "payload >> write(bytes) >> name",
        "config >> files.write(Json(Config)) >> rule.config",
        "write(bytes, mode='exclusive') >> native",
        "content >> (write(bytes) >> name)",
        "name >> load(bytes) >> write(bytes) >> root",
        "open(name)",
        "open(file=name)",
        "os.stat(name)",
        "os.path.exists(name)",
        "io.open(name)",
        "Path(name) >> load(bytes)",
        "os.rename(root, name)",
        "rule.config >> load(bytes)",
        "native >> load(bytes)",
        "open(name / 'file')",
        "name.with_suffix('.txt') >> load(bytes)",
        "os.path.samefile(root, name)",
        "root.rename(name)",
        "Path('old').rename(name)",
        "root.replace(target=rule.config)",
        "(root / 'old').samefile(name)",
        "Path(name / 'child').read_bytes()",
        "TreeName('folder/file') >> load(bytes)",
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
        "root / rule.config >> load(bytes)",
        "root / name >> file_stat(follow_symlinks=False)",
        "root / name >> kind",
        "files.file_lines(root / name)",
        "rows(root / rule.config, block_size=512)",
        "streamed(paths) >> file_size",
        "published[write(bytes)](file_size)",
        "root >> identify",
        "root >> inspect_size",
        "(root / name).read_text()",
        "root >> load(bytes)",
        "root.joinpath(name).read_text()",
        "root.rename(root / name)",
        "root / name.parent >> load(bytes)",
        "Path(root / name) >> load(bytes)",
        "'text'.replace('suffix', name)",
        "name.with_suffix('.txt')",
        "name.with_name('new')",
        "Path('output.txt') >> load(bytes)",
        "Path(root, name).stat()",
        "name.as_posix()",
        "name.relative_to('src')",
        "name.parent / 'rules'",
        "Path(name)",
        "os.path.join(root, name)",
        "os.fspath(name)",
        "open(root, mode=name.name)",
        "name >> write(bytes) >> root",
        "write(name) >> root",
        "root >> load(name)",
        "root >> load(bytes) >> write(bytes) >> root / name",
        "name >> shift(bytes)",
        "count >> name",
    )),
)
def test_repository_names_are_portable_until_located(expression: str) -> None:
    tree = parse(f"{HEADER}    return {expression}\n")
    kinds = indexed(tree, PurePosixPath("consumer.py"), root=Path.cwd())
    assert not FrozenList(findings(tree, kinds=kinds))


def test_local_lookalikes_and_shadowed_bindings_are_not_files() -> None:
    tree = parse("""
from pathlib import PurePosixPath
from std.files import read, write, file_kind, file_stat

def details(name: PurePosixPath, file_kind, file_stat):
    return name >> file_kind, name >> file_stat(follow_symlinks=True)

def consume(name: PurePosixPath, open, read, write):
    return open(name), name >> read(bytes), content >> write(bytes) >> name

def use(name: PurePosixPath):
    name = resolved()
    return name >> read(bytes)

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
from std.files import read, write


def supplied(name: PurePosixPath):
    return name >> read(bytes)


def missing(name: PurePosixPath):
    return name >> read(bytes)
"""
    exception = entry("reader.py", rule="host-filesystem-path")
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({file: source}),
        exceptions=load(exception + 'names = ["supplied"]\n'),
        selection=in_memory(tmp_path),
    ).outcome()
    assert FrozenList(
        (found.path, found.line, found.rule) for found in outcome.findings
    ) == ((file, 10, "host-filesystem-path"),)


def test_named_file_steps_keep_the_source_and_destination_roles() -> None:
    source = (
        HEADER
        + """    ingest = load(bytes)
    save = write(bytes)
    input_work = name >> ingest
    output_work = save >> native
    return input_work >> output_work
"""
    )
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("consumer.py"), root=Path.cwd())
    assert FrozenList(item.line for item in findings(tree, kinds=kinds)) == (
        len(HEADER.splitlines()) + 3,
        len(HEADER.splitlines()) + 4,
    )
