from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterator

from checks.base.exceptions import Issue, RuleId
from checks.base.guidance import Guided, Topic
from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import amend, record, to
from tree_sitter import Parser
lazy from checks.base.comments import Source
lazy from checks.base.sides import Side

from standards_rust.rules.sources import (
    RUST,
    RUST_CODE,
    SiblingDirection,
    attribute_of,
    is_test_only,
    node_text,
    rust_attribute,
    rust_trees,
    siblings,
)
from standards_rust.rules.use_paths import path_of, rust_imports
lazy from standards_rust.rules.sources import SyntaxNode

PROFILE_OVERRIDE: Final = "proptest-profile-override"
NONDETERMINISTIC_INPUT: Final = "nondeterministic-test-input"
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(PROFILE_OVERRIDE): Guided(
        note=(
            "Use the shared proptest profile and a strategy per core type."
            " Test shell behavior with examples at its seam and replay"
            " counterexamples as explicit test cases."
        ),
        topic=Topic.TESTS,
    ),
    RuleId(NONDETERMINISTIC_INPUT): Guided(
        note="Use a proptest strategy, fixed data, or a controlled clock.",
        topic=Topic.TESTS,
    ),
})

CONFIGS: Final = FrozenOrderedSet((
    "proptest::prelude::ProptestConfig",
    "proptest::test_runner::Config",
))
OWNED_FIELDS: Final = FrozenOrderedSet(("cases", "rng_seed"))
PROPERTIES: Final = FrozenOrderedSet((
    "proptest::proptest",
    "proptest::prelude::proptest",
))
TEST_ATTRIBUTES: Final = FrozenOrderedSet((
    "test",
    "tokio::test",
    "async_std::test",
))
NONDETERMINISTIC_CALLS: Final = FrozenOrderedSet((
    "rand::random",
    "rand::random_bool",
    "rand::random_iter",
    "rand::random_range",
    "rand::rng",
    "rand::thread_rng",
    "rand::rngs::StdRng::from_entropy",
    "rand::rngs::SmallRng::from_entropy",
    "rand::rngs::ThreadRng::default",
    "getrandom::fill",
    "getrandom::getrandom",
    "getrandom::u32",
    "getrandom::u64",
    "std::time::Instant::now",
    "std::time::SystemTime::now",
    "tokio::time::Instant::now",
    "chrono::Local::now",
    "chrono::Utc::now",
    "time::OffsetDateTime::now_local",
    "time::OffsetDateTime::now_utc",
    "uuid::Uuid::new_v4",
    "uuid::Uuid::now_v1",
    "uuid::Uuid::now_v6",
    "uuid::Uuid::now_v7",
))
ASSERTIONS: Final = FrozenOrderedSet((
    "assert",
    "assert_eq",
    "assert_ne",
    "debug_assert",
    "debug_assert_eq",
    "debug_assert_ne",
    "prop_assert",
    "prop_assert_eq",
    "prop_assert_ne",
))

ITEMS: Final = FrozenOrderedSet((
    "const_item",
    "function_item",
    "impl_item",
    "macro_invocation",
    "mod_item",
    "static_item",
))
SCOPES: Final = FrozenOrderedSet(("source_file", "block", "declaration_list"))

type Bindings = OrderedMapping[str, str]


@final
@record
class Scope:
    path: PurePosixPath
    side: Side
    bindings: FrozenOrderedDict[str, str] = FrozenOrderedDict()
    offset: int = 0


def scope_bindings(
    node: SyntaxNode,
    inherited: Bindings,
) -> FrozenOrderedDict[str, str]:
    declarations = FrozenOrderedDict(
        (node_text(name), f"self::{node_text(name)}")
        for child in node.named_children
        if child.type
        in {"mod_item", "struct_item", "type_item", "function_item"}
        if (name := child.child_by_field_name("name")) is not None
    )
    imports = FrozenOrderedDict(
        (name, imported)
        for child in node.named_children
        if child.type == "use_declaration"
        for name, imported in rust_imports(child)
        if name != "*"
    )
    prelude = FrozenOrderedDict(
        (name, f"proptest::prelude::{name}")
        for child in node.named_children
        if child.type == "use_declaration"
        if ("*", "proptest::prelude") in rust_imports(child)
        for name in ("ProptestConfig", "proptest")
    )
    return FrozenOrderedDict.of({
        **inherited,
        **prelude,
        **imports,
        **declarations,
    })


