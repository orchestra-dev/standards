from enum import StrEnum, auto
from itertools import groupby
from pathlib import PurePosixPath
from typing import Final, NewType, Protocol, assert_never, final, override
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.record import field, record, stateful
lazy from std.collections import OrderedMapping
lazy from std.effect import Effect
lazy from std.schema import Malformed

from checks.base.guidance import PREFIX, SKILLS, Guided, Reach, Topic, spelled
from checks.base.stale import reported
from checks.base.values import Finding
lazy from checks.base.exceptions import RuleId
lazy from checks.base.modules import ModuleName
lazy from checks.base.pins import PinName
lazy from checks.base.sides import Language
lazy from checks.base.values import Outcome
lazy from checks.plan.declaration import Context

SkillName = NewType("SkillName", str)

SKILL_FILE: Final = "SKILL.md"
EXAMPLES_FILE: Final = "examples.md"
REPOSITORY: Final = "repository"
CHECK: Final = "skills"
TITLES: Final = FrozenOrderedDict.of({
    "python": "Python",
    "rust": "Rust",
    "typescript": "TypeScript",
    REPOSITORY: "repository",
})
SUBJECTS: Final = FrozenOrderedDict.of({REPOSITORY: "the repository's files"})
WRITTEN_BY: Final = (
    "`checks skills` writes this file from the rules the project enables;"
    " change a rule, then rerun it."
)
EXAMPLES_IN: Final = (
    " Each rule's failing and passing example is in"
    f" [{EXAMPLES_FILE}]({EXAMPLES_FILE})."
)
VERIFICATION: Final = (
    "## Verification",
    "",
    (
        "- Test changed behavior and affected callers locally. If the merge"
        " group runs `checks verify --reuse-proof`, leave the full run to the"
        " merge queue. Librarian decides which results still apply."
    ),
    (
        "- If the project requires local proof, use `checks verify` first when"
        " evidence may exist. Run `checks run` once for missing evidence, then"
        " confirm with `checks verify` in the same checkout."
    ),
    (
        "- Join an existing run for the same inputs. After submission, start"
        " independent work in the same turn. Keep the queued revision unchanged."
        " Defer any watch that ends the turn until all remaining work depends"
        " on the result. Never poll. Reproduce failures with focused tests"
        " before resubmitting."
    ),
    "",
)
PULL_REQUESTS: Final = (
    "## Pull requests",
    "",
    (
        "- Give each pull request one concern that is reviewed by itself. A"
        " change that stands alone is one pull request, and changes that do"
        " not build on each other are separate pull requests."
    ),
    (
        "- When changes in one repository build on each other, open them as a"
        " stack: one branch a layer with the foundation at the bottom, each"
        " pull request based on the branch below it and the bottom one on the"
        " default branch. Link them with `gh stack submit --auto`, or with"
        " `POST /repos/{owner}/{repo}/stacks` and the pull request numbers"
        " from the bottom up."
    ),
    (
        "- Plan the layers before writing. Fix a layer on its own branch, then"
        " run `gh stack rebase --upstack` and `gh stack push` so the layers"
        " above carry the fix and the stack stays linear."
    ),
    (
        "- Merge from the bottom up. Queueing a layer queues every layer below"
        " it, and a layer the queue ejects takes the layers above it. A stack"
        " cannot cross repositories, so order those changes by the pin each"
        " repository takes."
    ),
    "",
)
ONLY_CORE: Final = "These rules apply only to core modules."
SETTINGS_SAY: Final = (
    " A core module imports only core modules, the pure standard library"
    " modules and what its part's `[tool.standards] pure` lists. The"
    " project's settings say which modules are core:"
)
ORDER: Final = FrozenOrderedDict(
    (topic, place) for place, topic in enumerate(Topic)
)


@final
@record
class Snippet:
    code: str


class Linter(StrEnum):
    RUFF = auto()
    BASEDPYRIGHT = auto()
    VULTURE = auto()
    CLIPPY = auto()
    OXLINT = auto()
    KNIP = auto()


class Missing(StrEnum):
    NOTE = auto()
    TOPIC = auto()


@final
@record
class Unguided:
    missing: FrozenOrderedSet[Missing]
    unknown: str = ""


type Guide = Guided | Unguided


@final
@record
class RuleSource:
    rule: RuleId
    language: Language
    origin: str
    guide: Guide
    failing: Snippet | None = None
    passing: Snippet | None = None


@final
@record
class Guidance:
    rule: RuleId
    topic: Topic
    instruction: str
    failing: Snippet | None
    passing: Snippet | None


@final
@record
class Profile:
    tool: Linter
    summary: FrozenList[str]


@final
@record
class CoreSettings:
    part: PurePosixPath
    source: PurePosixPath
    modules: FrozenOrderedSet[ModuleName]
    pure: FrozenList[ModuleName]


