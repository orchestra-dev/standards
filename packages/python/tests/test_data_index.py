from ast import (
    AnnAssign,
    Expr,
    Import,
    ListComp,
    Subscript,
    expr,
    parse,
    stmt,
    unparse,
    walk,
)
from typing import Final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base.schema import EMPTY_MAPPING
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.data_index import (
    assigned_value,
    assignments,
    bound_targets,
    imported_bases,
    imported_module,
    imported_type_application,
    is_type_reference,
    reference,
    regex_annotation,
    regex_value,
    scoped_bindings,
    subscriptions,
    type_argument,
    type_contexts,
)

MODULES: Final = FrozenOrderedDict.of({
    "re": "re",
    "typing": "typing",
    "typing_extensions": "typing_extensions",
})


def expression(text: str) -> expr:
    return parse(text, mode="eval").body


def statement(text: str) -> stmt:
    (node,) = parse(text).body
    return node


def subscript(text: str) -> Subscript:
    node = expression(text)
    assert isinstance(node, Subscript)
    return node


def bound(text: str) -> FrozenList[tuple[str, str]]:
    return FrozenList(assignments(statement(text), bindings=MODULES))


def contexts(text: str) -> FrozenList[str]:
    match statement(text):
        case Expr(value=node) | node:
            return FrozenList(
                unparse(context) for context in type_contexts(node)
            )


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList((
        ("dict", EMPTY_MAPPING, "class"),
        ("value", EMPTY_MAPPING, ""),
        ("value", FrozenOrderedDict.of({"value": "re.compile"}), "re.compile"),
        ("typing.List", MODULES, "typing.List"),
        ("typing.List[int]", MODULES, "class"),
        ("value[0]", EMPTY_MAPPING, ""),
        ("call()", EMPTY_MAPPING, ""),
    )),
)
def test_reference(
    text: str,
    bindings: Mapping[str, str],
    expected: str,
) -> None:
    assert reference(expression(text), bindings=bindings) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    FrozenList((
        ("re.Match", True),
        ("typing.List", True),
        ("collections.abc.Sequence", True),
        ("std.collections.FrozenList", True),
        ("std.FrozenList", False),
        ("std.other.FrozenList", False),
        ("List", False),
    )),
)
def test_is_type_reference(name: str, *, expected: bool) -> None:
    assert is_type_reference(name) is expected


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList((
        ("found", FrozenOrderedDict.of({"found": "pattern"}), "pattern"),
        ("found", EMPTY_MAPPING, ""),
        ("re.compile('a')", MODULES, "pattern"),
        ("re.search('a', b)", MODULES, "match"),
        ("compile('a')", EMPTY_MAPPING, ""),
        ("'a'", EMPTY_MAPPING, ""),
    )),
)
def test_regex_value(
    text: str,
    bindings: Mapping[str, str],
    expected: str,
) -> None:
    assert regex_value(expression(text), bindings=bindings) == expected


def test_regex_value_of_nothing() -> None:
    assert not regex_value(None, bindings=MODULES)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("re.Match[str]", "match"),
        ("re.Pattern", "pattern"),
        ("typing.Pattern[str]", "pattern"),
        ("re.Pattern[str] | None", "pattern"),
        ("None | re.Match[str]", "match"),
        ("int | None", ""),
        ("int", ""),
        ("re.Match[str] + re.Pattern[str]", ""),
    )),
)
def test_regex_annotation(text: str, expected: str) -> None:
    assert regex_annotation(expression(text), bindings=MODULES) == expected


def test_regex_annotation_of_nothing() -> None:
    assert not regex_annotation(None, bindings=MODULES)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("first", (("first", "value"),)),
        (
            "first, [second, *rest]",
            (("first", ""), ("second", ""), ("rest", "")),
        ),
        ("owner.field", ()),
    )),
)
def test_bound_targets(text: str, expected: Sequence[tuple[str, str]]) -> None:
    assert (
        FrozenList(bound_targets(expression(text), value="value")) == expected
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("import os", ("os", "os")),
        ("import os.path", ("os", "os")),
        ("import a.b.c", ("a", "a")),
        ("import a.b.c as d", ("d", "a.b.c")),
    )),
)
def test_imported_module(text: str, expected: tuple[str, str]) -> None:
    node = statement(text)
    assert isinstance(node, Import)
    (alias,) = node.names
    assert imported_module(alias) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("typing.List", "class"),
        ("re.compile('a')", "pattern"),
        ("value", ""),
    )),
)
def test_assigned_value(text: str, expected: str) -> None:
    assert assigned_value(expression(text), bindings=MODULES) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("import a.b as c", (("c", "a.b"),)),
        ("from a import b as c, d", (("c", "a.b"), ("d", "a.d"))),
        ("class A:\n    pass\n", (("A", "class"),)),
        ("def f():\n    pass\n", (("f", ""),)),
        ("async def f():\n    pass\n", (("f", ""),)),
        ("type Alias = int", (("Alias", "class"),)),
        ("A = B = typing.List", (("A", "class"), ("B", "class"))),
        ("a, b = re.compile('a'), 1", (("a", ""), ("b", ""))),
        ("found = re.compile('a')", (("found", "pattern"),)),
        ("found: re.Pattern[str] = value", (("found", "pattern"),)),
        ("found: object = re.match('a', b)", (("found", "match"),)),
        ("found: object = value", (("found", ""),)),
        (
            "for found in re.finditer('a', b):\n    pass\n",
            (("found", "match"),),
        ),
        ("for item in items:\n    pass\n", (("item", ""),)),
        ("value + 1", ()),
    )),
)
def test_assignments(text: str, expected: Sequence[tuple[str, str]]) -> None:
    assert bound(text) == expected


