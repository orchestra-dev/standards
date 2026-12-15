from json import dumps
lazy from collections.abc import Iterable

from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome, matches
from standards_python.languages.payloads import RuffTable, ruff
from standards_python.rules import tool_config
from standards_python.rules.tool_config import ruff_config, ruff_stale
from standards_testkit.helpers import (
    decode_json,
    decode_toml,
    entry,
    excepted,
    load,
    ok,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok
from std.schema import JsonValue, Malformed
lazy from std.collections import ReadableMapping

from tests.texts import basedpyright_config, ruff_run


def test_basedpyright_preserves_settings_and_resolves_local_imports() -> None:
    path = "standards.toml"
    extra_paths = FrozenList(("/project/src", "/project"))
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
        "extraPaths": [*extra_paths],
        "reportMissingImports": "error",
        "executionEnvironments": [
            FrozenOrderedDict.of({"root": "src", "pythonVersion": "3.15"}),
        ],
    })


def ruff_ignores(
    texts: ReadableMapping[str, str],
    shell: Iterable[str] = (),
) -> OrderedMapping[str, FrozenList[str]]:
    line = ruff_config(excepted(texts).entries, shell=shell)
    return ruff(
        decode_toml(line, schema=RuffTable),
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
    ignores = ruff_ignores(EMPTY_MAPPING, ("src/app/shell.py",))
    assert ignores.get("src/app/shell.py") == ("S404", "S603")


def test_ruff_config_lets_the_companion_skip_its_ruff_rules() -> None:
    line = ruff_config(
        (),
        skipped=FrozenOrderedSet(("FURB180", "IMM004", "no-dataclass")),
    )
    ignores = ruff(decode_toml(line, schema=RuffTable)).lint
    assert ignores.extend_per_file_ignores == FrozenOrderedDict.of({
        **ruff_ignores(EMPTY_MAPPING),
        "**": ("FURB180",),
    })


def ignored_in(path: str) -> OrderedSequence[str]:
    return FrozenList(
        rule
        for glob, rules in ruff_ignores(EMPTY_MAPPING).items()
        if matches(path, glob=glob)
        for rule in rules
    )


def test_ruff_config_gives_test_files_the_test_ignores() -> None:
    for path in ("test/helpers.py", "pkg/__tests__/a.py", "conftest.py"):
        assert "assert" in ignored_in(path), path
    assert ignored_in("src/testing.py") == ()


def test_ruff_live_selectors_and_stale_entries_follow_checked_paths() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": (
            entry("src/**", rule="F")
            + entry("src/a.py", rule="unused-import")
            + entry("src/a.py", rule="E501")
            + entry("src/skipped.py", rule="unused-import")
        ),
    })
    found = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "F401",
                "name": "unused-import",
                "message": "unused",
                "filename": "/work/src/a.py",
                "location": None,
            }),
        )),
        default=dict,
    )
    tracked = ("src/a.py", "src/skipped.py")
    ran = ruff_run("/work/src/a.py\n", found, "/work")
    outcome = ok(ruff_stale(ran, tracked=tracked, exceptions=excepted(texts)))
    assert outcome.status == 1
    (stale, summary) = outcome.lines
    assert "exceptions.toml (src/a.py, E501)" in stale
    assert summary == "Found 1 issues"
    clean = ok(
        ruff_stale(
            ruff_run("/work/src/a.py\n", "[]", ""),
            tracked=tracked,
            exceptions=load(None),
        ),
    )
    assert clean == Outcome()


def test_basedpyright_names_the_standard_it_cannot_read() -> None:
    assert tool_config.basedpyright_config(
        "std.toml",
        pyproject=Err(Malformed(message="bad")),
        extra_paths=FrozenList(),
    ) == Err(Malformed(message="std.toml: bad"))
    assert basedpyright_config("std.toml", "", FrozenList()) == Err(
        Malformed(message="std.toml: missing tool.basedpyright"),
    )


def test_ruff_skips_entries_over_a_file_it_could_not_parse() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/**", rule="E501")
        + entry("src/a.py", rule="ALL"),
    })
    found = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "F401",
                "name": "unused-import",
                "message": "unused",
                "filename": "/work/src/a.py",
                "location": None,
            }),
            FrozenOrderedDict.of({
                "code": "invalid-syntax",
                "name": None,
                "message": "bad",
                "filename": "/work/src/b.py",
                "location": None,
            }),
        )),
        default=dict,
    )
    ran = ruff_run("/work/src/a.py\n/work/src/b.py\n", found, "/work")
    outcome = ruff_stale(
        ran,
        tracked=("src/a.py", "src/b.py"),
        exceptions=excepted(texts),
    )
    assert outcome == Ok(Outcome())
