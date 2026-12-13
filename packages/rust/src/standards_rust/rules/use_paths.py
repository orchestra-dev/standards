lazy from collections.abc import Iterator

from standards_rust.rules.sources import node_text
lazy from standards_rust.rules.sources import SyntaxNode


def path_of(node: SyntaxNode) -> str:
    name = node.child_by_field_name("name")
    path = node.child_by_field_name("path")
    if name is not None:
        prefix = f"{path_of(path)}::" if path is not None else ""
        return f"{prefix}{path_of(name)}"
    return node_text(node).removeprefix("r#")


def use_entries(
    node: SyntaxNode,
    *,
    prefix: str = "",
) -> Iterator[tuple[str, str]]:
    path = node.child_by_field_name("path")
    match node.type:
        case "use_list":
            for child in node.named_children:
                yield from use_entries(child, prefix=prefix)
        case "scoped_use_list":
            group = node.child_by_field_name("list")
            scope = f"{path_of(path)}::" if path is not None else ""
            if group is not None:
                yield from use_entries(group, prefix=f"{prefix}{scope}")
        case "use_wildcard":
            child = next(iter(node.named_children), None)
            imported = (
                f"{prefix}{path_of(child)}"
                if child is not None
                else prefix.removesuffix("::")
            )
            yield "*", imported
        case _:
            alias = node.child_by_field_name("alias")
            target = path_of(node if alias is None or path is None else path)
            imported = (
                prefix.removesuffix("::")
                if target == "self"
                else f"{prefix}{target}"
            )
            _, _, member = imported.rpartition("::")
            name = path_of(alias) if alias is not None else member
            yield name, imported


def rust_imports(node: SyntaxNode) -> Iterator[tuple[str, str]]:
    argument = node.child_by_field_name("argument")
    if argument is not None:
        yield from use_entries(argument)
