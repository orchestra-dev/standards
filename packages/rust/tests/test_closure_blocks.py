import pytest
from std.collections import FrozenList

from standards_rust.rules.closure_blocks import Candidate, candidates


def test_candidates_locate_each_closure_and_elide_only_its_block() -> None:
    source = (
        "fn f() {\n"
        '    let label = "é💚"; x.map::<u8>(|v| { v + 1 }, |v| {\n'
        "        v - 1\n"
        "    });\n"
        "}\n"
    )
    data = source.encode()
    assert candidates(data) == FrozenList((
        Candidate(
            line=2,
            column=34,
            bare=source.replace("{ v + 1 }", " v + 1").encode(),
        ),
        Candidate(
            line=2,
            column=49,
            bare=source.replace("{\n        v - 1\n    }", " v - 1").encode(),
        ),
    ))


def test_candidates_reject_an_elision_that_reassociates_arguments() -> None:
    source = b"fn f() { x.map(|v| { ..=v }, |q| { q }); }"
    assert candidates(source) == FrozenList((
        Candidate(
            line=1,
            column=29,
            bare=b"fn f() { x.map(|v| { ..=v }, |q|  q); }",
        ),
    ))


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "apply(|v| { v })",
        "x.map((|v| { v }))",
        "x.map(|v| v)",
        "x.map(|v| {})",
        "x.map(|v| { v; })",
        "x.map(|v| { let w = v; w })",
        "x.map(|v| { { v } })",
        "x.map(|v: u8| { v })",
        "x.map(|v| -> u8 { v })",
        "x.map(|v| { /* keep */ v })",
        "x.map(#[cfg(flag)] |v| { v })",
        "x.map(/* keep */ |v| { v })",
        "x.map(|v| { v } /* keep */)",
        "x.map(|v| { v // keep\n })",
        "x.map(|v| { (#[cfg(flag)] v, v) })",
        "x.map(|v| { (return v) })",
        "x.map(|v| { (if v { 1 } else { 2 }) })",
        "x.map(|v| { (match v { _ => 1 }) })",
        "x.map(|v| { (loop { break v }) })",
        "x.map(|v| { v? })",
        "x.map(|v| { v.await })",
        "x.map(|v| { nested!(v) + 1 })",
        "x.map(|v| { (unsafe { read(v) }) })",
    )),
)
def test_candidates_keep_other_closure_bodies(expression: str) -> None:
    assert not candidates(f"fn f() {{ {expression}; }}".encode())


@pytest.mark.parametrize(
    "attribute",
    FrozenList((
        "#[rustfmt :: skip]",
        "#[cfg_attr(flag, rustfmt::skip)]",
        "#[rustfmt_skip]",
    )),
)
def test_candidates_keep_files_with_formatter_skips(attribute: str) -> None:
    assert not candidates(
        (
            "fn first() { x.map(|v| { v }); }\n"
            f"{attribute}\n"
            "fn second() { x.map(|v| { v }); }\n"
        ).encode()
    )


@pytest.mark.parametrize(
    "suffix",
    FrozenList((b"fn broken( {", b"// \xff")),
)
def test_candidates_keep_unreadable_files(suffix: bytes) -> None:
    assert not candidates(b"fn f() { x.map(|v| { v }); }\n" + suffix)