def canonical(node: SyntaxNode, bindings: Bindings) -> str:
    if node.type == "generic_function":
        function = node.child_by_field_name("function")
        if function is not None:
            return canonical(function, bindings)
    path = path_of(node)
    if node_text(node).lstrip().startswith("::"):
        return path.removeprefix("::")
    first, separator, rest = path.partition("::")
    return f"{bindings.get(first, first)}{separator}{rest}"


def test_attribute(node: SyntaxNode) -> bool:
    return is_test_only(node) or rust_attribute(node).name in TEST_ATTRIBUTES


def test_precedes(sibling: SyntaxNode | None) -> bool:
    if sibling is None or sibling.type not in {
        "attribute_item",
        "line_comment",
        "block_comment",
    }:
        return False
    return (
        sibling.type == "attribute_item" and test_attribute(sibling)
    ) or test_precedes(sibling.prev_named_sibling)


def in_test(node: SyntaxNode) -> bool:
    return node.type in ITEMS and test_precedes(node.prev_named_sibling)


def finding(node: SyntaxNode, scope: Scope, *, rule: str, detail: str) -> Issue:
    return Issue(
        location=f"{scope.path.as_posix()}:{node.start_point.row + 1 + scope.offset}",
        message=f"[{rule}] {detail}",
        rule=rule,
    )


def initialized_field(node: SyntaxNode) -> SyntaxNode | None:
    if node.type == "shorthand_field_initializer":
        return node
    return node.child_by_field_name("field")


def config_fields(node: SyntaxNode, bindings: Bindings) -> Iterator[SyntaxNode]:
    name = node.child_by_field_name("name")
    if name is None or canonical(name, bindings) not in CONFIGS:
        return
    body = node.child_by_field_name("body")
    if body is None:
        return
    yield from (
        field
        for initializer in body.named_children
        if (field := initialized_field(initializer)) is not None
        and node_text(field) in OWNED_FIELDS
    )


def config_type(node: SyntaxNode, bindings: Bindings) -> str:
    annotation = node.child_by_field_name("type")
    if annotation is not None:
        return canonical(annotation, bindings)
    value = node.child_by_field_name("value")
    if value is None:
        return ""
    match value.type:
        case "struct_expression":
            name = value.child_by_field_name("name")
            return canonical(name, bindings) if name is not None else ""
        case "call_expression":
            function = value.child_by_field_name("function")
            if function is None:
                return ""
            owner, _, _ = canonical(function, bindings).rpartition("::")
            return owner
        case _:
            return ""


def preceding_declarations(node: SyntaxNode) -> Iterator[SyntaxNode]:
    parent = node.parent
    if parent is None or node.type == "function_item":
        return
    if parent.type == "block":
        yield from (
            sibling
            for sibling in siblings(node, direction=SiblingDirection.EARLIER)
            if sibling.type == "let_declaration"
        )
    yield from preceding_declarations(parent)


def declares_local(node: SyntaxNode, *, name: str) -> bool:
    pattern = node.child_by_field_name("pattern")
    return (
        pattern is not None
        and pattern.type == "identifier"
        and node_text(pattern) == name
    )


def assigned_config_field(node: SyntaxNode, scope: Scope) -> SyntaxNode | None:
    receiver = node.child_by_field_name("left")
    if receiver is None or receiver.type != "field_expression":
        return None
    value = receiver.child_by_field_name("value")
    field = receiver.child_by_field_name("field")
    if (
        value is None
        or value.type != "identifier"
        or field is None
        or node_text(field) not in OWNED_FIELDS
    ):
        return None
    binding = next(
        (
            declaration
            for declaration in preceding_declarations(node)
            if declares_local(declaration, name=node_text(value))
        ),
        None,
    )
    if binding is not None and config_type(binding, scope.bindings) in CONFIGS:
        return field
    return None


def profile_field(field: SyntaxNode, scope: Scope) -> Issue:
    return finding(
        field,
        scope,
        rule=PROFILE_OVERRIDE,
        detail=f"proptest field `{node_text(field)}` belongs to the shared profile",
    )


def call_findings(node: SyntaxNode, scope: Scope) -> Iterator[Issue]:
    function = node.child_by_field_name("function")
    if function is None:
        return
    path = canonical(function, scope.bindings)
    if path in NONDETERMINISTIC_CALLS:
        yield finding(
            function,
            scope,
            rule=NONDETERMINISTIC_INPUT,
            detail=f"`{path}` draws a nondeterministic input in a test",
        )
    if (
        path.endswith("::with_cases")
        and path.removesuffix("::with_cases") in CONFIGS
    ):
        yield finding(
            function,
            scope,
            rule=PROFILE_OVERRIDE,
            detail="proptest case count belongs to the shared profile",
        )


