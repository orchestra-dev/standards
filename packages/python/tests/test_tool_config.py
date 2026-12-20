from pathlib import Path, PurePosixPath
lazy from collections.abc import Iterable

from checks.base.values import matches
from standards_testkit.helpers import (
    decode_json,
    entry,
    excepted,
    ok,
)
from std.codec import JsonValue, Toml
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Err, Ok
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from standards_python.languages.payloads import RuffTable, ruff
from standards_python.rules import tool_config
from standards_python.rules.tool_config import ruff_config
from tests.texts import basedpyright_config


def test_basedpyright_preserves_settings_and_resolves_local_imports() -> None:
    path = PurePosixPath("standards.toml")
    extra_paths = FrozenList((Path("/project/src"), Path("/project")))
    pyproject = """[tool.basedpyright]
typeCheckingMode = "recommended"
extraPaths = ["obsolete"]
reportMissingImports = "error"
executionEnvironments = [{ root = "src", pythonVersion = "3.15" }]
"""
    encoded = basedpyright_config(path, pyproject, extra_paths)
    assert isinstance(encoded, Ok)
    assert decode_json(
        encoded.value,
        schema=dict[str, JsonValue],
    ) == FrozenOrderedDict.of({
        "typeCheckingMode": "recommended",
        "extraPaths": ["/project/src", "/project"],
        "reportMissingImports": "error",
        "executionEnvironments": [
            FrozenOrderedDict.of({"root": "src", "pythonVersion": "3.15"}),
        ],
    })


def ruff_ignores(
    texts: OrderedMapping[str, str] | None = None,
    shell_paths: Iterable[PurePosixPath] = (),
) -> OrderedMapping[str, FrozenList[str]]:
    line = ruff_config(
        excepted(texts or FrozenOrderedDict()).entries, shell=shell_paths
    )
    table = ok(Toml(RuffTable).parse(line))
    return ruff(
        table,
    ).lint.extend_per_file_ignores


def test_ruff_config_groups_rules_by_path() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.py", rule="E501")
        + entry("b.py", rule="F401")
        + entry("a.py", rule="T201")
        + entry("a.py", rule="IMM005")
        + entry("a.py", rule="unused")
        + entry("a.py", rule="for-range-len")
        + entry("a.py", rule="STR001"),
    })
    ignores = ruff_ignores(texts)
    assert ignores.get("a.py") == ("E501", "T201")
    assert ignores.get("b.py") == ("F401",)


def test_ruff_config_lets_the_shell_take_effects() -> None:
    ignores = ruff_ignores(shell_paths=(PurePosixPath("src/app/shell.py"),))
    assert ignores.get("src/app/shell.py") == ("S404", "S603")


def test_ruff_config_lets_the_companion_skip_its_ruff_rules() -> None:
    line = ruff_config(
        (),
        skipped=FrozenOrderedSet(("FURB180", "IMM004", "no-dataclass")),
    )
    table = ok(Toml(RuffTable).parse(line))
    ignores = ruff(table).lint
    assert ignores.extend_per_file_ignores == FrozenOrderedDict.of({
        **ruff_ignores(),
        "**": ("FURB180",),
    })


def ignored_in(path: PurePosixPath) -> OrderedSequence[str]:
    return FrozenList(
        rule
        for glob, rules in ruff_ignores().items()
        if matches(path, glob=glob)
        for rule in rules
    )


def test_ruff_config_gives_test_files_the_test_ignores() -> None:
    for path in ("test/helpers.py", "pkg/__tests__/a.py", "conftest.py"):
        assert "assert" in ignored_in(PurePosixPath(path)), path
    assert ignored_in(PurePosixPath("src/testing.py")) == ()


def test_basedpyright_names_the_standard_it_cannot_read() -> None:
    assert tool_config.basedpyright_config(
        PurePosixPath("std.toml"),
        pyproject=Err(Malformed(message="bad")),
        extra_paths=FrozenList(),
    ) == Err(Malformed(message="std.toml: bad"))
    assert basedpyright_config(
        PurePosixPath("std.toml"), "", FrozenList()
    ) == Err(
        Malformed(message="std.toml: missing tool.basedpyright"),
    )
