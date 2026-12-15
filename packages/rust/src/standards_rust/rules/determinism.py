from itertools import pairwise
from typing import Final
lazy from collections.abc import Iterator

from checks.base.exceptions import Issue, RuleId
from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict, FrozenOrderedSet, ReadableMapping
from tree_sitter import Parser
lazy from checks.base.comments import Source

from standards_rust.rules.sources import (
    RUST,
    RUST_CODE,
    is_test_only,
    node_text,
    rust_attribute,
    rust_trees,
)
from standards_rust.rules.use_paths import path_of, rust_imports
lazy from standards_rust.rules.sources import SyntaxNode

PROFILE_OVERRIDE: Final = "proptest-profile-override"
NONDETERMINISTIC_INPUT: Final = "nondeterministic-test-input"
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(PROFILE_OVERRIDE): Guided(
        note="Use the shared proptest profile for the case count and seed.",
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

NO_CONFIGS: Final[FrozenOrderedSet[str]] = FrozenOrderedSet()

type Bindings = FrozenOrderedDict[str, str]


def scope_bindings(node: SyntaxNode, inherited: Bindings) -> Bindings:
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


def in_test(node: SyntaxNode) -> bool:
    if node.type not in ITEMS:
        return False
    prior = node.prev_named_sibling
    while prior is not None and prior.type in {
        "attribute_item",
        "line_comment",
        "block_comment",
    }:
        if prior.type == "attribute_item" and test_attribute(prior):
            return True
        prior = prior.prev_named_sibling
    return False


def finding(
    file: str, node: SyntaxNode, *, offset: int, rule: str, detail: str
) -> Issue:
    return Issue(
        location=f"{file}:{node.start_point.row + 1 + offset}",
        message=f"[{rule}] {detail}",
        rule=rule,
    )


def config_fields(node: SyntaxNode, bindings: Bindings) -> Iterator[SyntaxNode]:
    name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")
    if (
        name is not None
        and body is not None
        and canonical(name, bindings) in CONFIGS
    ):
        for initializer in body.named_children:
            field = initializer.child_by_field_name("field")
            if field is not None and node_text(field) in OWNED_FIELDS:
                yield field
            elif (
                initializer.type == "shorthand_field_initializer"
                and node_text(initializer) in OWNED_FIELDS
            ):
                yield initializer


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
            return (
                canonical(function, bindings).rpartition("::")[0]
                if function is not None
                else ""
            )
        case _:
            return ""


def local_config(
    node: SyntaxNode,
    *,
    bindings: Bindings,
    configs: FrozenOrderedSet[str],
) -> FrozenOrderedSet[str]:
    pattern = node.child_by_field_name("pattern")
    if pattern is None or pattern.type != "identifier":
        return configs
    name = FrozenOrderedSet((node_text(pattern),))
    if config_type(node, bindings) in CONFIGS:
        return configs | name
    return configs - name


def assigned_config_field(
    node: SyntaxNode, configs: FrozenOrderedSet[str]
) -> SyntaxNode | None:
    receiver = node.child_by_field_name("left")
    if receiver is None or receiver.type != "field_expression":
        return None
    value = receiver.child_by_field_name("value")
    field = receiver.child_by_field_name("field")
    if value is not None and field is not None and node_text(value) in configs:
        return field if node_text(field) in OWNED_FIELDS else None
    return None


def profile_field(field: SyntaxNode) -> tuple[SyntaxNode, str, str]:
    return (
        field,
        PROFILE_OVERRIDE,
        f"proptest field `{node_text(field)}` belongs to the shared profile",
    )


def syntax_findings(
    node: SyntaxNode, bindings: Bindings, configs: FrozenOrderedSet[str]
) -> Iterator[tuple[SyntaxNode, str, str]]:
    if node.type == "struct_expression":
        yield from map(profile_field, config_fields(node, bindings))
    if node.type in {"assignment_expression", "compound_assignment_expr"}:
        field = assigned_config_field(node, configs)
        if field is not None:
            yield profile_field(field)
    if node.type == "call_expression":
        function = node.child_by_field_name("function")
        if function is None:
            return
        path = canonical(function, bindings)
        if path in NONDETERMINISTIC_CALLS:
            yield (
                function,
                NONDETERMINISTIC_INPUT,
                f"`{path}` draws a nondeterministic input in a test",
            )
        if path.removesuffix("::with_cases") in CONFIGS and path.endswith(
            "::with_cases"
        ):
            yield (
                function,
                PROFILE_OVERRIDE,
                "proptest case count belongs to the shared profile",
            )


def checked_syntax(
    node: SyntaxNode,
    *,
    bindings: Bindings,
    testing: bool,
    offset: int = 0,
    configs: FrozenOrderedSet[str] = NO_CONFIGS,
) -> Iterator[tuple[SyntaxNode, int, str, str]]:
    if node.type in SCOPES:
        bindings = scope_bindings(node, bindings)
        testing = testing or any(
            is_test_only(child)
            for child in node.named_children
            if child.type == "inner_attribute_item"
        )
    testing = testing or in_test(node)
    if testing:
        for source, rule, detail in syntax_findings(node, bindings, configs):
            yield source, offset, rule, detail
    if node.type in {"macro_invocation", "inner_attribute_item"}:
        yield from checked_expansion(
            node, bindings=bindings, testing=testing, offset=offset
        )
    for child in node.named_children:
        if child.type not in {"token_tree", "parameters"}:
            yield from checked_syntax(
                child,
                bindings=bindings,
                testing=testing,
                offset=offset,
                configs=configs,
            )
        if testing and child.type == "let_declaration":
            configs = local_config(child, bindings=bindings, configs=configs)


def checked_expansion(
    node: SyntaxNode,
    *,
    bindings: Bindings,
    testing: bool,
    offset: int,
) -> Iterator[tuple[SyntaxNode, int, str, str]]:
    macro = node.child_by_field_name("macro")
    if macro is not None:
        name = canonical(macro, bindings)
        tree = next(
            (
                child
                for child in node.named_children
                if child.type == "token_tree"
            ),
            None,
        )
        if tree is not None and name in PROPERTIES:
            yield from checked_strategies(
                tree, bindings=bindings, offset=offset
            )
            yield from checked_tree(tree, bindings=bindings, offset=offset)
        elif (
            tree is not None
            and testing
            and name.rsplit("::", 1)[-1] in ASSERTIONS
        ):
            yield from checked_tree(
                tree, bindings=bindings, offset=offset, prefix="check("
            )
    elif testing and rust_attribute(node).name == "proptest_config":
        attribute = node.named_children[0]
        arguments = attribute.child_by_field_name("arguments")
        if arguments is not None:
            yield from checked_tree(
                arguments, bindings=bindings, offset=offset, prefix="check("
            )


def property_parameters(tree: SyntaxNode) -> Iterator[SyntaxNode]:
    for (keyword, _), (_, arguments) in pairwise(pairwise(tree.children)):
        if (
            keyword.type == "fn"
            and arguments.type == "token_tree"
            and node_text(arguments).startswith("(")
        ):
            yield arguments


def strategy_arguments(tree: SyntaxNode) -> str:
    # Replace the property DSL's binding separators with argument separators
    # so the Rust parser can read the strategy expressions.
    source = node_text(tree).encode()
    separators = (
        token.start_byte - tree.start_byte
        for token in tree.children
        if node_text(token) == "in"
    )
    boundaries = (1, *separators, len(source) - 1)
    head, *tail = (source[left:right] for left, right in pairwise(boundaries))
    return b"".join((head, *(b", " + piece[2:] for piece in tail))).decode()


def checked_strategies(
    tree: SyntaxNode, *, bindings: Bindings, offset: int
) -> Iterator[tuple[SyntaxNode, int, str, str]]:
    for arguments in property_parameters(tree):
        text = f"check({strategy_arguments(arguments)})"
        root = Parser(RUST).parse(text.encode()).root_node
        yield from checked_syntax(
            root,
            bindings=bindings,
            testing=True,
            offset=offset + arguments.start_point.row,
        )


def checked_tree(
    tree: SyntaxNode, *, bindings: Bindings, offset: int, prefix: str = ""
) -> Iterator[tuple[SyntaxNode, int, str, str]]:
    # Macro bodies are token trees. Parse property items and assertion arguments
    # as Rust so comments and literals remain opaque and uses resolve normally.
    suffix = ")" if prefix else ""
    text = f"{prefix}{node_text(tree)[1:-1]}{suffix}"
    root = Parser(RUST).parse(text.encode()).root_node
    yield from checked_syntax(
        root,
        bindings=bindings,
        testing=True,
        offset=offset + tree.start_point.row,
    )


def test_input_issues(sources: ReadableMapping[str, Source]) -> Iterator[Issue]:
    for file, root in rust_trees(sources):
        side = RUST_CODE.side(file)
        if side is None:
            continue
        testing = side == "tests"
        for node, offset, rule, detail in checked_syntax(
            root, bindings=FrozenOrderedDict(), testing=testing
        ):
            yield finding(file, node, offset=offset, rule=rule, detail=detail)