def syntax_findings(node: SyntaxNode, scope: Scope) -> Iterator[Issue]:
    match node.type:
        case "struct_expression":
            for field in config_fields(node, scope.bindings):
                yield profile_field(field, scope)
        case "assignment_expression" | "compound_assignment_expr":
            field = assigned_config_field(node, scope)
            if field is not None:
                yield profile_field(field, scope)
        case "call_expression":
            yield from call_findings(node, scope)
        case _:
            return


def node_scope(node: SyntaxNode, enclosing: Scope) -> Scope:
    entered = (
        amend(enclosing, to(Scope, side="tests"))
        if enclosing.side == "sources" and in_test(node)
        else enclosing
    )
    if node.type not in SCOPES:
        return entered
    return amend(
        entered,
        to(
            Scope,
            bindings=scope_bindings(node, entered.bindings),
            side="tests"
            if any(
                is_test_only(child)
                for child in node.named_children
                if child.type == "inner_attribute_item"
            )
            else entered.side,
        ),
    )


def checked_syntax(node: SyntaxNode, scope: Scope) -> Iterator[Issue]:
    inside = node_scope(node, scope)
    if inside.side == "tests":
        yield from syntax_findings(node, inside)
    if node.type in {"macro_invocation", "inner_attribute_item"}:
        yield from checked_expansion(node, inside)
    for child in node.named_children:
        if child.type not in {"token_tree", "parameters"}:
            yield from checked_syntax(child, inside)


def checked_expansion(node: SyntaxNode, scope: Scope) -> Iterator[Issue]:
    macro = node.child_by_field_name("macro")
    if macro is not None:
        yield from checked_macro(
            node, scope, name=canonical(macro, scope.bindings)
        )
    elif (
        scope.side == "tests" and rust_attribute(node).name == "proptest_config"
    ):
        attribute = attribute_of(node)
        arguments = attribute.child_by_field_name("arguments")
        if arguments is not None:
            yield from checked_tree(arguments, scope, prefix="(")


def checked_macro(
    node: SyntaxNode,
    scope: Scope,
    *,
    name: str,
) -> Iterator[Issue]:
    tree = next(
        (child for child in node.named_children if child.type == "token_tree"),
        None,
    )
    if tree is None:
        return
    if name in PROPERTIES:
        yield from checked_strategies(tree, scope)
        yield from checked_tree(tree, scope)
    _, _, macro_name = name.rpartition("::")
    if scope.side == "tests" and macro_name in ASSERTIONS:
        yield from checked_tree(tree, scope, prefix="(")


def property_parameters(tree: SyntaxNode) -> Iterator[SyntaxNode]:
    for (keyword, _), (_, arguments) in pairwise(pairwise(tree.children)):
        if (
            keyword.type == "fn"
            and arguments.type == "token_tree"
            and node_text(arguments).startswith("(")
        ):
            yield arguments


def strategy_arguments(tree: SyntaxNode) -> str:
    source = node_text(tree).encode()
    binding_separators = (
        token.start_byte - tree.start_byte
        for token in tree.children
        if node_text(token) == "in"
    )
    boundaries = (1, *binding_separators, len(source) - 1)
    head, *tail = (source[left:right] for left, right in pairwise(boundaries))
    return b"".join((head, *(b", " + piece[2:] for piece in tail))).decode()


def checked_strategies(tree: SyntaxNode, scope: Scope) -> Iterator[Issue]:
    for arguments in property_parameters(tree):
        text = f"({strategy_arguments(arguments)})"
        yield from checked_text(text, scope, row=arguments.start_point.row)


def checked_text(text: str, scope: Scope, *, row: int) -> Iterator[Issue]:
    root = Parser(RUST).parse(text.encode()).root_node
    active = amend(scope, to(Scope, side="tests", offset=scope.offset + row))
    yield from checked_syntax(root, active)


def checked_tree(
    tree: SyntaxNode,
    scope: Scope,
    *,
    prefix: str = "",
) -> Iterator[Issue]:
    suffix = ")" if prefix else ""
    text = f"{prefix}{node_text(tree)[1:-1]}{suffix}"
    yield from checked_text(text, scope, row=tree.start_point.row)


def test_input_issues(sources: OrderedMapping[str, Source]) -> Iterator[Issue]:
    files = (
        (path, root)
        for file, root in rust_trees(sources)
        if RUST_CODE.holds(path := PurePosixPath(file))
    )
    for file, root in files:
        yield from checked_syntax(
            root,
            Scope(
                path=file,
                side=RUST_CODE.side(file) or "sources",
            ),
        )
