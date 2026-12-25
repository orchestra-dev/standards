from dataclasses import field, replace
from functools import partial, reduce
from pathlib import Path, PurePosixPath
from typing import Final, Never, final
lazy from collections.abc import Iterable, Iterator

import std.effect
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import stateful
from std.result import Err, Ok, Result, Steps, do, value
from std.schema import Malformed
lazy from std.collections import OrderedSet

from checks.base import ast_grep
from checks.base.exceptions import RuleId
from checks.base.git_index import project
from checks.base.globs import ANY_DEPTH
from checks.base.guidance import SKILLS, Guided, Reach, generated
from checks.base.sides import Language
from checks.base.values import Outcome, Verdict
from checks.languages.checkout import tracked_paths, unworked, worktree_step
from checks.languages.judging import checkers_of, exceptions_at, judged, text_of
from checks.languages.rule_files import (
    configured_files,
    grammar_of,
    rule_source,
    shown_rule,
)
from checks.plan import skills
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Check, GuidanceSources
from checks.plan.parts import load
from checks.plan.skills import (
    REPOSITORY,
    CoreSettings,
    Missing,
    RuleSource,
    Unguided,
    drifted,
)
from checks.plan.units import WHOLE
from checks.rules.repository.guidance import GUIDED
from checks.runtime.schemas import decode_parts
lazy from checks.base.exceptions import ExceptionEntry, Exceptions
lazy from checks.plan.declaration import Context
lazy from checks.plan.package import Loader, Package
lazy from checks.plan.skills import Formatter, Profile, Teaching

SKILLS_CHECK: Final = "skills"


@final
@stateful
class Taught:
    sources: FrozenList[RuleSource]
    profiles: FrozenOrderedDict[Language, FrozenList[Profile]]
    reads: FrozenList[Path]
    settings: OrderedMapping[Language, FrozenList[CoreSettings]] = field(
        default_factory=FrozenOrderedDict[Language, FrozenList[CoreSettings]],
    )
    formatters: FrozenList[Formatter] = field(default_factory=FrozenList)


@final
@stateful
class Enabled:
    package: Package
    parts: FrozenList[PurePosixPath]


def guided_sources(
    guided: OrderedMapping[RuleId, Guided],
    *,
    language: Language,
) -> Iterator[RuleSource]:
    yield from (
        RuleSource(
            rule=rule,
            language=language,
            origin=f"the {language} checks",
            guide=guide
            if guide.note
            else Unguided(missing=FrozenOrderedSet((Missing.NOTE,))),
        )
        for rule, guide in guided.items()
    )


def taught_sources(
    teaching: Teaching,
    *,
    language: Language,
) -> FrozenList[RuleSource]:
    return FrozenList((
        *(
            source
            for configs, reach in reaches(teaching)
            for rule in configured_files(configs)
            if (source := rule_source(rule, language=language, reach=reach))
            is not None
        ),
        *guided_sources(teaching.guided, language=language),
    ))


def reaches(teaching: Teaching) -> FrozenList[tuple[FrozenList[str], Reach]]:
    return FrozenList((
        (teaching.configs, Reach.EVERYWHERE),
        (teaching.core_configs, Reach.CORE),
    ))


def switched_off(entry: ExceptionEntry) -> bool:
    return (
        str(entry.path) == ANY_DEPTH
        and entry.whole_path()
        and entry.count is None
    )


def disabled(exceptions: Exceptions) -> OrderedSet[str]:
    return FrozenOrderedSet(
        entry.rule for entry in exceptions.entries if switched_off(entry)
    )


def enabled_parts(
    folder: Path,
    *,
    loaders: OrderedMapping[str, Loader],
) -> OrderedMapping[Language, FrozenList[PurePosixPath]]:
    text = text_of(folder / CHECKS_TOML)
    if not text:
        return FrozenOrderedDict()
    found = load(decode_parts(text), languages=FrozenList(loaders)).entries
    return FrozenOrderedDict(
        (
            language,
            FrozenList(
                part.path for part in found if part.language == language
            ),
        )
        for language in FrozenOrderedSet(part.language for part in found)
    )


def enabled(
    folder: Path,
    *,
    loaders: OrderedMapping[str, Loader],
) -> OrderedMapping[Language, Enabled]:
    return FrozenOrderedDict(
        (language, Enabled(package=loaded.value, parts=parts))
        for language, parts in enabled_parts(folder, loaders=loaders).items()
        if (loader := loaders.get(language)) is not None
        and isinstance(loaded := loader(), Ok)
    )


