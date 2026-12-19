from pathlib import PurePosixPath
from typing import Final

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from checks.base.values import Outcome
from checks.rules.repository.markdown import FIX, Specs, budgeted

OTHER: Final = (
    "is Markdown, which only AGENTS.md, CLAUDE.md, README.md, PRINCIPLES.md,"
    f" GLOSSARY.md may be, besides a skill's files in .agents/skills/<name>/"
    f" and the specs and fixture folders `specs` and `fixtures` name in checks.toml; {FIX}"
)
ROOT: Final = PurePosixPath()


def judged(
    texts: OrderedMapping[str, str], *, specs: Specs | None = None
) -> Outcome:
    return budgeted(
        FrozenOrderedDict(
            (PurePosixPath(path), text) for path, text in texts.items()
        ),
        prefix=ROOT,
        specs=specs,
    )


def lines(count: int) -> str:
    return "line\n" * count


def found(
    texts: OrderedMapping[str, str],
) -> OrderedSequence[tuple[str | None, str]]:
    return FrozenList(
        (str(finding.path) if finding.path else None, finding.message)
        for finding in judged(texts).findings
    )


def test_each_allowed_file_passes_at_its_budget() -> None:
    outcome = judged(
        FrozenOrderedDict.of({
            "AGENTS.md": lines(15),
            "CLAUDE.md": lines(15),
            "README.md": lines(20),
            "PRINCIPLES.md": lines(30),
            "GLOSSARY.md": lines(40),
        }),
    )
    assert outcome.status == 0
    assert outcome.findings == ()


def test_a_file_one_line_over_its_budget_fails() -> None:
    assert found(
        FrozenOrderedDict.of({
            "AGENTS.md": lines(16),
            "GLOSSARY.md": lines(41),
        }),
    ) == (
        ("AGENTS.md", f"has 16 lines, over its budget of 15; {FIX}"),
        ("GLOSSARY.md", f"has 41 lines, over its budget of 40; {FIX}"),
    )


def test_any_other_markdown_fails_wherever_it_is() -> None:
    assert found(
        FrozenOrderedDict.of({
            "docs/research/engines.md": "",
            "CHANGELOG.md": "",
            "notes.markdown": "",
        }),
    ) == (
        ("docs/research/engines.md", OTHER),
        ("CHANGELOG.md", OTHER),
        ("notes.markdown", OTHER),
    )


def test_a_subfolder_file_counts_by_its_name_against_its_own_budget() -> None:
    assert found(
        FrozenOrderedDict.of({
            "README.md": lines(20),
            "packages/a/README.md": lines(20),
            "packages/b/README.md": lines(21),
        }),
    ) == (
        ("packages/b/README.md", f"has 21 lines, over its budget of 20; {FIX}"),
    )


def test_files_that_are_not_markdown_are_not_judged() -> None:
    assert (
        judged(
            FrozenOrderedDict.of({"notes.txt": lines(100), "README.mdx": ""}),
        ).status
        == 0
    )


def test_a_failure_reports_the_rule_and_a_count() -> None:
    outcome = judged(FrozenOrderedDict.of({"guide.md": ""}))
    assert outcome.status == 1
    assert [finding.rule for finding in outcome.findings] == ["markdown"]
    assert outcome.lines == (f"guide.md: {OTHER}", "Found 1 issues")


def test_a_skill_and_the_markdown_beside_it_pass() -> None:
    assert not found(
        FrozenOrderedDict.of({
            ".agents/skills/build/SKILL.md": lines(100),
            ".agents/skills/build/WORKER.md": lines(100),
            ".agents/skills/land/queue.markdown": "",
        }),
    )


def test_markdown_outside_a_skill_folder_still_fails() -> None:
    assert found(
        FrozenOrderedDict.of({
            ".agents/notes.md": "",
            ".agents/skills/SKILL.md": "",
            ".claude/skills/land/SKILL.md": "",
            ".agents/skills/build/references/guide.md": "",
            "skills/build/SKILL.md": "",
            "docs/.agents/skills/build/SKILL.md": "",
        }),
    ) == (
        (".agents/notes.md", OTHER),
        (".agents/skills/SKILL.md", OTHER),
        (".claude/skills/land/SKILL.md", OTHER),
        (".agents/skills/build/references/guide.md", OTHER),
        ("skills/build/SKILL.md", OTHER),
        ("docs/.agents/skills/build/SKILL.md", OTHER),
    )


def test_specs_folder_markdown_passes_and_other_markdown_fails() -> None:
    assert judged(
        FrozenOrderedDict.of({
            "docs/behaviours/x.md": lines(500),
            "docs/design.md": "",
            "notes.md": "",
            "docsx/y.md": "",
        }),
        specs=Specs(folder=PurePosixPath("docs")),
    ).lines == (f"notes.md: {OTHER}", f"docsx/y.md: {OTHER}", "Found 2 issues")


def test_a_project_below_the_root_names_its_findings_from_its_folder() -> None:
    assert budgeted(
        FrozenOrderedDict.of({
            PurePosixPath("tool/docs/a.md"): "",
            PurePosixPath("tool/notes.md"): "",
        }),
        prefix=PurePosixPath("tool"),
        specs=Specs(folder=PurePosixPath("tool/docs")),
    ).lines == (f"notes.md: {OTHER}", "Found 1 issues")
