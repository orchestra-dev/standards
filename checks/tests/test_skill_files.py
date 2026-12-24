from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Never

import pytest
from standards_testkit.helpers import entry, load, ok
from standards_testkit.runner import FakeLanguage, loadable
from standards_testkit.shells import context, log
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.result import value

from checks.base.values import Failed, Passed
from checks.languages import skills
from checks.languages.skills import skills_drifted
from checks.plan.skills import (
    Formatter,
)
from tests.skill_data import (
    BRACKETED,
    DROPPED,
    EXAMPLES_MD,
    KEEP,
    SKILL_MD,
    loaders,
    skill_project,
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return skill_project(tmp_path)


def _unexpected_teaching(_standards: str) -> Never:
    message = "declaring the formatter tools read the teaching material"
    raise AssertionError(message)


def test_the_skills_check_declares_only_enabled_formatters_before_teaching(
    project: Path,
) -> None:
    language = FakeLanguage(
        declared=FrozenList(),
        formatter=BRACKETED,
        teaching=_unexpected_teaching,
    )
    known = FrozenOrderedDict.of({
        "python": partial(loadable, language),
        "rust": partial(loadable, replace(language, language="rust")),
    })
    check = skills.skills_check(context(project), loaders=known)
    assert check.tools == (BRACKETED.pin,)


def wanted(
    found: skills.Taught,
    *,
    root: Path,
) -> FrozenOrderedDict[PurePosixPath, str]:
    given = context(root)
    return ok(skills.wanted(found, context=given) > runtime.run)


def generate(
    root: Path,
    *,
    tmp_path: Path,
    formatter: Formatter | None = None,
) -> skills.Taught:
    found = skills.taught(
        root,
        standards=str(tmp_path / "home"),
        loaders=loaders(tmp_path, formatter=formatter),
        exceptions=load(DROPPED),
        paths=FrozenList(),
    )
    _ = skills.written(root, wanted=wanted(found, root=root))
    return found


def test_the_command_writes_a_skill_per_enabled_language_with_its_rules(
    project: Path,
    tmp_path: Path,
) -> None:
    found = generate(project, tmp_path=tmp_path)
    written = (project / SKILL_MD).read_text(encoding="utf-8")
    assert "## Naming\n\n- keep it short (`keep`)\n" in written
    assert "## Layers\n\n- keep the core pure (`PUR001`)\n" in written
    assert (
        "## In core modules\n\nThese rules apply only to core modules. A core"
        " module imports only core modules, the pure standard library modules"
        " and what its part's `[tool.standards] pure` lists. The project's"
        " settings say which modules are core:\n\n- In `.`, the layer"
        " contracts in `pyproject.toml` make `app.core` core, and"
        " `[tool.standards] pure` lists `yaml`."
    ) in written
    assert "### Imports\n\n- keep it short (`stay-pure`)\n" in written
    assert written.index("`stay-pure`") > written.index("## In core modules")
    assert "`drop`" not in written
    assert "`item`" not in written
    assert "`untopiced`" not in written
    examples = (project / EXAMPLES_MD).read_text(encoding="utf-8")
    assert "```python\nvery_long_name = 1\n```" in examples
    assert "```python\nshort = 1\n```" in examples
    assert "another_long_name" not in examples
    assert not (project / ".agents/skills/standards-rust").exists()
    assert (project / ".agents/skills/standards-repository/SKILL.md").is_file()
    assert skills.unguided_lines(found, folder=tmp_path) == (
        (
            "home/rules/rules/untopiced.yml: untopiced has no topic; fix:"
            " give it a topic"
        ),
    )


def test_the_drift_check_names_a_skill_file_a_changed_note_left_behind(
    project: Path,
    tmp_path: Path,
) -> None:
    _ = generate(project, tmp_path=tmp_path)
    tracked(project)
    given = replace(context(project), standards=str(tmp_path / "home"))
    known = loaders(tmp_path)
    assert (
        value(skills_drifted(given, loaders=known) > runtime.run).status
        == Passed()
    )
    rule = tmp_path / "home" / "rules" / "rules" / "keep.yml"
    _ = rule.write_text(KEEP.replace("keep it short", "be brief"))
    assert isinstance(
        value(skills_drifted(given, loaders=known) > runtime.run).status, Failed
    )
    assert log(given, check="skills").splitlines()[-2:] == [
        (
            f"{SKILL_MD}: differs from what `checks skills` writes; fix: run"
            " `checks skills`"
        ),
        "Found 1 issues",
    ]


def test_a_project_without_parts_wants_no_skills(tmp_path: Path) -> None:
    root = repository(tmp_path)
    found = skills.taught(
        root,
        standards=str(tmp_path),
        loaders=loaders(tmp_path),
        exceptions=load(None),
        paths=FrozenList(),
    )
    assert wanted(found, root=root) == FrozenOrderedDict()


def test_the_skill_lists_the_project_rules_of_an_enabled_language(
    project: Path,
    tmp_path: Path,
) -> None:
    rules = FrozenOrderedDict.of({
        "lint/sgconfig.yml": "ruleDirs:\n  - rules\n",
        "lint/rules/own.yml": KEEP.replace("keep", "own"),
        "lint/rules/far.yml": KEEP.replace("keep", "far").replace(
            "python",
            "rust",
        ),
    })
    write(project, files=rules)
    found = skills.taught(
        project,
        standards=str(tmp_path / "home"),
        loaders=loaders(tmp_path),
        exceptions=load(DROPPED),
        paths=FrozenList(PurePosixPath(path) for path in rules),
    )
    written = wanted(found, root=project).get(PurePosixPath(SKILL_MD), "")
    assert "- own it short (`own`)\n" in written
    assert "`far`" not in written
    assert project / "lint/rules/own.yml" in found.reads


def test_a_counted_row_over_every_path_leaves_its_rule_taught() -> None:
    exceptions = load(
        entry("**", rule="gone") + entry("**", rule="ledger") + "count = 3\n",
    )
    assert FrozenList(skills.disabled(exceptions)) == ("gone",)


def test_the_skills_are_written_as_the_language_formatter_shapes_them(
    project: Path,
    tmp_path: Path,
) -> None:
    found = generate(project, tmp_path=tmp_path, formatter=BRACKETED)
    examples = (project / EXAMPLES_MD).read_text(encoding="utf-8")
    assert "```python\nshort = (1)\n```" in examples
    assert project / "pyproject.toml" in found.reads
    tracked(project)
    given = replace(context(project), standards=str(tmp_path / "home"))
    known = loaders(tmp_path, formatter=BRACKETED)
    assert (
        value(skills_drifted(given, loaders=known) > runtime.run).status
        == Passed()
    )
    again = skills.taught(
        project,
        standards=str(tmp_path / "home"),
        loaders=known,
        exceptions=load(DROPPED),
        paths=FrozenList(),
    )
    assert skills.written(project, wanted=wanted(again, root=project)) == ()
