from pathlib import Path

import pytest
from standards_testkit.shells import shell
from std.record import amend, to

from checks.cli import commanded
from checks.plan.host import Shell
from checks.plan.skills import Formatter
from tests.skill_data import (
    BRACKETED,
    SKILL_MD,
    loaders,
    refused,
    skill_project,
)


def test_checks_skills_writes_the_skills_and_names_rules_without_a_topic(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = skill_project(tmp_path)
    tools = loaders(tmp_path)
    given = amend(
        shell(project, known=tools),
        to(
            Shell,
            home=tmp_path / "home",
        ),
    )
    assert commanded(given, given=("skills",)) == 0
    captured = capsys.readouterr()
    assert f"checks skills: wrote {SKILL_MD}\n" in captured.out
    assert "untopiced has no topic" in captured.err
    assert commanded(given, given=("skills",)) == 0
    assert "wrote" not in capsys.readouterr().out


def test_checks_skills_stops_on_a_formatter_that_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    failing = amend(BRACKETED, to(Formatter, format=refused))
    project = skill_project(tmp_path)
    tools = loaders(tmp_path, formatter=failing)
    given = amend(
        shell(project, known=tools),
        to(
            Shell,
            home=tmp_path / "home",
        ),
    )
    assert commanded(given, given=("skills",)) == 2
    assert (
        "checks skills: .agents/skills/standards-python/SKILL.md would not format"
    ) in capsys.readouterr().err
    assert not (project / SKILL_MD).exists()
