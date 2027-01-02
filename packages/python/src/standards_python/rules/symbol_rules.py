from functools import cache, partial
from pathlib import PurePosixPath
from typing import Final, final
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
from std.consumers import related
from std.record import amend, record, to
from std.result import Ok
lazy from checks.base.values import Outcome
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules import (
    chained_get,
    codec_inputs,
    collection_calls,
    collection_pipeline,
    collection_returns,
    command_pipeline,
    enum_rules,
    external_records,
    host_paths,
    iterator_input,
    metadata_calls,
    metric_exports,
    module_sentinels,
    nested_calls,
    record_defaults,
    record_fields,
    record_input,
    record_order,
    record_variants,
    report_records,
    report_tables,
    retired_commands,
    retry_loops,
    runtime_entry,
    runtime_inputs,
    shared_cpus,
    single_argument,
    specialise,
    std_api,
    step_composition,
    string_dispatch,
    suite_boundaries,
    toml_schemas,
    utf8_json,
    validation,
    web_literals,
)
from standards_python.rules.catalog import PYTHON_CODE, SYMBOL_RULE_IDS
from standards_python.rules.items import python_items
from standards_python.rules.local_values import LocalValues
from standards_python.rules.source import Finding, completed, for_rules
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
    if not file.is_relative_to(root):
        return FrozenOrderedDict()
    path = PurePosixPath(file.relative_to(root))
    if source := prepared(path):
        return string_dispatch.enum_keys_in(source.tree, kinds=source.kinds)
    return FrozenOrderedDict()


@final
@record
class Declarations:
    provided: FrozenOrderedSet[str]
    files: FrozenOrderedSet[PurePath]
    single_parameters: FrozenOrderedDict[SymbolFact, str]


def schema_findings(
    tree: Module,
    *,
    values: LocalValues,
    provided: OrderedSet[str],
) -> Iterator[Finding]:
    kinds = values.kinds
    if provided >= std_api.EXTERNAL_RECORDS:
        yield from external_records.findings(tree, kinds=kinds)
    if provided >= std_api.RECORD_ORDER:
        yield from record_order.findings(tree, values=values)
    if provided >= std_api.TOML_TEXT:
        yield from toml_schemas.findings(tree, values=values)
    if std_api.VALIDATED not in provided:
        return
    copies = (
        FrozenOrderedSet.of(record_defaults.sites(tree, values=values))
        if provided >= std_api.RECORD_DEFAULTS
        else record_defaults.NONE
    )
    yield from map(record_defaults.issue, copies)
    yield from validation.findings(tree, kinds=kinds, handled=copies)


def production_findings(
    path: PurePosixPath,
    *,
    source: Indexed,
    provided: OrderedSet[str],
) -> Iterator[Finding]:
    tree, kinds = source.tree, source.kinds
    yield from runtime_entry.findings(tree, kinds=kinds)
    if std_api.PROTOBUF in provided and not path.stem.endswith("_pb2"):
        yield from codec_inputs.protobuf(tree, kinds=kinds)
    values = LocalValues(kinds=kinds, file=source.file)
    yield from schema_findings(tree, values=values, provided=provided)
    if provided >= std_api.REUSABLE_INPUT:
        yield from iterator_input.findings(tree, values=values)
    if provided >= std_api.RECORD_INPUT:
        yield from record_input.findings(tree, values=values)
    if std_api.RESERVATION in provided:
        yield from shared_cpus.findings(tree, values=values)
    if provided >= std_api.METRICS:
        yield from metric_exports.findings(tree, values=values)


def updated_calls(
    source: Indexed,
    *,
    provided: OrderedSet[str],
) -> Iterator[Finding]:
    if provided >= std_api.COMMAND_ROUTES and (
        std_api.COMMAND_LOGGED not in provided
        and "command_logged" in source.text
    ):
        yield from retired_commands.findings(source.tree)
    if not provided >= std_api.METADATA:
        return
    values = LocalValues(kinds=source.kinds, file=source.file)
    yield from metadata_calls.findings(source.tree, values=values)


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
    specific = (
        production_findings(path, source=source, provided=declarations.provided)
        if production
        else ()
    )
    found = FrozenList(
        *specific,
        *updated_calls(source, provided=declarations.provided),
        *runtime_inputs.findings(tree, kinds=kinds),
        *enum_rules.findings(tree, kinds=kinds, path=source.file),
        *host_paths.findings(tree, kinds=kinds, decorators=decorators),
        *module_sentinels.findings(tree, kinds=kinds),
        *nested_calls.findings(tree, kinds=kinds, decorators=decorators),
        *record_fields.findings(tree, kinds=kinds, decorators=decorators),
        *record_variants.findings(tree, kinds=kinds, files=declarations.files),
        *report_records.findings(tree, kinds=kinds),
        *report_tables.findings(tree, kinds=kinds, path=source.file),
        *retry_loops.findings(tree, kinds=kinds),
        *step_composition.findings(tree, kinds=kinds),
        *utf8_json.findings(tree, kinds=kinds),
        *command_pipeline.findings(tree, kinds=kinds),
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
    )
    if not found:
        return
    items = FrozenList.of(python_items(path, text=source.text))
    for judged in found:
        position = ast_grep.Position(line=judged.line, column=judged.column)
        yield amend(
            judged,
            to(
                Finding,
                item=ast_grep.item_at_position(
                    path, start=position, items=items
                ),
            ),
        )


@final
@record
class Policy:
    provided: FrozenOrderedSet[str] = std_api.MISSING
    decorators: FrozenOrderedSet[str] = record_fields.NO_DECORATORS
    shell: FrozenOrderedSet[PurePosixPath] = FrozenOrderedSet[PurePosixPath]()
    suites: FrozenOrderedSet[PurePosixPath] = suite_boundaries.NO_SUITES


DEFAULT: Final = Policy()


def run(
    root: PurePath,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    index: IndexSymbols,
    policy: Policy = DEFAULT,
) -> Outcome:
    prepared = cache(partial(prepare, root=root, sources=sources, index=index))
    declarations = Declarations(
        provided=policy.provided,
        files=FrozenOrderedSet.of(root / path for path in sources),
        single_parameters=FrozenOrderedDict.of_pairs(
            entry
            for path in sources
            if (source := prepared(path)) is not None
            for entry in single_argument.parameters(
                source.tree, kinds=source.kinds
            )
        ),
    )
    enum_keys = cache(partial(read_enum_keys, root=root, prepared=prepared))

    boundaries = (
        suite_boundaries.shell_violations(
            sources, shell=policy.shell, suites=policy.suites
        )
        ^ related()
    )

    def findings_at(path: PurePosixPath) -> FrozenList[Finding]:
        source = prepared(path)
        return FrozenList(
            *file_findings(
                path,
                source=source,
                enum_keys=enum_keys,
                declarations=declarations,
                decorators=policy.decorators,
            ),
            *boundaries.get(path, ()),
        )

    return completed(
        RULES,
        found=FrozenOrderedDict.of_pairs(
            (path, findings_at(path)) for path in sources
        ),
        exceptions=for_rules(exceptions, rules=SYMBOL_RULE_IDS),
    )
