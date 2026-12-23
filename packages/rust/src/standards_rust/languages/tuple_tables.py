from pathlib import PurePosixPath
from typing import Final, final
from unicodedata import normalize
lazy from collections.abc import Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from tree_sitter import Node

from standards_rust.rules.resolved import Report, Site
from standards_rust.rules.sources import (
    RUST_COMMENTS,
    SyntaxNode,
    named_children,
    node_text,
    rust_source,
)

MENTIONS: Final = 2
MACROS: Final = FrozenOrderedSet(("macro_invocation", "macro_definition"))
TUPLES: Final = FrozenOrderedSet(("tuple_expression", "tuple_type"))
DECLARATION: Final = "private-table-declaration"
READER: Final = "private-table-reader"
ROW: Final = "private-table-row"
IDENTIFIERS: Final = FrozenOrderedSet((
    "identifier",
    "type_identifier",
    "field_identifier",
    "shorthand_field_identifier",
    "metavariable",
))


@final
@record
class Location:
    path: PurePosixPath
    line: int
    column: int


@final
@record
class Extent:
    start: Location
    end_line: int
    end_column: int


@final
@record
class Row:
    extent: Extent
    scanner: Location


@final
@record
class Authored:
    name: str
    declaration: Extent
    reader: Extent
    rows: FrozenOrderedSet[Row]


def extent(site: Site) -> Extent:
    return Extent(
        start=Location(path=site.path, line=site.line, column=site.byte_column),
        end_line=site.end_line,
        end_column=site.end_byte_column,
    )


def syntax_extent(path: PurePosixPath, node: SyntaxNode) -> Extent:
    start, end = node.start_point, node.end_point
    return Extent(
        start=Location(path=path, line=start.row + 1, column=start.column),
        end_line=end.row + 1,
        end_column=end.column,
    )


def row_at(path: PurePosixPath, node: SyntaxNode, *, source: bytes) -> Row:
    span = syntax_extent(path, node)
    before = source[node.start_byte - span.start.column : node.start_byte]
    return Row(
        extent=span,
        scanner=Location(
            path=path, line=span.start.line, column=len(before.decode())
        ),
    )


def contains_macro(node: SyntaxNode) -> bool:
    return any(child.type in MACROS for child in named_children(node))


def private_constant(node: SyntaxNode) -> bool:
    return node.type == "const_item" and not any(
        child.type == "visibility_modifier" for child in node.named_children
    )


def nested_tuple(row: SyntaxNode) -> bool:
    return any(
        child.type in TUPLES
        for part in row.named_children
        for child in named_children(part)
    )


def table_entries(parent: SyntaxNode) -> Iterator[SyntaxNode]:
    annotation = parent.child_by_field_name("type")
    initializer = parent.child_by_field_name("value")
    if (
        annotation is None
        or annotation.type != "array_type"
        or initializer is None
        or initializer.type != "array_expression"
    ):
        return
    row_type = annotation.child_by_field_name("element")
    rows = FrozenList(
        child
        for child in initializer.named_children
        if child.type not in RUST_COMMENTS
    )
    if (
        row_type is None
        or row_type.type != "tuple_type"
        or not rows
        or any(row.type != "tuple_expression" for row in rows)
    ):
        return
    entries = (row_type, *rows)
    if contains_macro(parent) or any(map(nested_tuple, entries)):
        return
    yield from entries


def declaration_rows(
    path: PurePosixPath,
    node: SyntaxNode,
    *,
    source: bytes,
) -> Iterator[Row]:
    parent = node.parent
    if (
        parent is None
        or not private_constant(parent)
        or parent.child_by_field_name("name") != node
    ):
        return
    for row in table_entries(parent):
        yield row_at(path, row, source=source)


def qualified_path(node: SyntaxNode) -> SyntaxNode:
    parent = node.parent
    if parent is not None and parent.type == "scoped_identifier":
        return qualified_path(parent)
    return node


def maps_table(field_expression: SyntaxNode) -> bool:
    field = field_expression.child_by_field_name("field")
    call = field_expression.parent
    return (
        field is not None
        and node_text(field) == "map"
        and call is not None
        and call.type == "call_expression"
        and call.child_by_field_name("function") == field_expression
        and not contains_macro(call)
    )


def reader_path(node: SyntaxNode) -> SyntaxNode | None:
    path = qualified_path(node)
    parent = path.parent
    if parent is None or parent.child_by_field_name("value") != path:
        return None
    if parent.type == "for_expression" and not contains_macro(parent):
        return path
    if parent.type == "field_expression" and maps_table(parent):
        return path
    return None


