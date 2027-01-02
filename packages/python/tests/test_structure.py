from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.schema import EMPTY_MAPPING
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
lazy from checks.base.values import Outcome

from standards_python.rules.structure import run

WRAPS: Final = "STR001 `f` adds no behaviour; inline it"
TARGET: Final = "def g(x):\n    return x + 1\n\n"


def checked(
    paths: Iterable[PurePosixPath],
    texts: OrderedMapping[str, str],
) -> Outcome:
    exceptions = load(texts.get("exceptions.toml"))
    return run(
        FrozenOrderedDict.of_pairs(
            (path, texts.get(path.as_posix(), "")) for path in paths
        ),
        exceptions=exceptions,
    )


def findings(
    texts: OrderedMapping[str, str],
    exceptions: str | None = None,
) -> FrozenList[str]:
    files = FrozenOrderedDict.of({
        **texts,
        **(
            FrozenOrderedDict.of({"exceptions.toml": exceptions})
            if exceptions is not None
            else EMPTY_MAPPING
        ),
    })
    *found, _ = checked(map(PurePosixPath, texts), files).lines
    return FrozenList.of(found)


def test_clean_sources_pass() -> None:
    outcome = checked(
        (PurePosixPath("m.py"),), FrozenOrderedDict.of({"m.py": TARGET})
    )
    assert outcome.lines == ("All checks passed",)
    assert outcome.status == 0


WRAPPERS: Final = (
    (f"{TARGET}def f(x):\n    return g(x)\n", "4:1"),
    ("def f(x):\n    return x\n", "1:1"),
    (f"{TARGET}async def f(x, y):\n    return g(y, x)\n", "4:1"),
    (f'{TARGET}def f(x):\n    """Doc."""\n    return g(x)\n', "4:1"),
    (f"{TARGET}def f(*x, **y):\n    return g(x, y)\n", "4:1"),
    (f"{TARGET}class A:\n    def f(self, x):\n        return g(x)\n", "5:5"),
    ("class A:\n    pass\n\ndef f(x):\n    return A(x)\n", "4:1"),
    (f"{TARGET}def h():\n    def f(x):\n        return g(x)\n", "5:5"),
)


@pytest.mark.parametrize(("source", "expected"), WRAPPERS)
def test_a_trivial_wrapper_is_reported(source: str, expected: str) -> None:
    outcome = checked(
        (PurePosixPath("m.py"),), FrozenOrderedDict.of({"m.py": source})
    )
    assert outcome.lines == (f"m.py:{expected}: {WRAPS}", "Found 1 issues")
    assert outcome.status == 1


PACKAGE: Final = FrozenOrderedDict.of({
    "pkg/__init__.py": "",
    "pkg/a.py": TARGET,
    "pkg/b.py": "from pkg.a import g\n\ndef f(x):\n    return g(x)\n",
    "pkg/c.py": "from . import a\n\ndef f(x):\n    return a.g(x)\n",
})
NAMESPACE_PACKAGE: Final = FrozenOrderedDict.of({
    "src/pkg/a.py": TARGET,
    "src/pkg/b.py": "from pkg.a import g\n\ndef f(x):\n    return g(x)\n",
    "src/pkg/c.py": "from .a import g\n\ndef f(x):\n    return g(x)\n",
})


def test_a_wrapper_of_a_function_imported_from_the_scanned_sources() -> None:
    assert findings(PACKAGE) == (
        f"pkg/b.py:3:1: {WRAPS}",
        f"pkg/c.py:3:1: {WRAPS}",
    )


def test_a_wrapper_of_a_function_in_a_namespace_package_under_src() -> None:
    assert findings(NAMESPACE_PACKAGE) == (
        f"src/pkg/b.py:3:1: {WRAPS}",
        f"src/pkg/c.py:3:1: {WRAPS}",
    )


