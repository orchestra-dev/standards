from pathlib import PurePosixPath
from typing import Final, assert_never, final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.exceptions import MARKDOWN
from checks.base.guidance import SKILLS
from checks.base.stale import reported
from checks.base.values import Finding
from checks.rules.docs.doc_links import is_markdown, parse
from checks.rules.repository.generated import Section, sections, visuals
lazy from checks.base.values import Outcome

BUDGETS: Final = FrozenOrderedDict[str, int](
    ("AGENTS.md", 15),
    ("CLAUDE.md", 15),
    ("README.md", 20),
    ("PRINCIPLES.md", 30),
    ("GLOSSARY.md", 40),
)
NO_GENERATED: Final = FrozenOrderedDict[str, str]()
FIX: Final = "fix: put behaviour in tests, names or types, and research in a research issue"
NO_FIXTURES: Final = FrozenList[PurePosixPath]()


@final
@record
class Specs:
    folder: PurePosixPath

    def holds(self, path: PurePosixPath) -> bool:
        return path.is_relative_to(self.folder)


def over(text: str, *, budget: int) -> str | None:
    lines = len(text.splitlines())
    if lines > budget:
        return f"has {lines} lines, over its budget of {budget}; {FIX}"
    return None


def in_skill(path: PurePosixPath) -> bool:
    return path.parent.parent == SKILLS


def problem(path: PurePosixPath, *, text: str) -> str | None:
    if in_skill(path):
        return None
    name = path.name
    for allowed, budget in BUDGETS.items():
        if allowed == name:
            return over(text, budget=budget)
    return (
        f"is Markdown, which only {', '.join(BUDGETS)} may be,"
        f" besides a skill's files in .agents/skills/<name>/ and the specs"
        f" and fixture folders `specs` and `fixtures` name in checks.toml; {FIX}"
    )


def section_problem(
    section: Section,
    *,
    lines: OrderedSequence[str],
    generated: OrderedMapping[str, str],
) -> str | None:
    match generated.get(section.name):
        case None:
            return f"unknown generator {section.name}"
        case body:
            pass
    if "".join(lines[section.start + 1 : section.end]) != body:
        return f"generated section {section.name} is stale; fix: checks generate {section.name}"
    return None


def prose_of(
    lines: OrderedSequence[str],
    *,
    generated: OrderedSequence[Section],
) -> str:
    hidden = FrozenOrderedSet.of(
        index
        for section in generated
        for index in range(section.start, section.end + 1)
    )
    return "".join(
        line for index, line in enumerate(lines) if index not in hidden
    )


def finding(
    path: PurePosixPath,
    *,
    text: str,
    generated: OrderedMapping[str, str],
) -> Finding | None:
    if issue := document_problem(path, text=text, generated=generated):
        return Finding(rule=MARKDOWN, message=issue, path=path)
    return None


def document_problem(
    path: PurePosixPath,
    *,
    text: str,
    generated: OrderedMapping[str, str],
) -> str | None:
    match parsed := sections(text):
        case Err(issue):
            return issue
        case Ok(found):
            lines = FrozenList.of(text.splitlines(keepends=True))
            for section in found:
                if issue := section_problem(
                    section, lines=lines, generated=generated
                ):
                    return issue
            prose = prose_of(lines, generated=found)
            if visuals(parse(prose)):
                return "visuals must appear inside a generated section"
            return problem(path, text=prose)
        case _:
            assert_never(parsed)


def judged(
    path: PurePosixPath,
    *,
    specs: Specs | None,
    fixtures: OrderedSequence[PurePosixPath],
) -> bool:
    return (
        is_markdown(path)
        and not (specs is not None and specs.holds(path))
        and not any(folder in path.parents for folder in fixtures)
    )


def budgeted(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    prefix: PurePosixPath,
    specs: Specs | None,
    fixtures: OrderedSequence[PurePosixPath] = NO_FIXTURES,
    generated: OrderedMapping[str, str] = NO_GENERATED,
) -> Outcome:
    return reported(
        FrozenList.of(
            found
            for path, text in texts.items()
            if judged(path, specs=specs, fixtures=fixtures)
            and (
                found := finding(
                    path.relative_to(prefix), text=text, generated=generated
                )
            )
            is not None
        ),
    )