@final
@record
class LexicalName:
    name: str
    span: Extent
    rows: FrozenOrderedSet[Row]
    reader: Extent | None


def names(
    path: PurePosixPath,
    root: SyntaxNode,
    *,
    source: bytes,
    declarations: OrderedSet[str],
) -> Iterator[LexicalName]:
    for node in named_children(root):
        if node.type not in IDENTIFIERS:
            continue
        name = normalize("NFC", node_text(node).removeprefix("r#"))
        if name not in declarations:
            continue
        reader = reader_path(node)
        yield LexicalName(
            name=name,
            span=syntax_extent(path, node),
            rows=FrozenOrderedSet(declaration_rows(path, node, source=source)),
            reader=syntax_extent(path, reader) if reader is not None else None,
        )


def include_path(node: SyntaxNode) -> bool:
    _, _, terminal = node_text(node).rpartition("::")
    return terminal.strip().removeprefix("r#") == "include"


def expands_source(node: SyntaxNode) -> bool:
    if node.type != "macro_invocation":
        return False
    name = node.child_by_field_name("macro")
    return name is None or include_path(name)


def complete(root: object) -> bool:
    return (
        isinstance(root, Node)
        and not root.has_error
        and not any(expands_source(node) for node in named_children(root))
    )


def source_tables(
    source: OrderedMapping[PurePosixPath, str],
    *,
    project: PurePosixPath,
    declarations: OrderedSet[str],
) -> Iterator[Authored]:
    parsed = FrozenOrderedDict(
        (path, (rust_source(text).syntax, text.encode()))
        for path, text in source.items()
        if path.suffix == ".rs"
    )
    if not all(complete(root) for root, _ in parsed.values()):
        return
    mentions = FrozenList(
        mention
        for path, (root, data) in parsed.items()
        if isinstance(root, Node)
        for mention in names(
            project / path,
            root,
            source=data,
            declarations=declarations,
        )
    )
    by_name = FrozenOrderedDict(
        (
            name,
            FrozenList(mention for mention in mentions if mention.name == name),
        )
        for name in declarations
    )
    for group in by_name.values():
        yield from one_reader(group)


def one_reader(mentions: OrderedSequence[LexicalName]) -> Iterator[Authored]:
    if len(mentions) != MENTIONS:
        return
    for declaration in mentions:
        if not declaration.rows:
            continue
        for use in mentions:
            if use.reader is not None:
                yield Authored(
                    name=declaration.name,
                    declaration=declaration.span,
                    reader=use.reader,
                    rows=declaration.rows,
                )


def confirms(report: Report, table: Authored) -> bool:
    files = FrozenOrderedSet(report.files)
    if (
        table.declaration.start.path not in files
        or table.reader.start.path not in files
    ):
        return False
    linked = FrozenList(
        row for row in report.findings if row.message == table.name
    )
    declarations = FrozenList(
        extent(row.site) for row in linked if row.rule == DECLARATION
    )
    readers = FrozenList(
        extent(row.site) for row in linked if row.rule == READER
    )
    rows = FrozenList(extent(row.site) for row in linked if row.rule == ROW)
    return (
        declarations == FrozenList((table.declaration,))
        and readers == FrozenList((table.reader,))
        and len(rows) == len(table.rows)
        and FrozenOrderedSet(rows)
        == FrozenOrderedSet(row.extent for row in table.rows)
    )


def covering(
    reports: OrderedSequence[Report],
    table: Authored,
) -> Iterator[Report]:
    for report in reports:
        files = FrozenOrderedSet(report.files)
        if (
            table.declaration.start.path in files
            or table.reader.start.path in files
        ):
            yield report


def agreed(
    reports: OrderedSequence[Report],
    table: Authored,
) -> bool:
    profiles = FrozenList(covering(reports, table))
    return bool(profiles) and all(
        confirms(report, table) for report in profiles
    )


def proved_tables(
    reports: OrderedSequence[Report],
    *,
    project: PurePosixPath,
    source: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[Location]:
    declarations = FrozenOrderedSet(
        row.message
        for report in reports
        for row in report.findings
        if row.rule == DECLARATION
    )
    if not declarations or any(
        path.suffix == ".rs"
        and path.is_relative_to(project)
        and path.relative_to(project) not in source
        for report in reports
        for path in report.files
    ):
        return FrozenOrderedSet()
    tables = source_tables(source, project=project, declarations=declarations)
    return FrozenOrderedSet(
        row.scanner
        for table in tables
        if agreed(reports, table)
        for row in table.rows
    )
