from functools import lru_cache
from pathlib import Path
from typing import Final, NotRequired, TypedDict, final
lazy from collections.abc import Iterable, Iterator

from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedSet, OrderedSequence
from std.record import record
from std.result import Ok

from checks.base import ast_grep
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, topic_named
from checks.base.sides import Language
from checks.languages.judging import text_of
from checks.plan.skills import Missing, RuleSource, Snippet, Unguided
from checks.runtime.decoder import decode_yaml
from checks.runtime.payloads import RuleMetadata
from checks.runtime.schemas import decode_definition
lazy from checks.plan.skills import Guide

HIDDEN: Final = FrozenOrderedSet(("hint", "off"))
HEADER_CACHE_SIZE: Final = 512


class RuleCases(TypedDict, extra_items=JsonValue):
    valid: NotRequired[FrozenList[str]]
    invalid: NotRequired[FrozenList[str]]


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


@final
@record
class RuleHeader:
    id: RuleId
    language: str | None
    severity: str | None
    note: str | None
    topic: str

    def guide(self, *, reach: Reach) -> Guide:
        return guide_of(self.note, topic=self.topic, reach=reach)


@lru_cache(maxsize=HEADER_CACHE_SIZE)
def _header(text: str) -> RuleHeader | None:
    match decode_definition(text):
        case Ok({"id": named} as found):
            metadata = found.get("metadata") or RuleMetadata()
            return RuleHeader(
                id=named,
                language=found.get("language"),
                severity=found.get("severity"),
                note=found.get("note"),
                topic=metadata.get("topic", ""),
            )
        case _:
            return None


def shown_rule(rule: Path) -> RuleHeader | None:
    found = _header(text_of(rule))
    if found is None or found.severity in HIDDEN:
        return None
    return found


def rule_guide(rule: Path) -> Unguided | None:
    found = shown_rule(rule)
    if found is None:
        return None
    guide = found.guide(reach=Reach.EVERYWHERE)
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
        case RuleHeader() as found:
            cases = cases_of(rule)
            return RuleSource(
                rule=found.id,
                language=language,
                origin=rule.as_posix(),
                guide=found.guide(reach=reach),
                failing=first(cases.get("invalid")),
                passing=first(cases.get("valid")),
            )
        case _:
            return None


def head_of(text: str) -> RuleHeader | None:
    found = _header(text)
    if found is None or found.language is None:
        return None
    return found


def grammar_of(header: RuleHeader | None) -> ast_grep.Grammar | None:
    match header:
        case RuleHeader(language=str() as language):
            return ast_grep.GRAMMARS.get(language.lower())
        case _:
            return None


def writes_in(head: RuleHeader, *, suffixes: Iterable[str]) -> bool:
    grammar = grammar_of(head)
    return grammar is not None and any(
        suffix in suffixes for suffix in grammar.suffixes
    )


def rule_files(folder: Path) -> FrozenList[Path]:
    return FrozenList(
        sorted(folder.glob("*.yml")) if folder.name == "rules" else (),
    )


def configured_files(configs: Iterable[str]) -> Iterator[Path]:
    return (rule for config in configs for rule in beside(Path(config)))


def beside(config: Path) -> Iterator[Path]:
    return iter(rule_files(config.parent / "rules"))
