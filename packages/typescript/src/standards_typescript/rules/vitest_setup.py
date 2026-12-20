from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base.values import normalized
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet

from standards_typescript.rules.policy import (
    SyntaxNode,
    arguments,
    named_children,
    node_text,
    specifier_binding,
    typescript_syntax,
)

CONFIG_MODULES: Final = FrozenOrderedSet(("vitest/config", "vite"))
PATH_MARKERS: Final = FrozenOrderedSet((
    "\\",
    ":",
    "?",
    "#",
    "%",
    "*",
    "[",
    "]",
    "{",
    "}",
))


def bare(node: SyntaxNode) -> SyntaxNode:
    if node.type in {
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
    }:
        inner = next(
            (child for child in node.named_children if child.type != "comment"),
            node,
        )
        return bare(inner) if inner != node else node
    return node


def literal(node: SyntaxNode) -> str:
    if node.type != "string" or any(
        child.type != "string_fragment" for child in node.named_children
    ):
        return ""
    return node_text(node)[1:-1]


def field_name(node: SyntaxNode) -> str:
    return (
        node_text(node)
        if node.type in {"property_identifier", "shorthand_property_identifier"}
        else literal(node)
    )


def property_of(node: SyntaxNode, *, name: str) -> SyntaxNode | None:
    if node.type != "object":
        return node
    for entry in reversed(node.named_children):
        match entry.type:
            case "comment":
                continue
            case "shorthand_property_identifier":
                if field_name(entry) == name:
                    return entry
            case "pair":
                key = entry.child_by_field_name("key")
                if key is None or not (found := field_name(key)):
                    return entry
                if found == name:
                    return entry.child_by_field_name("value")
            case _:
                return entry
    return None


def config_imports(statement: SyntaxNode) -> Iterator[str]:
    if statement.type != "import_statement":
        return
    source = statement.child_by_field_name("source")
    module = literal(source) if source is not None else ""
    if module not in CONFIG_MODULES:
        return
    yield from (
        name
        for specifier in named_children(statement)
        if specifier.type == "import_specifier"
        for name, imported in specifier_binding(specifier, module=module)
        if imported == f"{module}.defineConfig"
    )


def returned(node: SyntaxNode) -> SyntaxNode:
    body = node.child_by_field_name("body")
    if body is None:
        return node
    if body.type != "statement_block":
        return bare(body)
    returns = FrozenList(
        current
        for current in named_children(body)
        if current.type == "return_statement"
    )
    statements = FrozenList(
        child for child in body.named_children if child.type != "comment"
    )
    match returns, statements:
        case [only], [*_, last] if last == only:
            return bare(
                next(
                    (
                        child
                        for child in only.named_children
                        if child.type != "comment"
                    ),
                    only,
                )
            )
        case _:
            return node


def config_object(node: SyntaxNode, *, names: OrderedSet[str]) -> SyntaxNode:
    value = bare(node)
    callee = value.child_by_field_name("function")
    if (
        value.type != "call_expression"
        or callee is None
        or node_text(callee) not in names
    ):
        return value
    match arguments(value):
        case [argument]:
            option = bare(argument)
            if option.type in {"arrow_function", "function_expression"}:
                return returned(option)
            return option
        case _:
            return value


def path_at(base: PurePosixPath, *, text: str) -> PurePosixPath | None:
    if (
        not text
        or text.startswith("/")
        or any(mark in text for mark in PATH_MARKERS)
    ):
        return None
    resolved = normalized((base / text).as_posix())
    path = PurePosixPath(resolved)
    return None if path.parts[:1] == ("..",) else path


def url_argument(node: SyntaxNode) -> SyntaxNode | None:
    endpoint = node.child_by_field_name("property")
    receiver = node.child_by_field_name("object")
    if (
        endpoint is None
        or node_text(endpoint) != "href"
        or receiver is None
        or receiver.type != "new_expression"
    ):
        return None
    constructor = receiver.child_by_field_name("constructor")
    if constructor is None or node_text(constructor) != "URL":
        return None
    match arguments(receiver):
        case [name, base] if node_text(base) == "import.meta.url":
            return name
        case _:
            return None