@final
@record
class Teaching:
    configs: FrozenList[str] = field(default_factory=FrozenList)
    core_configs: FrozenList[str] = field(default_factory=FrozenList)
    guided: FrozenOrderedDict[RuleId, Guided] = field(
        default_factory=FrozenOrderedDict,
    )
    profiles: FrozenList[Profile] = field(default_factory=FrozenList)
    sources: FrozenList[str] = field(default_factory=FrozenList)


class Formats(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        path: PurePosixPath,
        text: str,
    ) -> Effect[str, Malformed]: ...


@final
@stateful
class Formatter:
    pin: PinName
    configs: FrozenList[str]
    format: Formats

    def _bindings(self) -> FrozenList[object]:
        return FrozenList((
            self.pin,
            self.configs,
            self.format,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Formatter):
            return self._bindings() == other._bindings()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._bindings())


type Grouped = FrozenOrderedDict[Topic, FrozenList[Guidance]]


@final
@record
class Skill:
    name: SkillName
    language: Language
    guidance: Grouped
    profiles: FrozenList[Profile]
    core: Grouped = field(default_factory=FrozenOrderedDict)
    settings: FrozenList[CoreSettings] = field(default_factory=FrozenList)


def skill_name(language: Language) -> SkillName:
    return SkillName(f"{PREFIX}{language}")


def guidance_of(source: RuleSource, *, reach: Reach) -> Guidance | None:
    match source.guide:
        case Guided(note=note, topic=topic) if source.guide.reach == reach:
            return Guidance(
                rule=source.rule,
                topic=topic,
                instruction=note,
                failing=source.failing,
                passing=source.passing,
            )
        case Guided() | Unguided():
            return None
        case _:
            assert_never(source.guide)


def grouped(rules: OrderedSequence[RuleSource], *, reach: Reach) -> Grouped:
    def by_topic_and_rule(guidance: Guidance) -> tuple[int, str]:
        return ORDER.get(guidance.topic, 0), guidance.rule

    def topic_of(guidance: Guidance) -> Topic:
        return guidance.topic

    found = FrozenOrderedDict(
        (guidance.rule, guidance)
        for source in reversed(rules)
        if (guidance := guidance_of(source, reach=reach)) is not None
    )
    ordered = sorted(
        found.values(),
        key=by_topic_and_rule,
    )
    return FrozenOrderedDict(
        (topic, FrozenList(members))
        for topic, members in groupby(ordered, key=topic_of)
    )


def skills[P: Iterable[Profile], S: Iterable[CoreSettings]](
    rules: Iterable[RuleSource],
    *,
    profiles: OrderedMapping[Language, P],
    settings: OrderedMapping[Language, S],
) -> Iterator[Skill]:
    sources = FrozenList(rules)
    languages = FrozenOrderedSet((
        *(source.language for source in sources),
        *profiles,
    ))
    return (
        skill_of(
            FrozenList(
                source for source in sources if source.language == language
            ),
            language=language,
            profiles=profiles.get(language, ()),
            settings=settings.get(language, ()),
        )
        for language in languages
    )


def skill_of(
    rules: OrderedSequence[RuleSource],
    *,
    language: Language,
    profiles: Iterable[Profile],
    settings: Iterable[CoreSettings],
) -> Skill:
    return Skill(
        name=skill_name(language),
        language=language,
        guidance=grouped(rules, reach=Reach.EVERYWHERE),
        profiles=FrozenList(profiles),
        core=grouped(rules, reach=Reach.CORE),
        settings=FrozenList(settings),
    )


def lacking(guide: Unguided) -> Iterator[tuple[str, str]]:
    if Missing.NOTE in guide.missing:
        yield "no note", "a note"
    if Missing.TOPIC in guide.missing and guide.unknown:
        topics = ", ".join(spelled(topic) for topic in Topic)
        yield (
            f"the topic {guide.unknown}, which is not a topic",
            f"one of the topics {topics}",
        )
    elif Missing.TOPIC in guide.missing:
        yield "no topic", "a topic"


def unguided_line(origin: str, *, rule: str, guide: Unguided) -> str:
    found = FrozenList(lacking(guide))
    return (
        f"{origin}: {rule} has {' and '.join(lack for lack, _ in found)};"
        f" fix: give it {' and '.join(fix for _, fix in found)}"
    )


def unguided(rules: Iterable[RuleSource]) -> Iterator[str]:
    return (
        unguided_line(source.origin, rule=source.rule, guide=source.guide)
        for source in rules
        if isinstance(source.guide, Unguided)
    )


def title(language: Language) -> str:
    return TITLES.get(language, language)


def subject(language: Language) -> str:
    return SUBJECTS.get(language, f"{title(language)} code")


def topic_lines(
    topic: Topic,
    *,
    members: Iterable[Guidance],
    level: str = "##",
) -> Iterator[str]:
    yield f"{level} {topic.name.replace('_', ' ').capitalize()}"
    yield ""
    yield from (f"- {each.instruction} (`{each.rule}`)" for each in members)
    yield ""


