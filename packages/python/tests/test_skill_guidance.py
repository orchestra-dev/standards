from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

from checks.languages import skills
from checks.languages.judging import exceptions_at
from checks.runtime.package import Package
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok, Result
from std.schema import Malformed

from standards_python.languages.python import LANGUAGE

PYPROJECT: Final = """\
[project]
name = "app"

[tool.standards]
pure = ["yaml"]

[[tool.importlinter.contracts]]
name = "layers"
type = "layers"
containers = ["app"]
layers = ["(__main__)", "shell", "core"]
"""
SKILL_MD: Final = ".agents/skills/standards-python/SKILL.md"


def generated(tmp_path: Path) -> str:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "app"\n',
            "app/pyproject.toml": PYPROJECT,
        }),
    )
    found = skills.taught(
        str(tmp_path),
        standards=str(tmp_path),
        loaders=FrozenOrderedDict.of({
            "python": partial(loaded, replace(LANGUAGE, formatter=None)),
        }),
        exceptions=ok(exceptions_at(str(tmp_path))),
        paths=FrozenList(),
    )
    wanted = ok(skills.wanted(found, context=context(tmp_path)))
    return wanted.get(PurePosixPath(SKILL_MD), "")


def loaded(package: Package) -> Result[Package, Malformed]:
    return Ok(package)


def test_the_python_skill_carries_the_in_process_rules_under_their_topics(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    general, core = text.split("## In core modules")
    assert "(`guarded-vendor-calls`)" in general
    assert "(`direct-io`)" in general
    assert "(`IMM004`)" in general
    assert "(`failure-overlap`)" in general
    assert "(`record-field-value-type`)" in general
    assert "(`STR002`)" in general
    assert "(`PUR002`)" in general
    assert "(`PUR001`)" in core
    assert "(`PUR003`)" in core


def test_the_python_skill_names_the_core_modules_and_the_pure_list(
    tmp_path: Path,
) -> None:
    assert (
        "- In `app`, the layer contracts in `app/pyproject.toml` make"
        " `app.core` core, and `[tool.standards] pure` lists `yaml`.\n"
    ) in generated(tmp_path)
