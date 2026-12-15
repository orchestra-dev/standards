from ast import parse
from dataclasses import replace
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from checks.base import ast_grep
from checks.base.exceptions import RULES, Exceptions
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
lazy from checks.base.values import Outcome
lazy from std.collections import FrozenOrderedSet

from standards_python.rules import (
    collection_returns,
    enum_rules,
    module_sentinels,
    record_fields,
    specialise,
)
from standards_python.rules.catalog import SYMBOL_RULE_IDS
from standards_python.rules.items import python_items
from standards_python.rules.source import Finding, completed
lazy from standards_python.rules.type_applications import IndexSymbols


def file_findings(
    root: PurePath,
    *,
    path: str,
    text: str,
    index: IndexSymbols,
    decorators: FrozenOrderedSet[str] = record_fields.NO_DECORATORS,
) -> Iterator[Finding]:
    try:
        tree = parse(text, filename=path)
    except SyntaxError:
        return
    file = root / path
    kinds = index(tree, path)
    found = FrozenList((
        *enum_rules.findings(tree, kinds=kinds, path=file),
        *module_sentinels.findings(tree, kinds=kinds),
        *record_fields.findings(tree, kinds=kinds, decorators=decorators),
        *specialise.findings(tree, kinds=kinds),
        *collection_returns.findings(tree, kinds=kinds),
    ))
    if not found:
        return
    items = FrozenList(python_items(path, text=text))
    for judged in found:
        position = ast_grep.Position(line=judged.line, column=judged.column)
        yield replace(
            judged,
            item=ast_grep.item_at_position(path, start=position, items=items),
        )


def run(
    root: PurePath,
    *,
    sources: OrderedMapping[str, str],
    exceptions: Exceptions,
    index: IndexSymbols,
    decorators: FrozenOrderedSet[str] = record_fields.NO_DECORATORS,
) -> Outcome:
    return completed(
        RULES,
        found=FrozenOrderedDict(
            (
                path,
                FrozenList(
                    file_findings(
                        root,
                        path=path,
                        text=text,
                        index=index,
                        decorators=decorators,
                    )
                ),
            )
            for path, text in sources.items()
        ),
        exceptions=replace(
            exceptions,
            entries=FrozenList(
                entry
                for entry in exceptions.entries
                if entry.rule in SYMBOL_RULE_IDS
            ),
        ),
    )
