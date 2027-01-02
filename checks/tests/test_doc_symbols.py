from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import ok
from standards_testkit.worktrees import write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from checks.languages.documentation import link_texts, linked, linked_digest
from checks.rules.docs.doc_links import scope_of
lazy from checks.rules.docs.doc_links import Scope

ROOT: Final = PurePosixPath()


def test_paths_commands_rules_placeholders_and_foreign_names_stay_out(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": """\
Use `demo.parse`, `src/demo.py`, `demo.py`, `demo.html`, `demo.pyw`, `uv run checks`, `no-unused-import`,
`<name>`, `demo.<name>`, `demo.for`, `demo.parse(value)`, `demo..old`, `other.old()`.

```md
`demo.removed`
```
""",
        "src/demo.py": "def parse(): ...\n",
        "src/other_unread.py": "broken (",
        "assets/demo.html": "example",
        "tools/demo.pyw": "print(1)",
    })
    write(tmp_path, files=files)
    scope = scope_of(map(PurePosixPath, files), prefix=ROOT)
    [found] = ok(tmp_path >> link_texts(scope=scope) > runtime.run).references
    assert found.content == "demo.parse"
    assert ok(linked(tmp_path, scope=scope) > runtime.run).status == 0


def test_only_the_part_owning_the_document_reports_its_missing_symbols(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "Use `demo.widget`, `demo.widget.Item` or `demo.widget.Item.load()`.\n",
        "part/docs/guide.md": "One\n\n[a](guide.md\n'link')\n`demo.widget.Item.gone()`\n",
        "part/demo/__init__.py": "",
        "part/demo/widget.pyw": "class Item:\n    async def load(self): ...\n",
    })
    write(tmp_path, files=files)
    part = PurePosixPath("part")
    paths = FrozenList.of(map(PurePosixPath, files))
    parts = (ROOT, part)
    root = scope_of(paths, prefix=ROOT, parts=parts)
    nested = scope_of(paths, prefix=part, parts=parts)
    assert ok(linked(tmp_path, scope=root) > runtime.run).status == 0
    assert ok(linked(tmp_path, scope=nested) > runtime.run).lines == (
        "docs/guide.md:5: `demo.widget.Item.gone()`; fix: name an existing Python definition or update the example",
        "Found 1 issues",
    )


def test_a_python_source_and_a_path_can_each_go_missing(tmp_path: Path) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "`demo.removed` and `gone.py`\n",
        "demo.py": "def parse(): ...\n",
    })
    write(tmp_path, files=files)
    scope = scope_of(map(PurePosixPath, files), prefix=ROOT)
    path, symbol, summary = ok(
        linked(tmp_path, scope=scope) > runtime.run
    ).lines
    assert "`gone.py`" in path
    assert "`demo.removed`" in symbol
    assert summary == "Found 2 issues"


def unavailable(root: Path, *, scope: Scope) -> str:
    digest = linked_digest(root, scope=scope) > runtime.run
    judgement = linked(root, scope=scope) > runtime.run
    assert isinstance(digest, Err)
    assert isinstance(judgement, Err)
    assert judgement.error == digest.error
    assert judgement.error.message.startswith("Python symbol index unavailable")
    return judgement.error.message


@pytest.mark.parametrize("contents", FrozenList(b"def parse(:", b"\xff"))
def test_an_unreadable_dependency_prevents_a_reusable_key(
    tmp_path: Path,
    contents: bytes,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "`demo.parse`\n",
        "demo/__init__.py": "from .api import parse\n",
        "demo/api.py": "def parse(): ...\n",
    })
    write(tmp_path, files=files)
    scope = scope_of(map(PurePosixPath, files), prefix=ROOT)
    assert ok(linked_digest(tmp_path, scope=scope) > runtime.run)
    module = tmp_path / "demo/api.py"
    _ = module.write_bytes(contents)
    assert "demo/api.py" in unavailable(tmp_path, scope=scope)
    module.unlink()
    assert "demo/api.py is missing" in unavailable(tmp_path, scope=scope)


def test_ambiguous_names_across_parts_prevent_a_reusable_key(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "`demo.parse`\n",
        "src/demo.py": "def parse(): ...\n",
        "a/src/demo.py": "",
    })
    write(tmp_path, files=files)
    scope = scope_of(
        map(PurePosixPath, files), prefix=ROOT, parts=(ROOT, PurePosixPath("a"))
    )
    assert "ambiguous module demo" in unavailable(tmp_path, scope=scope)


def test_an_unrelated_definition_keeps_the_recorded_document_key(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "`demo.parse`\n",
        "demo.py": "def parse(): ...\n",
        "other.py": "def first(): ...\n",
    })
    write(tmp_path, files=files)
    scope = scope_of(map(PurePosixPath, files), prefix=ROOT)
    before = ok(linked_digest(tmp_path, scope=scope) > runtime.run)
    write(
        tmp_path,
        files=FrozenOrderedDict.of({"other.py": "def second(): ...\n"}),
    )
    assert ok(linked_digest(tmp_path, scope=scope) > runtime.run) == before


def test_namespace_packages_can_own_qualified_definitions(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "README.md": "Use `demo.nested.api.parse()` and `demo.nested.api.decode`.\n",
        "src/demo/nested/api.py": "def parse(): ...\n",
    })
    write(tmp_path, files=files)
    scope = scope_of(map(PurePosixPath, files), prefix=ROOT)
    found, stale = ok(
        tmp_path >> link_texts(scope=scope) > runtime.run
    ).references
    assert found.definition == "src/demo/nested/api.py:1:parse"
    assert stale.definition is None
