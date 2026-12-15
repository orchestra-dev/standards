from dataclasses import field, replace
from functools import partial, reduce
from pathlib import Path, PurePosixPath
from typing import Final, NotRequired, TypedDict, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record, stateful
from std.result import Err, Ok, Result, collected
from std.schema import JsonValue, Malformed
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base import ast_grep
from checks.base.exceptions import RuleId
from checks.base.globs import ANY_DEPTH
from checks.base.guidance import SKILLS, Guided, Reach, generated, topic_named
from checks.plan import skills
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.parts import load
from checks.plan.skills import (
    REPOSITORY,
    Missing,
    RuleSource,
    Snippet,
    Unguided,
)
from checks.rules.repository.guidance import GUIDED
from checks.runtime.decoder import decode_yaml
from checks.runtime.schemas import decode_parts
lazy from checks.base.collections import ReadableMapping, ReadableSequence
lazy from checks.base.exceptions import ExceptionEntry, Exceptions
lazy from checks.base.sides import Language
lazy from checks.plan.declaration import Context
lazy from checks.plan.skills import CoreSettings, Guide, Profile
lazy from checks.runtime.package import Formatter, Loader, Package, Teaching

HIDDEN: Final = FrozenOrderedSet(("hint", "off"))
RULE_FILES: Final = "rules/*.yml"


class RuleMetadata(TypedDict, extra_items=JsonValue):
    topic: NotRequired[str]


class GuidedRule(TypedDict, extra_items=JsonValue):
    id: str
    language: NotRequired[str]
    severity: NotRequired[str]
    note: NotRequired[str]
    metadata: NotRequired[RuleMetadata]


class RuleCases(TypedDict, extra_items=JsonValue):
    valid: NotRequired[FrozenList[str]]
    invalid: NotRequired[FrozenList[str]]


@final
@stateful
class Taught:
    sources: FrozenList[RuleSource]
    profiles: FrozenOrderedDict[Language, FrozenList[Profile]]
    reads: FrozenList[Path]
    settings: FrozenOrderedDict[Language, FrozenList[CoreSettings]] = field(
        default_factory=FrozenOrderedDict,
    )
    formatters: FrozenList[Formatter] = field(default_factory=FrozenList)


@final
@record
class Enabled:
    package: Package
    parts: FrozenList[PurePosixPath]


def text_of(path: Path) -> str:
    return path.read_bytes().decode() if path.is_file() else ""


def guide_of(note: str | None, *, topic: str, reach: Reach) -> Guide:
    named = topic_named(topic)
    if note and named is not None:
        return Guided(note=note, topic=named, reach=reach)
    return Unguided(
        missing=FrozenOrderedSet(
            missing
            for missing, absent in (
                (Missing.NOTE, not note),
                (Missing.TOPIC, named is None),
            )
            if absent
        ),
        unknown="" if named is not None else topic,
    )


def shown_rule(rule: Path) -> GuidedRule | None:
    match decode_yaml(text_of(rule), GuidedRule):
        case Ok(found) if found.get("severity", "error") not in HIDDEN:
            return found
        case _:
            return None


def guide_in(found: GuidedRule, *, reach: Reach) -> Guide:
    metadata = found.get("metadata", RuleMetadata())
    return guide_of(
        found.get("note"),
        topic=metadata.get("topic", ""),
        reach=reach,
    )


def rule_guide(rule: Path) -> Unguided | None:
    found = shown_rule(rule)
    if found is None:
        return None
    guide = guide_in(found, reach=Reach.EVERYWHERE)
    return guide if isinstance(guide, Unguided) else None


def first(cases: OrderedSequence[str] | None) -> Snippet | None:
    match cases:
        case [code, *_]:
            return Snippet(code=code)
        case _:
            return None


def cases_of(rule: Path) -> RuleCases:
    path = Path(ast_grep.case_of(PurePosixPath(rule.as_posix())))
    match decode_yaml(text_of(path), RuleCases):
        case Ok(found):
            return found
        case _:
            return RuleCases()


def rule_source(
    rule: Path,
    *,
    language: Language,
    reach: Reach,
) -> RuleSource | None:
    match shown_rule(rule):
        case {"id": named} as found:
            cases = cases_of(rule)
            return RuleSource(
                rule=RuleId(named),
                language=language,
                origin=rule.as_posix(),
                guide=guide_in(found, reach=reach),
                failing=first(cases.get("invalid")),
                passing=first(cases.get("valid")),
            )
        case _:
            return None


def rule_files(configs: Iterable[str]) -> FrozenList[Path]:
    return FrozenList(
        rule
        for config in configs
        for rule in sorted(Path(config).parent.glob(RULE_FILES))
    )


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
            for rule in rule_files(configs)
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


def disabled(exceptions: Exceptions) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        entry.rule for entry in exceptions.entries if switched_off(entry)
    )


def enabled_parts(
    folder: str,
    *,
    loaders: ReadableMapping[str, Loader],
) -> FrozenOrderedDict[Language, FrozenList[PurePosixPath]]:
    text = text_of(Path(folder, CHECKS_TOML))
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
    folder: str,
    *,
    loaders: ReadableMapping[str, Loader],
) -> FrozenOrderedDict[Language, Enabled]:
    return FrozenOrderedDict(
        (language, Enabled(package=loaded.value, parts=parts))
        for language, parts in enabled_parts(folder, loaders=loaders).items()
        if (loader := loaders.get(language)) is not None
        and isinstance(loaded := loader(), Ok)
    )