KEPT_WRAPPERS: Final = (
    "from ext import g\n\ndef f(x):\n    return g(x)\n",
    "def f(x):\n    return g(x)\n",
    f"{TARGET}@cache\ndef f(x):\n    return g(x)\n",
    f"{TARGET}class A:\n    def __call__(self, x):\n        return g(x)\n",
    f"{TARGET}class A(B):\n    def f(self, x):\n        return g(x)\n",
    f"{TARGET}class A(metaclass=M):\n    def f(self, x):\n        return g(x)\n",
    "def f(x):\n    return 1\n",
    f"{TARGET}def f(x):\n    return g(x=x)\n",
    f"{TARGET}def f(x):\n    return g(*x)\n",
    f"{TARGET}def f(x, y):\n    return g(x)\n",
    f"{TARGET}def f(x):\n    return g(x, x)\n",
    f"{TARGET}def f(x):\n    return g(x.y)\n",
    f"{TARGET}def f():\n    return g()\n",
    f"{TARGET}def f(x):\n    y = x\n    return g(y)\n",
    f"{TARGET}def f(x):\n    return g(x)\n    h(x)\n",
    'def f(x):\n    """Documented only."""\n',
    "def f(x):\n    return f(x)\n",
    "def f(x):\n    return\n",
    f"{TARGET}class A:\n    def f(self):\n        return self\n",
    f"{TARGET}class A:\n    def f(self, x):\n        return self.g(x)\n",
    f"{TARGET}if x:\n    def f(x):\n        return g(x)\n",
)


@pytest.mark.parametrize("source", KEPT_WRAPPERS)
def test_a_wrapper_with_a_reason_to_exist_is_not_reported(source: str) -> None:
    assert findings(FrozenOrderedDict.of({"m.py": source})) == ()


WRAPPER: Final = "def f(x):\n    return x\n"


def test_an_exception_drops_the_findings_in_its_paths() -> None:
    sources = FrozenOrderedDict.of({
        "a.py": WRAPPER,
        "b.py": TARGET,
        "c.py": WRAPPER,
    })
    assert findings(sources, entry("a.py", rule="STR001")) == (
        f"c.py:1:1: {WRAPS}",
    )


def test_an_exception_for_another_rule_drops_nothing() -> None:
    sources = FrozenOrderedDict.of({"a.py": WRAPPER})
    assert findings(sources, entry("a.py", rule="STR002")) == (
        f"a.py:1:1: {WRAPS}",
        "exceptions.toml (a.py, STR002): matches no finding; fix: remove the entry",
    )


ELIF_CHAIN: Final = """\
def f(x):
    if x == 1:  # 1
        return 1
    elif x == 2:  # 1 + 1
        return 2
    elif x == 3:  # 1 + 1
        return 3
    else:  # 1 + 1
        for y in x:  # 1 + 2
            {}
"""
BOOLEAN_RUN: Final = """\
def f(a, b, c, d):
    if a and b and c or d:  # 1, and three operators
        return 1
    while {}:  # 1, and its operators
        if c and not d:  # 1 + 1, and one operator
            continue  # 1
    return 0
"""
NESTED_FUNCTION: Final = """\
def f(xs):
    def g(x):
        if x:  # 1
            return [y for y in x if y]
        return {}
    for x in xs:  # 1
        key = lambda y: y if y else x  # 1 + 1
        if key(x):  # 1 + 1
            try:
                g(x)
            except ValueError:  # 1 + 2
                break  # 1
    return xs
"""
CLAUSES: Final = """\
def f(xs):
    for x in xs:  # 1
        try:
            pass
        except ValueError:  # 1 + 1
            continue  # 1
        else:  # 1 + 1
            pass
    else:  # 1 + 1
        while xs:  # 1 + 2
            pass
"""
ELSE_IF: Final = """\
def f(x):
    for y in x:  # 1
        pass
    if x:  # 1
        pass
    else:  # 1 + 1
        if y:  # 1 + 2
            pass
        else:  # 1 + 3
            pass
"""


def complex_function(score: int) -> str:
    return f"STR002 `f` has cognitive complexity {score}, above 10; flatten it"


ABOVE_THE_LIMIT: Final = (
    (ELIF_CHAIN.format("break  # 1"), 11),
    (BOOLEAN_RUN.format("a or b or c"), 11),
    (NESTED_FUNCTION.format("x if x else None  # 1"), 11),
    (CLAUSES, 11),
    (ELIF_CHAIN.format("pass").replace("x == 3:  #", "x and y:  # 1,"), 11),
    (ELSE_IF, 11),
)
AT_THE_LIMIT: Final = (
    ELIF_CHAIN.format("pass"),
    BOOLEAN_RUN.format("a or b"),
    NESTED_FUNCTION.format("None"),
)