def core_settings(
    folder: Path,
    *,
    found: OrderedMapping[Language, Enabled],
) -> OrderedMapping[Language, FrozenList[CoreSettings]]:
    return FrozenOrderedDict(
        (
            language,
            FrozenList(
                settings
                for part in each.parts
                if (settings := each.package.cores(folder, part=part))
                is not None
            ),
        )
        for language, each in found.items()
    )


def foreign_rules(
    folder: Path,
    *,
    paths: OrderedSequence[PurePosixPath],
    found: OrderedMapping[Language, Teaching],
) -> Iterator[Path]:
    own = FrozenOrderedSet(
        rule.resolve()
        for teaching in found.values()
        for rule in configured_files((
            *teaching.configs,
            *teaching.core_configs,
        ))
    )
    return (
        rule
        for path in ast_grep.rules(paths).configs
        if (rule := folder / path).resolve() not in own
    )


def project_rules(
    folder: Path,
    *,
    paths: OrderedSequence[PurePosixPath],
    found: OrderedMapping[Language, Teaching],
) -> OrderedSequence[tuple[Path, Language]]:
    return FrozenList(
        (rule, grammar.language)
        for rule in foreign_rules(folder, paths=paths, found=found)
        if (grammar := grammar_of(shown_rule(rule))) is not None
        and grammar.language in found
    )


def project_sources(
    rules: Iterable[tuple[Path, Language]],
) -> Iterator[RuleSource]:
    for rule, language in rules:
        source = rule_source(rule, language=language, reach=Reach.EVERYWHERE)
        if source is not None:
            yield source


def formatters_of(
    packages: OrderedMapping[Language, Enabled],
) -> Iterator[Formatter]:
    return (
        each.package.formatter
        for each in packages.values()
        if each.package.formatter is not None
    )


def taught(
    folder: Path,
    *,
    standards: str,
    loaders: OrderedMapping[str, Loader],
    exceptions: Exceptions,
    paths: OrderedSequence[PurePosixPath],
) -> Taught:
    packages = enabled(folder, loaders=loaders)
    if not packages:
        return Taught(
            sources=FrozenList(),
            profiles=FrozenOrderedDict(),
            reads=FrozenList(),
        )
    found = FrozenOrderedDict(
        (language, each.package.teaching(standards))
        for language, each in packages.items()
    )
    settings = core_settings(folder, found=packages)
    formatters = FrozenList(formatters_of(packages))
    off = disabled(exceptions)
    local = project_rules(folder, paths=paths, found=found)
    return Taught(
        sources=FrozenList(
            source
            for source in (*every_source(found), *project_sources(local))
            if source.rule not in off
        ),
        profiles=FrozenOrderedDict.of({
            **{
                language: teaching.profiles
                for language, teaching in found.items()
            },
            REPOSITORY: FrozenList[Profile](),
        }),
        reads=FrozenList((
            *(
                path
                for teaching in found.values()
                for path in reads_of(teaching)
            ),
            *(
                path
                for rule, _ in local
                for path in (
                    rule,
                    ast_grep.case_of(rule),
                )
            ),
            *(
                folder / each.source
                for each_language in settings.values()
                for each in each_language
            ),
            *(
                path
                for formatter in formatters
                for config in formatter.configs
                if (path := folder / config).is_file()
            ),
        )),
        settings=settings,
        formatters=formatters,
    )


def every_source(
    found: OrderedMapping[Language, Teaching],
) -> Iterator[RuleSource]:
    for language, teaching in found.items():
        yield from taught_sources(teaching, language=language)
    yield from guided_sources(GUIDED, language=REPOSITORY)


def reads_of(teaching: Teaching) -> Iterator[Path]:
    for rule in configured_files((*teaching.configs, *teaching.core_configs)):
        yield rule
        yield ast_grep.case_of(rule)
    yield from map(Path, teaching.sources)


def formatted_by(
    done: std.effect.Effect[str, Malformed],
    formatter: Formatter,
    *,
    path: PurePosixPath,
    context: Context,
) -> std.effect.Effect[str, Malformed]:
    def apply(text: str) -> std.effect.Effect[str, Malformed]:
        return formatter.format(context, path=path, text=text)

    return done >> apply


