from pathlib import PurePosixPath
from typing import Final, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.exceptions import MARKDOWN
from checks.base.guidance import SKILLS
from checks.base.stale import reported
from checks.base.values import Finding
from checks.rules.docs.doc_links import is_markdown
lazy from checks.base.values import Outcome

BUDGETS: Final = FrozenOrderedDict[str, int]((
    ("AGENTS.md", 15),
    ("CLAUDE.md", 15),
    ("README.md", 20),
    ("PRINCIPLES.md", 30),
    ("GLOSSARY.md", 40),
))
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


def finding(path: PurePosixPath, *, text: str) -> Finding | None:
    match problem(path, text=text):
        case None:
            return None
        case found:
            return Finding(rule=MARKDOWN, message=found, path=path)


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
) -> Outcome:
    return reported(
        FrozenList(
            found
            for path, text in texts.items()
            if judged(path, specs=specs, fixtures=fixtures)
            and (found := finding(path.relative_to(prefix), text=text))
            is not None
        ),
    )
