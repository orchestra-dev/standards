from ast import (
    AnnAssign,
    Import,
    ListComp,
    expr,
    parse,
    stmt,
    walk,
)
from pathlib import Path
from typing import Final

import pytest
from librarian.shell.python_symbols import symbol_kinds
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from standards_python.rules.data_index import (
    assignments,
    bound_targets,
    imported_module,
    reference,
    regex_annotation,
    regex_value,
    scoped_bindings,
    subscriptions,
)

MODULES: Final = FrozenOrderedDict.of({
    "re": "re",
    "typing": "typing",
    "typing_extensions": "typing_extensions",
})


def expression(text: str) -> expr:
    return parse(text, mode="eval").body


def statement(text: str) -> stmt:
    [node] = parse(text).body
    return node


def bound(text: str) -> FrozenList[tuple[str, str]]:
    node = statement(text)
    return FrozenList.of(assignments(node, bindings=MODULES))


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList(
        ("dict", FrozenOrderedDict[str, str](), ""),
        ("value", FrozenOrderedDict[str, str](), ""),
        ("value", FrozenOrderedDict.of({"value": "re.compile"}), "re.compile"),
        ("typing.List", MODULES, "typing.List"),
        ("value[0]", FrozenOrderedDict[str, str](), ""),
        ("call()", FrozenOrderedDict[str, str](), ""),
    ),
)
def test_reference(
    text: str,
    bindings: OrderedMapping[str, str],
    expected: str,
) -> None:
    assert reference(expression(text), bindings=bindings) == expected


@pytest.mark.parametrize(
    ("text", "bindings", "expected"),
    FrozenList(
        ("found", FrozenOrderedDict.of({"found": "pattern"}), "pattern"),
        ("found", FrozenOrderedDict[str, str](), ""),
        ("re.compile('a')", MODULES, "pattern"),
        ("re.search('a', b)", MODULES, "match"),
        ("compile('a')", FrozenOrderedDict[str, str](), ""),
        ("'a'", FrozenOrderedDict[str, str](), ""),
    ),
)
def test_regex_value(
    text: str,
    bindings: OrderedMapping[str, str],
    expected: str,
) -> None:
    assert regex_value(expression(text), bindings=bindings) == expected


def test_regex_value_of_nothing() -> None:
    assert not regex_value(None, bindings=MODULES)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList(
        ("re.Match[str]", "match"),
        ("re.Pattern", "pattern"),
        ("typing.Pattern[str]", "pattern"),
        ("re.Pattern[str] | None", "pattern"),
        ("None | re.Match[str]", "match"),
        ("int | None", ""),
        ("int", ""),
        ("re.Match[str] + re.Pattern[str]", ""),
    ),
)
def test_regex_annotation(text: str, expected: str) -> None:
    assert regex_annotation(expression(text), bindings=MODULES) == expected


def test_regex_annotation_of_nothing() -> None:
    assert not regex_annotation(None, bindings=MODULES)


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList(
        ("first", (("first", "value"),)),
        (
            "first, [second, *rest]",
            (("first", ""), ("second", ""), ("rest", "")),
        ),
        ("owner.field", ()),
    ),
)
def test_bound_targets(
    text: str,
    expected: OrderedSequence[tuple[str, str]],
) -> None:
    target = expression(text)
    assert FrozenList.of(bound_targets(target, value="value")) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList(
        ("import os", ("os", "os")),
        ("import os.path", ("os", "os")),
        ("import a.b.c", ("a", "a")),
        ("import a.b.c as d", ("d", "a.b.c")),
    ),
)
def test_imported_module(text: str, expected: tuple[str, str]) -> None:
    node = statement(text)
    assert isinstance(node, Import)
    [alias] = node.names
    assert imported_module(alias) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList(
        ("import a.b as c", (("c", "a.b"),)),
        ("from a import b as c, d", (("c", "a.b"), ("d", "a.d"))),
        ("class A:\n    pass\n", (("A", ""),)),
        ("def f():\n    pass\n", (("f", ""),)),
        ("async def f():\n    pass\n", (("f", ""),)),
        ("type Alias = int", (("Alias", ""),)),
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
    ),
)
def test_assignments(
    text: str,
    expected: OrderedSequence[tuple[str, str]],
) -> None:
    assert bound(text) == expected


def test_assignments_bind_comprehension_targets() -> None:
    comprehension = expression("[m for m in re.finditer('a', b)]")
    assert isinstance(comprehension, ListComp)
    [generator] = comprehension.generators
    assert FrozenList.of(assignments(generator, bindings=MODULES)) == (
        ("m", "match"),
    )


def test_assignments_bind_walrus_targets() -> None:
    walrus = expression("(found := re.match('a', b))")
    assert FrozenList.of(assignments(walrus, bindings=MODULES)) == (
        ("found", "match"),
    )


def test_scope_sees_later_imports() -> None:
    tree = parse("found = re.compile('a')\nimport re\n")
    assert scoped_bindings(
        tree, outer=FrozenOrderedDict()
    ) == FrozenOrderedDict.of({
        "found": "pattern",
        "re": "re",
    })


def test_scope_forgets_conflicting_bindings() -> None:
    tree = parse("import re\nfound = re.compile('a')\nfound = 1\n")
    assert scoped_bindings(
        tree, outer=FrozenOrderedDict()
    ) == FrozenOrderedDict.of({
        "re": "re",
        "found": "",
    })


def test_scope_forgets_bindings_that_disagree_with_earlier_ones() -> None:
    tree = parse("import re\nfound = 1\nfound = re.compile('a')\n")
    assert scoped_bindings(
        tree, outer=FrozenOrderedDict()
    ) == FrozenOrderedDict.of({
        "re": "re",
        "found": "",
    })


def test_scope_keeps_agreeing_bindings() -> None:
    tree = parse(
        "import re\nfound = re.compile('a')\nfound = re.compile('b')\n",
    )
    assert scoped_bindings(
        tree, outer=FrozenOrderedDict()
    ) == FrozenOrderedDict.of({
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
        "T": "",
        "found": "match",
        "other": "",
    })


def test_subscriptions_keep_outer_annotations_in_typed_scopes() -> None:
    tree = parse("class A(Base):\n    field: Box[int]\n")
    annotations = FrozenList.of(
        node.annotation for node in walk(tree) if isinstance(node, AnnAssign)
    )
    kinds = symbol_kinds(tree, file=Path("m.py"), root=Path.cwd())
    assert (
        FrozenList.of(subscriptions(tree, annotations=annotations, kinds=kinds))
        == ()
    )
