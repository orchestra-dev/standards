from dataclasses import replace
from functools import cache, partial
from pathlib import PurePosixPath
from typing import final
lazy from ast import Module
lazy from collections.abc import Callable, Iterator
lazy from pathlib import PurePath

from checks.base import ast_grep
from checks.base.exceptions import RULES, Exceptions
from checks.base.imports import parsed_module
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import record
from std.result import Ok
lazy from checks.base.values import Outcome
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules import (
    chained_get,
    collection_calls,
    collection_pipeline,
    collection_returns,
    enum_rules,
    host_paths,
    module_sentinels,
    record_fields,
    record_variants,
    report_tables,
    retry_loops,
    runtime_entry,
    single_argument,
    specialise,
    step_composition,
    string_dispatch,
    web_literals,
)
from standards_python.rules.catalog import PYTHON_CODE, SYMBOL_RULE_IDS
from standards_python.rules.items import python_items
from standards_python.rules.source import Finding, completed
lazy from standards_python.rules.type_applications import IndexSymbols


@final
class Indexed:
    def __init__(
        self,
        *,
        file: PurePath,
        text: str,
        tree: Module,
        kinds: SymbolKinds,
    ) -> None:
        self.file = file
        self.text = text
        self.tree = tree
        self.kinds = kinds


type Prepare = Callable[[PurePosixPath], Indexed | None]


def prepare(
    path: PurePosixPath,
    *,
    root: PurePath,
    sources: OrderedMapping[PurePosixPath, str],
    index: IndexSymbols,
) -> Indexed | None:
    match sources.get(path):
        case None:
            return None
        case text:
            match parsed_module(text, filename=path.as_posix()):
                case Ok(tree):
                    return Indexed(
                        file=root / path,
                        text=text,
                        tree=tree,
                        kinds=index(tree, path),
                    )
                case _:
                    return None


def read_enum_keys(
    file: PurePath,
    *,
    root: PurePath,
    prepared: Prepare,
) -> string_dispatch.EnumKeys:
    if file.is_relative_to(root) and (
        source := prepared(PurePosixPath(file.relative_to(root)))
    ):
        return string_dispatch.enum_keys_in(source.tree, kinds=source.kinds)
    return FrozenOrderedDict()


@final
@record
class Declarations:
    files: FrozenOrderedSet[PurePath]
    single_parameters: FrozenOrderedDict[SymbolFact, str]


def file_findings(
    path: PurePosixPath,
    *,
    source: Indexed | None,
    declarations: Declarations,
    enum_keys: string_dispatch.ReadEnumKeys,
    decorators: OrderedSet[str] = record_fields.NO_DECORATORS,
) -> Iterator[Finding]:
    if source is None:
        return
    tree, kinds = source.tree, source.kinds
    production = PYTHON_CODE.side(path) == "sources"
    if production:
        yield from enum_rules.member_sets(
            tree, kinds=kinds, files=declarations.files
        )
    startup = runtime_entry.findings(tree, kinds=kinds) if production else ()
    found = FrozenList((
        *startup,
        *enum_rules.findings(tree, kinds=kinds, path=source.file),
        *host_paths.findings(tree, kinds=kinds, decorators=decorators),
        *module_sentinels.findings(tree, kinds=kinds),
        *record_fields.findings(tree, kinds=kinds, decorators=decorators),
        *record_variants.findings(tree, kinds=kinds, files=declarations.files),
        *report_tables.findings(tree, kinds=kinds, path=source.file),
        *retry_loops.findings(tree, kinds=kinds),
        *step_composition.findings(tree, kinds=kinds),
        *collection_pipeline.findings(tree, kinds=kinds),
        *single_argument.findings(
            tree, kinds=kinds, parameters=declarations.single_parameters
        ),
        *specialise.findings(tree, kinds=kinds),
        *chained_get.findings(tree, kinds=kinds, decorators=decorators),
        *web_literals.findings(tree),
        *collection_calls.findings(tree, kinds=kinds),
        *collection_returns.findings(tree, kinds=kinds),
        *string_dispatch.findings(tree, kinds=kinds, enum_keys=enum_keys),
    ))
    if not found:
        return
    items = FrozenList(python_items(path, text=source.text))
    for judged in found:
        position = ast_grep.Position(line=judged.line, column=judged.column)
        yield replace(
            judged,
            item=ast_grep.item_at_position(path, start=position, items=items),
        )


def run(
    root: PurePath,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    index: IndexSymbols,
    decorators: OrderedSet[str] = record_fields.NO_DECORATORS,
) -> Outcome:
    prepared = cache(partial(prepare, root=root, sources=sources, index=index))
    declarations = Declarations(
        files=FrozenOrderedSet(root / path for path in sources),
        single_parameters=FrozenOrderedDict(
            entry
            for path in sources
            if (source := prepared(path)) is not None
            for entry in single_argument.parameters(
                source.tree, kinds=source.kinds
            )
        ),
    )
    enum_keys = cache(partial(read_enum_keys, root=root, prepared=prepared))
    return completed(
        RULES,
        found=FrozenOrderedDict(
            (
                path,
                FrozenList(
                    file_findings(
                        path,
                        source=prepared(path),
                        enum_keys=enum_keys,
                        declarations=declarations,
                        decorators=decorators,
                    )
                ),
            )
            for path in sources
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
