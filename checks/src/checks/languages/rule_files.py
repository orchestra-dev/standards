from pathlib import Path
from typing import Final, NotRequired, TypedDict
lazy from collections.abc import Iterable, Iterator

from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.result import Ok

from checks.base import ast_grep
from checks.base.guidance import Guided, Reach, topic_named
from checks.base.sides import Language
from checks.languages.judging import text_of
from checks.plan.skills import Missing, RuleSource, Snippet, Unguided
from checks.runtime.decoder import decode_yaml
from checks.runtime.payloads import RuleDefinition, RuleMetadata
from checks.runtime.schemas import decode_definition
lazy from checks.plan.skills import Guide

HIDDEN: Final = FrozenOrderedSet("hint", "off")


class RuleCases(TypedDict, extra_items=JsonValue):
    valid: NotRequired[FrozenList[str]]
    invalid: NotRequired[FrozenList[str]]


def guide_of(note: str | None, *, topic: str, reach: Reach) -> Guide:
    named = topic_named(topic)
    if note and named is not None:
        return Guided(note=note, topic=named, reach=reach)
    return Unguided(
        missing=FrozenOrderedSet.of(
            missing
            for missing, absent in (
                (Missing.NOTE, not note),
                (Missing.TOPIC, named is None),
            )
            if absent
        ),
        unknown="" if named is not None else topic,
    )


def shown_rule(rule: Path) -> RuleDefinition | None:
    match decode_definition(text_of(rule)):
        case Ok(found) if found.get("severity", "error") not in HIDDEN:
            return found
        case _:
            return None


def guide_in(found: RuleDefinition, *, reach: Reach) -> Guide:
    metadata = found.get("metadata") or RuleMetadata()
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
    path = ast_grep.case_of(rule)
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
                rule=named,
                language=language,
                origin=rule.as_posix(),
                guide=guide_in(found, reach=reach),
                failing=first(cases.get("invalid")),
                passing=first(cases.get("valid")),
            )
        case _:
            return None


def head_of(text: str) -> RuleDefinition | None:
    match decode_definition(text):
        case Ok({"language": _} as header):
            return header
        case _:
            return None


def grammar_of(header: RuleDefinition | None) -> ast_grep.Grammar | None:
    match header:
        case {"language": language}:
            return ast_grep.GRAMMARS.get(language.lower())
        case _:
            return None


def writes_in(head: RuleDefinition, *, suffixes: Iterable[str]) -> bool:
    grammar = grammar_of(head)
    return grammar is not None and any(
        suffix in suffixes for suffix in grammar.suffixes
    )


def rule_files(folder: Path) -> FrozenList[Path]:
    return FrozenList.of(
        sorted(folder.glob("*.yml")) if folder.name == "rules" else (),
    )


def configured_files(configs: Iterable[str]) -> Iterator[Path]:
    return (rule for config in configs for rule in beside(Path(config)))


def beside(config: Path) -> Iterator[Path]:
    return iter(rule_files(config.parent / "rules"))
