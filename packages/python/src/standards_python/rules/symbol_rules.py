from ast import parse
from dataclasses import replace
from pathlib import Path
lazy from collections.abc import Iterator, Mapping

from checks.base import ast_grep
from checks.base.exceptions import RULES, Exceptions
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Outcome
lazy from librarian.shell.python_symbols import symbol_kinds

from standards_python.rules import enum_rules, specialise
from standards_python.rules.catalog import SYMBOL_RULE_IDS
from standards_python.rules.items import python_items
from standards_python.rules.source import Finding, completed


def file_findings(root: Path, *, path: str, text: str) -> Iterator[Finding]:
    try:
        tree = parse(text, filename=path)
    except SyntaxError:
        return
    file = root.absolute() / path
    kinds = symbol_kinds(tree, file=file, root=root)
    found = FrozenList((
        *enum_rules.findings(tree, kinds=kinds, path=file),
        *specialise.findings(tree, kinds=kinds),
    ))
    if not found:
        return
    items = python_items(path, text=text)
    for judged in found:
        position = ast_grep.Position(line=judged.line, column=judged.column)
        yield replace(
            judged,
            item=ast_grep.item_at_position(path, start=position, items=items),
        )


def run(
    root: Path,
    *,
    sources: Mapping[str, str],
    exceptions: Exceptions,
) -> Outcome:
    return completed(
        RULES,
        found=FrozenOrderedDict(
            (path, FrozenList(file_findings(root, path=path, text=text)))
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
