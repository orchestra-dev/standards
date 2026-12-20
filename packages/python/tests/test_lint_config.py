from typing import Final
lazy from pathlib import Path

import pytest
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from standards_testkit.worktrees import repository, write
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from standards_python.languages.python import lint_configs

RUNTIME: Final = '[tool.standards]\nrole = "runtime"\n'


def test_role_is_read_from_the_project_root_for_part_lint(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": RUNTIME,
            "component/pyproject.toml": '[project]\nname = "component"\n',
        }),
    )
    given = context(root / "component")
    assert ok(lint_configs(given, sources=())).policy.role == "runtime"
    write(root, files=FrozenOrderedDict.of({"pyproject.toml": ""}))
    assert ok(lint_configs(given, sources=())).policy.role is None


@pytest.mark.parametrize(
    ("file", "document"),
    FrozenList((
        ("pyproject.toml", '[tool.standards]\nrole = "other"\n'),
        ("component/pyproject.toml", RUNTIME),
    )),
)
def test_lint_rejects_invalid_runtime_role(
    file: str,
    document: str,
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "component/pyproject.toml": "",
            file: document,
        }),
    )
    found = lint_configs(context(root / "component"), sources=())
    assert isinstance(found, Err)
