from pathlib import Path, PurePosixPath
from typing import Final

from checks.languages import skills
from checks.languages.judging import exceptions_at
from checks.runtime.package import languages
from standards_testkit.worktrees import write
from std.collections import FrozenOrderedDict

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
        files=FrozenOrderedDict({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "app"\n',
            "app/pyproject.toml": PYPROJECT,
        }),
    )
    found = skills.taught(
        str(tmp_path),
        standards=str(tmp_path),
        loaders=FrozenOrderedDict(
            (language, loader)
            for language, loader in languages().items()
            if language == "python"
        ),
        exceptions=exceptions_at(str(tmp_path)),
        paths=(),
    )
    return skills.wanted(found).get(PurePosixPath(SKILL_MD), "")


def test_the_python_skill_carries_the_in_process_rules_under_their_topics(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    general, core = text.split("## In core modules")
    assert "(`guarded-vendor-calls`)" in general
    assert "(`IMM004`)" in general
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