def sole_parameter(arrow: SyntaxNode) -> SyntaxNode | None:
    if parameter := arrow.child_by_field_name("parameter"):
        return parameter
    group = arrow.child_by_field_name("parameters")
    if group is None:
        return None
    match FrozenList(
        node for node in group.named_children if node.type != "comment"
    ):
        case [item] if item.type == "required_parameter":
            return item.child_by_field_name("pattern")
        case _:
            return None


def maps_to_url(callback: SyntaxNode) -> bool:
    if callback.type != "arrow_function" or any(
        child.type == "async" for child in callback.children
    ):
        return False
    parameter = sole_parameter(callback)
    body = callback.child_by_field_name("body")
    if body is None:
        return False
    destination = url_argument(bare(body))
    return (
        parameter is not None
        and destination is not None
        and parameter.type == "identifier"
        and destination.type == "identifier"
        and node_text(parameter) == node_text(destination)
    )


def mapped_urls(node: SyntaxNode) -> Iterator[str]:
    method = node.child_by_field_name("function")
    if (
        node.type != "call_expression"
        or method is None
        or method.type != "member_expression"
    ):
        return
    name = method.child_by_field_name("property")
    array = method.child_by_field_name("object")
    if (
        name is None
        or node_text(name) != "map"
        or array is None
        or array.type != "array"
    ):
        return
    match arguments(node):
        case [callback] if maps_to_url(bare(callback)):
            yield from (literal(child) for child in array.named_children)
        case _:
            return


def entries(node: SyntaxNode) -> Iterator[SyntaxNode]:
    if node.type == "array":
        yield from node.named_children
    else:
        yield node


def setup_path(
    value: SyntaxNode,
    *,
    config: PurePosixPath,
    root: PurePosixPath | None,
) -> PurePosixPath | None:
    if argument := url_argument(value):
        return path_at(config.parent, text=literal(argument))
    return path_at(root, text=literal(value)) if root is not None else None


def paths_of(
    node: SyntaxNode,
    *,
    config: PurePosixPath,
    root: PurePosixPath | None,
) -> Iterator[PurePosixPath]:
    expression = bare(node)
    for address in mapped_urls(expression):
        if file := path_at(config.parent, text=address):
            yield file
    yield from (
        found
        for item in entries(expression)
        if (found := setup_path(bare(item), config=config, root=root))
        is not None
    )


def rooted(
    base: PurePosixPath | None,
    *,
    root: SyntaxNode | None,
) -> PurePosixPath | None:
    if not base or not root:
        return base
    text = literal(bare(root))
    return path_at(base, text=text)


def setups_in(
    options: SyntaxNode,
    *,
    config: PurePosixPath,
    base: PurePosixPath | None,
) -> Iterator[PurePosixPath]:
    if not (test := property_of(options, name="test")):
        return
    settings = bare(test)
    override = property_of(settings, name="root")
    root = rooted(base, root=override or property_of(options, name="root"))
    if projects := property_of(settings, name="projects"):
        yield from project_setups(bare(projects), config=config, base=root)
    elif setup := property_of(settings, name="setupFiles"):
        yield from paths_of(setup, config=config, root=root)


def project_setups(
    projects: SyntaxNode,
    *,
    config: PurePosixPath,
    base: PurePosixPath | None,
) -> Iterator[PurePosixPath]:
    if projects.type != "array":
        return
    for project in map(bare, projects.named_children):
        if project.type == "object" and not property_of(
            project, name="extends"
        ):
            yield from setups_in(project, config=config, base=base)


def default_export(statement: SyntaxNode) -> bool:
    return statement.type == "export_statement" and any(
        child.type == "default" for child in statement.children
    )


def declared(config: PurePosixPath, *, text: str) -> OrderedSet[PurePosixPath]:
    syntax = typescript_syntax(config.as_posix(), text=text)
    if syntax.has_error:
        return FrozenOrderedSet()
    names = FrozenOrderedSet(
        name
        for statement in syntax.named_children
        for name in config_imports(statement)
    )
    return FrozenOrderedSet(
        path
        for statement in syntax.named_children
        if default_export(statement)
        and (value := statement.child_by_field_name("value"))
        for path in setups_in(
            config_object(value, names=names), config=config, base=config.parent
        )
    )
