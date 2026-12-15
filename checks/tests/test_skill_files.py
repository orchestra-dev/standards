from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import STANDARDS, entry, load, ok
from standards_testkit.runner import FakeLanguage, packaged
from standards_testkit.shells import context, log, shell
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.modules import module_name
from checks.base.values import Failed, Passed
from checks.cli import commanded
from checks.languages import skills
from checks.languages.judging import exceptions_at
from checks.languages.shared import skills_drifted
from checks.plan.declaration import Context
from checks.plan.skills import CoreSettings, Linter, Profile
from checks.runtime.package import Formatter, Package, Teaching

KEEP: Final = """\
id: keep
language: python
severity: error
note: "keep it short"
metadata:
  category: banned
  topic: naming
"""
UNTOPICED: Final = """\
id: untopiced
language: python
severity: error
note: "say what to do"
"""
CASES: Final = """\
id: keep
valid:
  - |
    short = 1
invalid:
  - |
    very_long_name = 1
  - |
    another_long_name = 2
"""
CHECKS: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
SKILL_MD: Final = ".agents/skills/standards-python/SKILL.md"
EXAMPLES_MD: Final = ".agents/skills/standards-python/examples.md"


def rules_home(home: Path) -> str:
    write(
        home,
        files=FrozenOrderedDict.of({
            "rules/sgconfig.yml": "ruleDirs:\n  - rules\n",
            "rules/rules/keep.yml": KEEP,
            "rules/rules/drop.yml": KEEP.replace("keep", "drop"),
            "rules/rules/item.yml": KEEP.replace("keep", "item").replace(
                "error",
                "hint",
            ),
            "rules/rules/untopiced.yml": UNTOPICED,
            "rules/tests/keep-test.yml": CASES,
            "rules-core/sgconfig.yml": "ruleDirs:\n  - rules\n",
            "rules-core/rules/stay-pure.yml": KEEP.replace(
                "id: keep",
                "id: stay-pure",
            ).replace("naming", "imports"),
        }),
    )
    write(
        home,
        files=FrozenOrderedDict.of({
            "tools.env": (STANDARDS / "tools.env").read_text(encoding="utf-8"),
        }),
    )
    return (home / "rules" / "sgconfig.yml").as_posix()


def teaching(_standards: str, *, config: str) -> Teaching:
    return Teaching(
        configs=FrozenList((config,)),
        core_configs=FrozenList((
            Path(config)
            .parent.parent.joinpath("rules-core/sgconfig.yml")
            .as_posix(),
        )),
        guided=FrozenOrderedDict.of({
            RuleId("PUR001"): Guided(
                note="keep the core pure",
                topic=Topic.LAYERS,
            ),
        }),
    )


def cores(root: str, /, *, part: str) -> CoreSettings | None:
    assert isinstance(part, str)
    source = PurePosixPath(part, "pyproject.toml")
    return (
        CoreSettings(
            part=PurePosixPath(part),
            source=source,
            modules=FrozenList((module_name("app.core"),)),
            pure=FrozenList((module_name("yaml"),)),
        )
        if Path(root, source).is_file()
        else None
    )


def rust_teaching(_standards: str) -> Teaching:
    return Teaching(
        profiles=FrozenList((
            Profile(tool=Linter.CLIPPY, summary=FrozenList(("deny all",))),
        )),
    )


def loaded(package: Package) -> Result[Package, Malformed]:
    return Ok(package)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = repository(tmp_path)
    _ = rules_home(tmp_path / "home")
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": CHECKS,
            "pyproject.toml": "[project]\nname = 'app'\n",
            "exceptions.toml": (
                '[[exception]]\npath = "**"\nrule = "drop"\nreason = "off"\n'
            ),
        }),
    )
    tracked(root)
    return root


def bracketed(
    _context: Context,
    /,
    *,
    path: str,
    text: str,
) -> Result[str, Malformed]:
    shaped = text.replace(" = 1", " = (1)")
    return Ok(shaped if path.endswith("examples.md") else text)


def refused(
    _context: Context,
    /,
    *,
    path: str,
    text: str,
) -> Result[str, Malformed]:
    return Err(Malformed(message=f"{path} would not format ({len(text)})"))


BRACKETED: Final = Formatter(
    pin="RUFF",
    configs=FrozenList(("pyproject.toml",)),
    format=bracketed,
)


def loaders(
    tmp_path: Path,
    *,
    formatter: Formatter | None = None,
) -> FrozenOrderedDict[str, partial[Result[Package, Malformed]]]:
    config = (tmp_path / "home" / "rules" / "sgconfig.yml").as_posix()
    base = packaged(FakeLanguage(declared=FrozenList()))
    return FrozenOrderedDict.of({
        "python": partial(
            loaded,
            replace(
                base,
                teaching=partial(teaching, config=config),
                cores=cores,
                formatter=formatter,
            ),
        ),
        "rust": partial(
            loaded,
            replace(base, language="rust", teaching=rust_teaching),
        ),
    })


def wanted(
    found: skills.Taught,
    *,
    root: Path,
) -> FrozenOrderedDict[PurePosixPath, str]:
    return ok(skills.wanted(found, context=context(root)))


def generate(
    root: Path,
    *,
    tmp_path: Path,
    formatter: Formatter | None = None,
) -> skills.Taught:
    found = skills.taught(
        str(root),
        standards=str(tmp_path / "home"),
        loaders=loaders(tmp_path, formatter=formatter),
        exceptions=exceptions_at(str(root)),
        paths=(),
    )
    _ = skills.written(str(root), wanted=wanted(found, root=root))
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
    assert skills.unguided_lines(found, folder=str(tmp_path)) == (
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
    assert skills_drifted(given, loaders=known).status == Passed()
    rule = tmp_path / "home" / "rules" / "rules" / "keep.yml"
    _ = rule.write_text(KEEP.replace("keep it short", "be brief"))
    assert isinstance(skills_drifted(given, loaders=known).status, Failed)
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
        str(root),
        standards=str(tmp_path),
        loaders=loaders(tmp_path),
        exceptions=exceptions_at(str(root)),
        paths=(),
    )
    assert wanted(found, root=root) == FrozenOrderedDict()


def test_checks_skills_writes_the_skills_and_names_rules_without_a_topic(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    given = replace(
        shell(project, known=loaders(tmp_path)),
        home=tmp_path / "home",
    )
    assert commanded(given, given=("skills",)) == 0
    captured = capsys.readouterr()
    assert f"checks skills: wrote {SKILL_MD}\n" in captured.out
    assert "untopiced has no topic" in captured.err
    assert commanded(given, given=("skills",)) == 0
    assert "wrote" not in capsys.readouterr().out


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
        str(project),
        standards=str(tmp_path / "home"),
        loaders=loaders(tmp_path),
        exceptions=exceptions_at(str(project)),
        paths=FrozenList(rules),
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
    assert skills_drifted(given, loaders=known).status == Passed()
    again = skills.taught(
        str(project),
        standards=str(tmp_path / "home"),
        loaders=known,
        exceptions=exceptions_at(str(project)),
        paths=(),
    )
    assert (
        skills.written(str(project), wanted=wanted(again, root=project)) == ()
    )


def test_checks_skills_stops_on_a_formatter_that_fails(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    failing = replace(BRACKETED, format=refused)
    given = replace(
        shell(project, known=loaders(tmp_path, formatter=failing)),
        home=tmp_path / "home",
    )
    assert commanded(given, given=("skills",)) == 2
    assert (
        "checks skills: .agents/skills/standards-python/SKILL.md would not"
        " format"
    ) in capsys.readouterr().err
    assert not (project / SKILL_MD).exists()
