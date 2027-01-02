from typing import Final

from checks.base.comments import Attribute
from checks.base.exceptions import ExceptedSources, Exceptions, Issue
from checks.languages.policies import sources_of
from checks.rules.repository.suppressions import used_attributes
from standards_testkit.fixes import assert_each_names_the_fix
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from standards_rust.languages.rust import STANDARD_POLICY
from standards_rust.rules.policy import suppressions
from standards_rust.rules.sources import parse

ALLOW: Final = (
    " silences a lint; fix: change the code so the lint passes, or, if it"
    " can't apply, `#[expect]` it with an exception for the lint and its"
    " reason"
)


def found(
    texts: OrderedMapping[str, str],
    exceptions: Exceptions,
) -> FrozenList[Issue]:
    sources = sources_of(STANDARD_POLICY, texts=texts)
    issues = FrozenList.of(
        suppressions(
            ExceptedSources(
                parsed=sources,
                exceptions=exceptions,
            ),
        ),
    )
    assert_each_names_the_fix(issues)
    return issues


def test_rust_attributes() -> None:
    text = (
        "#![no_std]\n"
        "#[derive(Clone)]\n"
        "struct A;\n"
        '#[ expect ( clippy::x, reason = "a (b)" ) ]\n'
        "#[mutants::skip]\n"
    )
    assert parse("a.rs", text=text).attributes == (
        Attribute(line=1, name="no_std", arguments=""),
        Attribute(line=2, name="derive", arguments="(Clone)"),
        Attribute(
            line=4,
            name="expect",
            arguments='( clippy::x, reason = "a (b)" )',
        ),
        Attribute(line=5, name="mutants::skip", arguments=""),
    )


RUST: Final = """#[expect(clippy::a, clippy::b, reason = "x")]
fn f() {}
#[allow(dead_code)]
#[mutants::skip]
#[rustfmt::skip]
#[cfg_attr(test, allow(unused))]
#[cfg_attr(test, derive(Debug))]
#[cfg_attr(feature = "skipping", inline)]
#[derive(Clone)]
"""


def test_rust_suppressions() -> None:
    texts = FrozenOrderedDict.of({"src/lib.rs": RUST, "Cargo.toml": "[x]"})
    exceptions = load(
        '[[exception]]\npath = "src/*.rs"\nrule = "clippy::a"\nreason = "r"\n',
    )
    assert found(texts, exceptions) == (
        Issue(
            location="src/lib.rs:1",
            message=(
                "`#[expect(clippy::b)]` silences `clippy::b`; fix: change the code"
                " so `clippy::b` passes and drop it, or, if the lint can't apply,"
                " a `clippy::b` exception with its reason"
            ),
        ),
        Issue(location="src/lib.rs:3", message=f"`#[allow(dead_code)]`{ALLOW}"),
        Issue(
            location="src/lib.rs:4",
            message=(
                "`#[mutants::skip]` hides code from cargo-mutants; fix: drop it"
                " so cargo-mutants counts the code's mutants"
            ),
        ),
        Issue(
            location="src/lib.rs:5",
            message=(
                "`#[rustfmt::skip]` hides code from rustfmt; fix: drop it and let"
                " rustfmt format the code"
            ),
        ),
        Issue(
            location="src/lib.rs:6",
            message=f"`#[cfg_attr(test, allow(unused))]`{ALLOW}",
        ),
    )


def test_used_attributes() -> None:
    texts = FrozenOrderedDict.of({
        "a.rs": RUST,
        "b.py": '#[expect(clippy::c, reason = "x")]',
    })
    sources = sources_of(STANDARD_POLICY, texts=texts)
    assert FrozenList.of(
        used_attributes(sources),
    ) == (("a.rs", "clippy::a"), ("a.rs", "clippy::b"))


def test_scanning_continues_past_other_files() -> None:
    texts = FrozenOrderedDict.of({
        "notes.txt": "# noqa\n",
        "a.py": "x = 1  # noqa\n",
        "b.rs": "#[allow(x)]\n",
        "c.rs": "\n#[allow(y)]\n",
    })
    assert found(texts, load(None)) == (
        Issue(location="b.rs:1", message=f"`#[allow(x)]`{ALLOW}"),
        Issue(location="c.rs:2", message=f"`#[allow(y)]`{ALLOW}"),
    )


def test_rust_attribute_lines_count_from_the_start() -> None:
    assert parse("a.rs", text="\n\n#[allow(x)]\n").attributes == (
        Attribute(line=3, name="allow", arguments="(x)"),
    )
