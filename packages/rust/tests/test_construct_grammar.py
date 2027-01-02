from typing import Final
lazy from collections.abc import Iterator
lazy from pathlib import Path

import tree_sitter_rust
from checks.runtime.payloads import RuleMatcher
from checks.runtime.schemas import decode_definition
from standards_testkit.helpers import STANDARDS, ok
from std.collections import FrozenList, FrozenOrderedSet
from tree_sitter import Language
lazy from std.collections import OrderedSequence, OrderedSet

RULES: Final = STANDARDS / "packages/rust/src/standards_rust/config/rules/rules"
BARE: Final = FrozenOrderedSet("kind")
UNION: Final = FrozenOrderedSet("any")

ALLOWED: Final = FrozenOrderedSet[str](
    "abstract_type",
    "array_expression",
    "array_type",
    "assignment_expression",
    "async_block",
    "attribute",
    "attribute_item",
    "await_expression",
    "base_field_initializer",
    "binary_expression",
    "block",
    "boolean_literal",
    "bounded_type",
    "break_expression",
    "call_expression",
    "captured_pattern",
    "char_literal",
    "closure_expression",
    "compound_assignment_expr",
    "const_item",
    "else_clause",
    "dynamic_type",
    "empty_statement",
    "enum_item",
    "enum_variant",
    "expression_statement",
    "field_declaration",
    "field_expression",
    "field_initializer",
    "field_pattern",
    "float_literal",
    "for_expression",
    "function_item",
    "function_type",
    "generic_function",
    "generic_pattern",
    "generic_type",
    "generic_type_with_turbofish",
    "identifier",
    "if_expression",
    "impl_item",
    "inner_attribute_item",
    "integer_literal",
    "let_declaration",
    "lifetime",
    "lifetime_parameter",
    "loop_expression",
    "macro_definition",
    "macro_invocation",
    "match_expression",
    "mod_item",
    "mut_pattern",
    "negative_literal",
    "or_pattern",
    "parameter",
    "parenthesized_expression",
    "primitive_type",
    "range_expression",
    "range_pattern",
    "raw_string_literal",
    "reference_expression",
    "reference_pattern",
    "reference_type",
    "remaining_field_pattern",
    "scoped_identifier",
    "scoped_type_identifier",
    "self_parameter",
    "shebang",
    "shorthand_field_initializer",
    "slice_pattern",
    "source_file",
    "string_literal",
    "struct_expression",
    "struct_item",
    "struct_pattern",
    "trait_bounds",
    "try_expression",
    "tuple_expression",
    "tuple_pattern",
    "tuple_struct_pattern",
    "tuple_type",
    "type_identifier",
    "type_parameter",
    "unary_expression",
    "unit_expression",
    "unit_type",
    "use_declaration",
    "visibility_modifier",
)

PARTS: Final = FrozenOrderedSet[str](
    "arguments",
    "associated_type",
    "closure_parameters",
    "crate",
    "declaration_list",
    "enum_variant_list",
    "escape_sequence",
    "extern_modifier",
    "field_declaration_list",
    "field_identifier",
    "field_initializer_list",
    "fragment_specifier",
    "function_modifiers",
    "function_signature_item",
    "label",
    "let_chain",
    "let_condition",
    "macro_rule",
    "match_arm",
    "match_block",
    "match_pattern",
    "metavariable",
    "mutable_specifier",
    "ordered_field_declaration_list",
    "parameters",
    "qualified_type",
    "removed_trait_bound",
    "scoped_use_list",
    "self",
    "shorthand_field_identifier",
    "string_content",
    "super",
    "token_binding_pattern",
    "token_repetition",
    "token_repetition_pattern",
    "token_tree",
    "token_tree_pattern",
    "type_arguments",
    "type_parameters",
    "use_bounds",
    "use_list",
    "where_predicate",
)

COMMENTS: Final = FrozenOrderedSet[str](
    "block_comment",
    "doc_comment",
    "inner_doc_comment_marker",
    "line_comment",
    "outer_doc_comment_marker",
)


def grammar_kinds() -> FrozenOrderedSet[str]:
    rust = Language(tree_sitter_rust.language())
    named = (
        rust.node_kind_for_id(kind)
        for kind in range(rust.node_kind_count)
        if rust.node_kind_is_named(kind) and rust.node_kind_is_visible(kind)
    )
    return FrozenOrderedSet.of(
        sorted(kind for kind in named if kind is not None)
    )


def matcher_of(path: Path) -> RuleMatcher:
    definition = path.read_text(encoding="utf-8")
    matcher = ok(decode_definition(definition)).get("rule")
    assert matcher is not None, path
    return matcher


def matchers() -> OrderedSequence[RuleMatcher]:
    return FrozenList.of(
        matcher_of(path) for path in sorted(RULES.glob("*.yml"))
    )


def named_kinds(matcher: RuleMatcher) -> Iterator[str]:
    yield from (kind for kind in (matcher.get("kind"),) if kind is not None)
    for nested in (*matcher.get("any", ()), *matcher.get("all", ())):
        yield from named_kinds(nested)


def kinds_banned_outright(matcher: RuleMatcher) -> Iterator[str]:
    if FrozenOrderedSet.of(matcher) == BARE:
        yield from named_kinds(matcher)
    if FrozenOrderedSet.of(matcher) == UNION:
        for nested in matcher.get("any", ()):
            yield from kinds_banned_outright(nested)


def denied() -> OrderedSet[str]:
    classified = FrozenOrderedSet(*ALLOWED, *PARTS, *COMMENTS)
    return FrozenOrderedSet.of(
        kind
        for matcher in matchers()
        for kind in named_kinds(matcher)
        if kind not in classified
    )


def test_every_grammar_kind_is_allowed_or_denied() -> None:
    classified = (*ALLOWED, *PARTS, *COMMENTS, *denied())
    assert [kind for kind in grammar_kinds() if kind not in classified] == []


def test_every_classified_kind_is_in_the_grammar() -> None:
    kinds = grammar_kinds()
    classified = (*ALLOWED, *PARTS, *COMMENTS, *denied())
    assert [kind for kind in classified if kind not in kinds] == []


def test_a_kind_has_one_class() -> None:
    classified = FrozenList(*ALLOWED, *PARTS, *COMMENTS)
    assert len(FrozenOrderedSet.of(classified)) == len(classified)


def test_no_rule_denies_an_allowed_kind() -> None:
    assert [
        kind
        for matcher in matchers()
        for kind in kinds_banned_outright(matcher)
        if kind in ALLOWED
    ] == []