@pytest.mark.parametrize(("source", "score"), ABOVE_THE_LIMIT)
def test_a_function_above_the_cognitive_limit_is_reported(
    source: str,
    score: int,
) -> None:
    assert findings(FrozenOrderedDict.of({"m.py": source})) == (
        f"m.py:1:1: {complex_function(score)}",
    )


@pytest.mark.parametrize("source", AT_THE_LIMIT)
def test_a_function_at_the_cognitive_limit_is_not_reported(source: str) -> None:
    assert findings(FrozenOrderedDict.of({"m.py": source})) == ()


def test_an_exception_drops_the_cognitive_findings_in_its_paths() -> None:
    source, score = next(iter(ABOVE_THE_LIMIT))
    sources = FrozenOrderedDict.of({"a.py": source, "b.py": source})
    assert findings(sources, entry("a.py", rule="STR002")) == (
        f"b.py:1:1: {complex_function(score)}",
    )


def test_a_function_exception_drops_that_function_alone() -> None:
    source, score = next(iter(ABOVE_THE_LIMIT))
    sources = FrozenOrderedDict.of({
        "a.py": f"{source}\n\n{source.replace('def f', 'def g')}",
    })
    assert findings(sources, entry("a.py", rule="STR002:f")) == (
        f"a.py:13:1: {complex_function(score).replace('`f`', '`g`')}",
    )


def test_a_method_exception_names_the_method_by_its_class() -> None:
    source, score = next(iter(ABOVE_THE_LIMIT))
    body = "".join(f"    {line}\n" for line in source.splitlines())
    method = f"class C:\n{body}"
    sources = FrozenOrderedDict.of({"a.py": method, "b.py": method})
    assert findings(sources, entry("a.py", rule="STR002:C.f")) == (
        f"b.py:2:5: {complex_function(score)}",
    )


def test_a_wrapper_exception_only_covers_its_named_function() -> None:
    source = f"{WRAPPER}\n{WRAPPER.replace('def f', 'def sibling')}"
    assert findings(
        FrozenOrderedDict.of({"a.py": source}),
        entry("a.py", rule="STR001:f"),
    ) == ("a.py:4:1: STR001 `sibling` adds no behaviour; inline it",)


def test_completed_structure_reports_stale_exceptions() -> None:
    entries = entry("*.py", rule="STR001") + entry("a.py", rule="STR001:f")
    assert (
        findings(
            FrozenOrderedDict.of({"a.py": WRAPPER, "b.py": TARGET}), entries
        )
        == ()
    )
    found = findings(
        FrozenOrderedDict.of({"a.py": TARGET, "b.py": TARGET}),
        entries,
    )
    assert len(found) == 2
    assert any("exceptions.toml (*.py, STR001)" in line for line in found)
    assert any("exceptions.toml (a.py, STR001:f)" in line for line in found)
    assert (
        findings(FrozenOrderedDict.of({"a.py": TARGET, "b.py": TARGET})) == ()
    )


def test_a_completed_stale_exception_is_reported_under_structure() -> None:
    outcome = checked(
        (PurePosixPath("a.py"),),
        FrozenOrderedDict.of({
            "a.py": TARGET,
            "exceptions.toml": entry("a.py", rule="STR001"),
        }),
    )
    assert FrozenList.of(found.rule for found in outcome.findings) == (
        "structure",
    )


ALIASED: Final = "import a.b.c as alias\n\ndef f(x):\n    return alias.g(x)\n"
DOTTED: Final = "import a.b.c\n\ndef f(x):\n    return a.b.c.g(x)\n"
RESOLVED_CALLS: Final = (
    (
        FrozenOrderedDict.of({"src/a/b/c.py": TARGET, "src/m.py": ALIASED}),
        ("src/m.py:3:1",),
    ),
    (
        FrozenOrderedDict.of({"src/a/b/c.py": TARGET, "src/m.py": DOTTED}),
        ("src/m.py:3:1",),
    ),
    (
        FrozenOrderedDict.of({
            "g.py": "def h(x):\n    return x + 1\n",
            "m.py": "from . import g\n\ndef f(x):\n    return g.h(x)\n",
        }),
        ("m.py:3:1",),
    ),
    (
        FrozenOrderedDict.of({
            "m.py": f"{TARGET}def f(x):\n    return g()(x)\n"
        }),
        (),
    ),
    (
        FrozenOrderedDict.of({
            "m.py": f"{TARGET}def __f(x):\n    return g(x)\n"
        }),
        ("m.py:4:1",),
    ),
    (
        FrozenOrderedDict.of({
            "m.py": f"{TARGET}def f__(x):\n    return g(x)\n"
        }),
        ("m.py:4:1",),
    ),
    (
        FrozenOrderedDict.of({
            "m.py": f"{TARGET}def f(self):\n    return g(self)\n",
        }),
        ("m.py:4:1",),
    ),
)