@std.effect.do
def formatted(
    path: PurePosixPath,
    *,
    text: str,
    found: Taught,
    context: Context,
) -> std.effect.Steps[tuple[PurePosixPath, str], Malformed]:
    initial: std.effect.Effect[str, Malformed] = std.effect.settled(Ok(text))
    shaped = yield from reduce(
        partial(formatted_by, path=path, context=context),
        found.formatters,
        initial,
    )
    return path, shaped


def wanted(
    found: Taught,
    *,
    context: Context,
) -> std.effect.Effect[FrozenOrderedDict[PurePosixPath, str], Malformed]:
    texts = (
        formatted(path, text=text, found=found, context=context)
        for skill in skills.skills(
            found.sources,
            profiles=found.profiles,
            settings=found.settings,
        )
        for path, text in skills.rendered(skill).items()
    )
    return (
        std.effect.collected(texts, at_once=1)
        >> FrozenOrderedDict[PurePosixPath, str]
    )


def committed(
    folder: Path,
    *,
    paths: Iterable[PurePosixPath],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict(
        (path, text_of(folder / path)) for path in paths if generated(path)
    )


def on_disk(folder: Path) -> Iterator[PurePosixPath]:
    return (
        PurePosixPath(path.relative_to(folder))
        for path in sorted((folder / SKILLS).glob("*/**/*"))
        if path.is_file()
    )


def written(
    folder: Path,
    *,
    wanted: OrderedMapping[PurePosixPath, str],
) -> FrozenList[PurePosixPath]:
    stale = FrozenList(
        path
        for path in committed(folder, paths=on_disk(folder))
        if path not in wanted
    )
    for path in stale:
        (folder / path).unlink()
    changed = FrozenOrderedDict(
        (path, text)
        for path, text in wanted.items()
        if text_of(folder / path) != text
    )
    for target, text in changed.items():
        placed = folder / target
        placed.parent.mkdir(parents=True, exist_ok=True)
        _ = placed.write_bytes(text.encode())
    return stale + FrozenList(changed)


def unguided_lines(found: Taught, *, folder: Path) -> FrozenList[str]:
    return FrozenList(
        skills.unguided(
            replace(source, origin=shown(source.origin, folder=folder))
            for source in found.sources
        ),
    )


def shown(origin: str, *, folder: Path) -> str:
    path = Path(origin)
    root = folder.resolve()
    return (
        path.resolve().relative_to(root).as_posix()
        if path.is_absolute() and path.resolve().is_relative_to(root)
        else origin
    )


@do
def skills_taught(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Steps[Taught, Malformed]:
    return taught(
        context.project,
        standards=str(context.standards),
        loaders=loaders,
        exceptions=(yield from exceptions_at(context.project)),
        paths=tracked_paths(context),
    )


@std.effect.effect
async def skills_drifted(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Result[Verdict, Never]:
    match context.snapshot:
        case Err(error):
            return Ok(unworked(error))
        case returned:
            taken = returned.value
    reads = partial(
        committed,
        context.project,
        paths=(entry.path for entry in project(taken)),
    )
    contents = value(await blocking.call(reads))
    result = await skills_judged(
        context=context, loaders=loaders, committed=contents
    )
    return await blocking.call(
        partial(judged, context, check=SKILLS_CHECK, result=result)
    )


@std.effect.do
def skills_judged(
    *,
    context: Context,
    loaders: OrderedMapping[str, Loader],
    committed: OrderedMapping[PurePosixPath, str],
) -> std.effect.Steps[Outcome, Malformed]:
    found = yield from blocking.call(
        partial(skills_taught, context, loaders=loaders)
    )
    expected = yield from wanted(found, context=context)
    return drifted(expected, committed=committed)


def skills_check(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Check:
    packages = (
        FrozenOrderedDict[Language, Enabled]()
        if isinstance(exceptions_at(context.project), Err)
        else enabled(context.project, loaders=loaders)
    )
    return Check(
        name=SKILLS_CHECK,
        run=worktree_step(
            context,
            step=partial(skills_drifted, loaders=loaders),
        ),
        checkers=checkers_of(skills_drifted),
        rule_use=GuidanceSources(
            sources=FrozenList(
                each.package.source for each in packages.values()
            )
        ),
        units=WHOLE,
        tools=FrozenList(
            formatter.pin for formatter in formatters_of(packages)
        ),
    )