def core_settings(
    folder: str,
    *,
    found: OrderedMapping[Language, Enabled],
) -> FrozenOrderedDict[Language, FrozenList[CoreSettings]]:
    return FrozenOrderedDict(
        (
            language,
            FrozenList(
                settings
                for part in each.parts
                if (
                    settings := each.package.cores(folder, part=part.as_posix())
                )
                is not None
            ),
        )
        for language, each in found.items()
    )


def grammar_in(rule: Path) -> ast_grep.Grammar | None:
    shown = shown_rule(rule)
    return (
        ast_grep.GRAMMARS.get(shown.get("language", "").lower())
        if shown is not None
        else None
    )


def foreign_rules(
    folder: str,
    *,
    paths: ReadableSequence[str],
    found: OrderedMapping[Language, Teaching],
) -> FrozenList[Path]:
    own = FrozenOrderedSet(
        rule.resolve()
        for teaching in found.values()
        for rule in rule_files((*teaching.configs, *teaching.core_configs))
    )
    return FrozenList(
        rule
        for path in ast_grep.rules(paths).configs
        if (rule := Path(folder, path)).resolve() not in own
    )


def project_rules(
    folder: str,
    *,
    paths: ReadableSequence[str],
    found: OrderedMapping[Language, Teaching],
) -> FrozenList[tuple[Path, Language]]:
    return FrozenList(
        (rule, grammar.language)
        for rule in foreign_rules(folder, paths=paths, found=found)
        if (grammar := grammar_in(rule)) is not None
        and grammar.language in found
    )


def project_sources(
    rules: Iterable[tuple[Path, Language]],
) -> Iterator[RuleSource]:
    for rule, language in rules:
        source = rule_source(rule, language=language, reach=Reach.EVERYWHERE)
        if source is not None:
            yield source


def taught(
    folder: str,
    *,
    standards: str,
    loaders: ReadableMapping[str, Loader],
    exceptions: Exceptions,
    paths: ReadableSequence[str],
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
    formatters = FrozenList(
        each.package.formatter
        for each in packages.values()
        if each.package.formatter is not None
    )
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
                    Path(ast_grep.case_of(PurePosixPath(rule.as_posix()))),
                )
            ),
            *(
                Path(folder, each.source)
                for each_language in settings.values()
                for each in each_language
            ),
            *(
                path
                for formatter in formatters
                for config in formatter.configs
                if (path := Path(folder, config)).is_file()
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
    for rule in rule_files((*teaching.configs, *teaching.core_configs)):
        yield rule
        yield Path(ast_grep.case_of(PurePosixPath(rule.as_posix())))
    yield from map(Path, teaching.sources)


def formatted_by(
    done: Result[str, Malformed],
    formatter: Formatter,
    *,
    path: str,
    context: Context,
) -> Result[str, Malformed]:
    match done:
        case Ok(text):
            return formatter.format(context, path=path, text=text)
        case _:
            return done


def formatted(
    path: PurePosixPath,
    *,
    text: str,
    found: Taught,
    context: Context,
) -> Result[tuple[PurePosixPath, str], Malformed]:
    match done := reduce(
        partial(formatted_by, path=path.as_posix(), context=context),
        found.formatters,
        Ok[str, Malformed](text),
    ):
        case Ok(shaped):
            return Ok((path, shaped))
        case _:
            return Err(done.error)


def wanted(
    found: Taught,
    *,
    context: Context,
) -> Result[FrozenOrderedDict[PurePosixPath, str], Malformed]:
    match texts := collected(
        formatted(path, text=text, found=found, context=context)
        for skill in skills.skills(
            found.sources,
            profiles=found.profiles,
            settings=found.settings,
        )
        for path, text in skills.rendered(skill).items()
    ):
        case Ok(pairs):
            return Ok(FrozenOrderedDict(pairs))
        case _:
            return Err(texts.error)


def committed(
    folder: str,
    *,
    paths: Iterable[str],
) -> FrozenOrderedDict[PurePosixPath, str]:
    return FrozenOrderedDict(
        (path, text_of(Path(folder, path)))
        for path in map(PurePosixPath, paths)
        if generated(path)
    )


def on_disk(folder: str) -> FrozenList[str]:
    root = Path(folder)
    return FrozenList(
        path.relative_to(root).as_posix()
        for path in sorted(Path(root, SKILLS).glob("*/**/*"))
        if path.is_file()
    )


def written(
    folder: str,
    *,
    wanted: ReadableMapping[PurePosixPath, str],
) -> FrozenList[PurePosixPath]:
    stale = FrozenList(
        path
        for path in committed(folder, paths=on_disk(folder))
        if path not in wanted
    )
    for path in stale:
        Path(folder, path).unlink()
    changed = FrozenOrderedDict(
        (path, text)
        for path, text in wanted.items()
        if text_of(Path(folder, path)) != text
    )
    for target, text in changed.items():
        placed = Path(folder, target)
        placed.parent.mkdir(parents=True, exist_ok=True)
        _ = placed.write_bytes(text.encode())
    return stale + FrozenList(changed)


def unguided_lines(found: Taught, *, folder: str) -> FrozenList[str]:
    return skills.unguided(
        FrozenList(
            replace(source, origin=shown(source.origin, folder=folder))
            for source in found.sources
        ),
    )


def shown(origin: str, *, folder: str) -> str:
    path = Path(origin)
    root = Path(folder).resolve()
    return (
        path.resolve().relative_to(root).as_posix()
        if path.is_absolute() and path.resolve().is_relative_to(root)
        else origin
    )