def code_names(names: Iterable[ModuleName]) -> str:
    match FrozenList(f"`{name}`" for name in names):
        case [*others, last] if others:
            return f"{', '.join(others)} and {last}"
        case quoted:
            return "".join(quoted)


def settings_line(settings: CoreSettings) -> str:
    declared = (
        f", and `[tool.standards] pure` lists {code_names(settings.pure)}"
        if settings.pure
        else ""
    )
    return (
        f"- In `{settings.part}`, the layer contracts in `{settings.source}`"
        f" make {code_names(settings.modules)} core{declared}."
    )


def core_lines(skill: Skill) -> Iterator[str]:
    if not (skill.core or skill.settings):
        return
    yield "## In core modules"
    yield ""
    yield ONLY_CORE + (SETTINGS_SAY if skill.settings else "")
    yield ""
    if skill.settings:
        yield from map(settings_line, skill.settings)
        yield ""
    for topic, members in skill.core.items():
        yield from topic_lines(topic, members=members, level="###")


def profile_lines(profile: Profile) -> Iterator[str]:
    yield f"## The {profile.tool} profile"
    yield ""
    yield from (f"- {line}" for line in profile.summary)
    yield ""


def skill_text(skill: Skill) -> str:
    lines = (
        "---",
        f"name: {skill.name}",
        (
            f"description: The standards' rules for {subject(skill.language)}."
            f" Use whenever you write or edit {subject(skill.language)}."
        ),
        "---",
        "",
        f"# The {title(skill.language)} standards",
        "",
        WRITTEN_BY
        + (EXAMPLES_IN if next(examples(skill), None) is not None else ""),
        "",
        *(VERIFICATION if skill.language == REPOSITORY else ()),
        *(PULL_REQUESTS if skill.language == REPOSITORY else ()),
        *(
            line
            for topic, members in skill.guidance.items()
            for line in topic_lines(topic, members=members)
        ),
        *core_lines(skill),
        *(
            line
            for profile in skill.profiles
            for line in profile_lines(profile)
        ),
    )
    return "\n".join(lines).rstrip("\n") + "\n"


def fenced(
    snippet: Snippet,
    *,
    language: Language,
    label: str,
) -> Iterator[str]:
    yield f"{label}:"
    yield ""
    yield f"```{language}"
    yield snippet.code.rstrip("\n")
    yield "```"
    yield ""


def example_lines(guidance: Guidance, *, language: Language) -> Iterator[str]:
    if guidance.failing is None and guidance.passing is None:
        return
    yield f"## `{guidance.rule}`"
    yield ""
    if guidance.failing is not None:
        yield from fenced(guidance.failing, language=language, label="Fails")
    if guidance.passing is not None:
        yield from fenced(guidance.passing, language=language, label="Passes")


def every_guidance(skill: Skill) -> Iterator[Guidance]:
    for members in (*skill.guidance.values(), *skill.core.values()):
        yield from members


def examples(skill: Skill) -> Iterator[str]:
    return (
        line
        for guidance in every_guidance(skill)
        for line in example_lines(guidance, language=skill.language)
    )


def examples_text(skill: Skill) -> str:
    lines = (
        f"# Examples of the {title(skill.language)} standards",
        "",
        *examples(skill),
    )
    return "\n".join(lines).rstrip("\n") + "\n"


def folder_of(skill: Skill) -> PurePosixPath:
    return SKILLS / skill.name


def written_files(skill: Skill) -> Iterator[tuple[PurePosixPath, str]]:
    folder = folder_of(skill)
    yield folder / SKILL_FILE, skill_text(skill)
    if next(examples(skill), None) is not None:
        yield folder / EXAMPLES_FILE, examples_text(skill)


def rendered(skill: Skill) -> FrozenOrderedDict[PurePosixPath, str]:
    return FrozenOrderedDict(written_files(skill))


def drift_message(
    path: PurePosixPath,
    *,
    wanted: OrderedMapping[PurePosixPath, str],
    committed: OrderedMapping[PurePosixPath, str],
) -> str:
    match path in committed, path in wanted:
        case False, _:
            return "is missing; fix: run `checks skills` and commit it"
        case _, False:
            return "is no file `checks skills` writes; fix: run `checks skills`"
        case _:
            return "differs from what `checks skills` writes; fix: run `checks skills`"


def drifted(
    wanted: OrderedMapping[PurePosixPath, str],
    *,
    committed: OrderedMapping[PurePosixPath, str],
) -> Outcome:
    paths = FrozenOrderedSet((*wanted, *committed))
    return reported(
        FrozenList(
            Finding(
                rule=CHECK,
                message=drift_message(path, wanted=wanted, committed=committed),
                path=path,
            )
            for path in sorted(paths)
            if wanted.get(path) != committed.get(path)
        ),
    )