def test_assignments_bind_comprehension_targets() -> None:
    comprehension = expression("[m for m in re.finditer('a', b)]")
    assert isinstance(comprehension, ListComp)
    (generator,) = comprehension.generators
    assert FrozenList(assignments(generator, bindings=MODULES)) == (
        ("m", "match"),
    )


def test_assignments_bind_walrus_targets() -> None:
    walrus = expression("(found := re.match('a', b))")
    assert FrozenList(assignments(walrus, bindings=MODULES)) == (
        ("found", "match"),
    )


def test_scope_sees_later_imports() -> None:
    tree = parse("Alias = typing.List\nimport typing\n")
    assert scoped_bindings(tree, outer=EMPTY_MAPPING) == FrozenOrderedDict.of({
        "Alias": "class",
        "typing": "typing",
    })


def test_scope_forgets_conflicting_bindings() -> None:
    tree = parse("import re\nfound = re.compile('a')\nfound = 1\n")
    assert scoped_bindings(tree, outer=EMPTY_MAPPING) == FrozenOrderedDict.of({
        "re": "re",
        "found": "",
    })


def test_scope_forgets_bindings_that_disagree_with_earlier_ones() -> None:
    tree = parse("import re\nfound = 1\nfound = re.compile('a')\n")
    assert scoped_bindings(tree, outer=EMPTY_MAPPING) == FrozenOrderedDict.of({
        "re": "re",
        "found": "",
    })


def test_scope_keeps_agreeing_bindings() -> None:
    tree = parse(
        "import re\nfound = re.compile('a')\nfound = re.compile('b')\n",
    )
    assert scoped_bindings(tree, outer=EMPTY_MAPPING) == FrozenOrderedDict.of({
        "re": "re",
        "found": "pattern",
    })


def test_scope_binds_type_parameters_and_parameters() -> None:
    function = statement(
        "def f[T](found: re.Match[str], other: T) -> T:\n    return other\n",
    )
    assert scoped_bindings(
        function,
        outer=FrozenOrderedDict.of({"re": "re"}),
    ) == FrozenOrderedDict.of({
        "re": "re",
        "T": "class",
        "found": "match",
        "other": "",
    })


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList((
        ("[int, str]", EMPTY_MAPPING, True),
        ("(int, str)", EMPTY_MAPPING, True),
        ("[int, value]", EMPTY_MAPPING, False),
        ("[int, int]", FrozenOrderedDict.of({"int": ""}), False),
        ("int | str", EMPTY_MAPPING, True),
        ("int | value", EMPTY_MAPPING, False),
        ("value | int", EMPTY_MAPPING, False),
        ("typing.List[int]", MODULES, True),
        ("value[int]", EMPTY_MAPPING, False),
        ("typing.List", MODULES, True),
        ("value.List", EMPTY_MAPPING, False),
        ("Path", FrozenOrderedDict.of({"Path": "pathlib.Path"}), True),
        ("KEY", FrozenOrderedDict.of({"KEY": "handlers.KEY"}), False),
    )),
)
def test_type_argument(
    text: str,
    bindings: Mapping[str, str],
    *,
    expected: bool,
) -> None:
    assert type_argument(expression(text), bindings=bindings) is expected


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList((
        ("typing.List[int]", MODULES, True),
        ("typing.List[value]", MODULES, False),
        ("value.List[int]", EMPTY_MAPPING, False),
        ("List[int]", FrozenOrderedDict.of({"List": "List"}), False),
    )),
)
def test_imported_type_application(
    text: str,
    bindings: Mapping[str, str],
    *,
    expected: bool,
) -> None:
    assert (
        imported_type_application(subscript(text), bindings=bindings)
        is expected
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("class A(B, pkg.C[Port], c[Port], pkg.D): ...", ("pkg.C[Port]",)),
        ("class A(Local[Port]): ...", ()),
        ("pkg.C[Port]", ()),
    )),
)
def test_imported_bases(text: str, expected: Sequence[str]) -> None:
    bindings = FrozenOrderedDict.of({"pkg": "pkg", "Local": ".local.Local"})
    node = next(iter(parse(text).body))
    assert (
        FrozenList(
            unparse(base) for base in imported_bases(node, bindings=bindings)
        )
        == expected
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("class A(B, C[int]):\n    pass\n", ("B", "C[int]")),
        ("Alias: int = a.B[int]", ()),
        ("type Alias = a.B[int]", ("a.B[int]",)),
        ("other(a.B[int], value)", ()),
        ("a.B[int](value)", ("a.B[int]",)),
        ("value + 1", ()),
    )),
)
def test_type_contexts(text: str, expected: Sequence[str]) -> None:
    assert contexts(text) == expected


def test_subscriptions_keep_outer_annotations_in_typed_scopes() -> None:
    tree = parse("class A(Base):\n    field: Box[int]\n")
    annotations = FrozenList(
        node.annotation for node in walk(tree) if isinstance(node, AnnAssign)
    )
    assert FrozenList(subscriptions(tree, annotations=annotations)) == ()