@pytest.mark.parametrize(("sources", "expected"), RESOLVED_CALLS)
def test_a_wrapper_resolves_what_it_calls(
    sources: OrderedMapping[str, str],
    expected: OrderedSequence[str],
) -> None:
    located = FrozenList.of(
        location
        for location, _, _ in (
            line.partition(": ") for line in findings(sources)
        )
    )
    assert located == expected


SHADOWED: Final = "import g.h\n\ndef f(x):\n    return g(x)\n"
REDEFINED: Final = (
    "import g.h\n\ndef g(x):\n    return x + 1\n\ndef f(x):\n    return g(x)\n"
)
LAST_BINDING: Final = (
    (FrozenOrderedDict.of({"m.py": f"{TARGET}{SHADOWED}"}), ()),
    (
        FrozenOrderedDict.of({
            "m.py": f"{TARGET}from ext import g\n\ndef f(x):\n    return g(x)\n",
        }),
        (),
    ),
    (FrozenOrderedDict.of({"m.py": REDEFINED}), ("m.py:6:1",)),
    (FrozenOrderedDict.of({"m.py": SHADOWED}), ()),
)


@pytest.mark.parametrize(("sources", "expected"), LAST_BINDING)
def test_a_name_resolves_to_its_last_module_level_binding(
    sources: OrderedMapping[str, str],
    expected: OrderedSequence[str],
) -> None:
    located = FrozenList.of(
        location
        for location, _, _ in (
            line.partition(": ") for line in findings(sources)
        )
    )
    assert located == expected


def test_a_nested_wrapper_exception_names_its_enclosing_function() -> None:
    source = f"{TARGET}def h():\n    def f(x):\n        return g(x)\n"
    assert (
        findings(
            FrozenOrderedDict.of({"a.py": source}),
            entry("a.py", rule="STR001:h.f"),
        )
        == ()
    )


def test_an_unparsable_source_names_its_file() -> None:
    with pytest.raises(SyntaxError) as raised:
        _ = checked(
            (PurePosixPath("m.py"),),
            FrozenOrderedDict.of({"m.py": "def f(:\n"}),
        )
    assert raised.value.filename == "m.py"


ELIF_BODY: Final = """\
def f(x):
    if a:  # 1
        pass
    elif b:  # 1 + 1
        if c:  # 1 + 2
            if d:  # 1 + 3
                if e:  # 1 + 4
                    pass
"""
FOR_ELSE_BODY: Final = """\
def f(x):
    for i in x:  # 1
        pass
    else:  # 1 + 1
        if a:  # 1 + 2
            if b:  # 1 + 3
                if c:  # 1 + 4
                    pass
"""
NESTED_CLAUSES: Final = (
    ELIF_BODY,
    FOR_ELSE_BODY,
    FOR_ELSE_BODY.replace("for i in x:", "while x:"),
)


@pytest.mark.parametrize("source", NESTED_CLAUSES)
def test_a_clause_body_nests_below_its_clause(source: str) -> None:
    assert findings(FrozenOrderedDict.of({"m.py": source})) == (
        f"m.py:1:1: {complex_function(15)}",
    )


def test_a_boolean_operand_keeps_its_nesting() -> None:
    source = """\
def f(x):
    if a:  # 1
        if b:  # 1 + 1
            if h:  # 1 + 2
                return c and (d if e else g)  # 1, and 1 + 3
"""
    assert findings(FrozenOrderedDict.of({"m.py": source})) == (
        f"m.py:1:1: {complex_function(11)}",
    )
