from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from standards_testkit.worktrees import repository, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err

from standards_python.languages.python import lint_configs
from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    policy_findings,
)
from standards_python.rules.tool_output import RuffViolation
lazy from standards_python.rules.pyproject import ProjectRole

SOURCE: Final = """\
import pickle as wire, dill
from pickle import loads as decode_wire
from copy import copy as shallow, deepcopy as deep
from copyreg import pickle as register
from jsonpickle import decode
from typing import cast

wire.loads(b"wire"); dill.loads(b"wire")
decode_wire(b"wire"); decode(b"wire")
shallow(None)
deep(None)
register(int, repr)
def local(wire):
    return wire.loads(b"wire")
undefined()
"""
SECURITY: Final = FrozenList((
    ("S403", 1, 8),
    ("S403", 1, 24),
    ("S403", 2, 6),
    ("S301", 8, 1),
    ("S301", 8, 22),
    ("S301", 9, 1),
    ("S301", 9, 23),
    ("F821", 15, 1),
))
BANNED: Final = FrozenList((
    ("pickle", 1, 8),
    ("pickle", 2, 1),
    ("copy", 3, 1),
    ("copyreg", 4, 1),
    ("typing.cast", 6, 20),
))
RUNTIME: Final = '[tool.standards]\nrole = "runtime"\n'


def diagnostics(path: PurePosixPath) -> FrozenList[RuffViolation]:
    return FrozenList((
        *(
            RuffViolation(
                path=path,
                line=row,
                column=column,
                code="TID251",
                name="banned-api",
                message=f"`{name}` is banned: example",
            )
            for name, row, column in BANNED
        ),
        *(
            RuffViolation(
                path=path,
                line=row,
                column=column,
                code=code,
                name=None,
                message="fixture",
            )
            for code, row, column in SECURITY
        ),
    ))


@pytest.mark.parametrize(
    ("location", "role"),
    FrozenList((
        ("src/app/api.py", None),
        ("tests/test_api.py", None),
        ("src/app/shell.py", None),
        ("src/app/api.py", "runtime"),
        ("src/app/shell.py", "runtime"),
    )),
)
def test_copy_policy_keeps_other_lint(
    location: str,
    role: ProjectRole | None,
    tmp_path: Path,
) -> None:
    path = PurePosixPath(location)
    original = diagnostics(path)
    shell: FrozenOrderedSet[PurePosixPath] = (
        FrozenOrderedSet((path,))
        if path.stem == "shell"
        else FrozenOrderedSet()
    )
    found = FrozenList(
        policy_findings(
            original,
            policy=ApiPolicy(role=role, shell=shell),
            root=tmp_path,
            sources=FrozenOrderedDict.of({path: SOURCE}),
            probe=Probe.ACTIVE,
        )
    )
    shell_omissions = (("TID251", 6, 20),) if shell else ()
    runtime_omissions = (
        (
            ("TID251", 1, 8),
            ("TID251", 2, 1),
            ("TID251", 3, 1),
            ("TID251", 4, 1),
            ("S301", 8, 1),
            ("S301", 9, 1),
        )
        if role == "runtime"
        else ()
    )
    omitted = (
        ("S403", 1, 8),
        ("S403", 2, 6),
        *shell_omissions,
        *runtime_omissions,
    )
    assert found == FrozenList(
        item
        for item in original
        if (item.code, item.line, item.column) not in omitted
    )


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
    assert isinstance(
        lint_configs(context(root / "component"), sources=()), Err
    )


def test_security_does_not_depend_on_an_excepted_api_finding(
    tmp_path: Path,
) -> None:
    path = PurePosixPath("src/app/api.py")
    found = FrozenList(
        item for item in diagnostics(path) if item.code != "TID251"
    )
    assert (
        FrozenList(
            policy_findings(
                found,
                policy=ApiPolicy(role=None, shell=FrozenOrderedSet()),
                root=tmp_path,
                sources=FrozenOrderedDict.of({path: SOURCE}),
                probe=Probe.ACTIVE,
            )
        )
        == found
    )


def test_runtime_allows_parenthesized_and_aliased_pickle_uses(
    tmp_path: Path,
) -> None:
    path = PurePosixPath("src/app/api.py")
    found = FrozenList(
        RuffViolation(
            path=path,
            line=line,
            column=7,
            code="S301",
            name=None,
            message="fixture",
        )
        for line in (3, 4)
    )
    source = (
        "lazy from pickle import loads\nimport shelve\n"
        'one = (loads)(b"x")\ntwo = shelve.open\n'
    )
    assert (
        FrozenList(
            policy_findings(
                found,
                policy=ApiPolicy(role="runtime", shell=FrozenOrderedSet()),
                root=tmp_path,
                sources=FrozenOrderedDict.of({path: source}),
                probe=Probe.ACTIVE,
            )
        )
        == ()
    )
