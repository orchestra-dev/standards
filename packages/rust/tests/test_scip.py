from pathlib import PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList
from std.result import Err, Ok
from std.schema import Malformed

from standards_rust.rules.scip import (
    Descriptor,
    Document,
    Implementation,
    Occurrence,
    base,
    index,
    symbol,
)
from tests.scip_index import document, number, occurrence, sized, tagged


def documents(data: bytes) -> FrozenList[Document]:
    found = index(data)
    assert isinstance(found, Ok)
    return found.value


def test_index_reads_each_document_and_its_occurrences() -> None:
    first_document = document(
        PurePosixPath("a/src/lib.rs"), occurrence(3, 7, "s", 1)
    )
    second_document = document(
        PurePosixPath("b/src/lib.rs"), occurrence(30, 2, "t", 2)
    )
    data = (
        sized(1, b"metadata")
        + sized(2, first_document)
        + sized(
            2,
            second_document,
        )
    )
    assert documents(data) == (
        Document(
            path=PurePosixPath("a/src/lib.rs"),
            occurrences=FrozenList((
                Occurrence(line=3, column=7, symbol="s", roles=1),
            )),
        ),
        Document(
            path=PurePosixPath("b/src/lib.rs"),
            occurrences=FrozenList((
                Occurrence(line=30, column=2, symbol="t", roles=2),
            )),
        ),
    )
    first, second = (found.occurrences for found in documents(data))
    assert [(found.defines, found.imports) for found in (*first, *second)] == [
        (True, False),
        (False, True),
    ]


FIXED: Final = tagged(9, 1) + b"\xff" * 8 + tagged(9, 5) + b"\xff" * 4


UNPACKED: Final = document(
    PurePosixPath("x.rs"),
    number(1, 500) + number(1, 9) + sized(2, b"s") + FIXED,
)


@pytest.mark.parametrize(
    ("data", "expected"),
    FrozenList((
        (
            sized(
                2,
                UNPACKED,
            )
            + FIXED,
            Document(
                path=PurePosixPath("x.rs"),
                occurrences=FrozenList((
                    Occurrence(line=500, column=9, symbol="s", roles=0),
                )),
            ),
        ),
        (
            sized(1, b"metadata") + sized(2, sized(2, b"")),
            Document(
                path=PurePosixPath(),
                occurrences=FrozenList((
                    Occurrence(line=0, column=0, symbol="", roles=0),
                )),
            ),
        ),
    )),
)
def test_index_reads_unpacked_ranges_skips_fixed_fields_and_fills_gaps(
    data: bytes,
    expected: Document,
) -> None:
    assert documents(data) == (expected,)


@pytest.mark.parametrize(
    ("data", "problem"),
    FrozenList((
        (b"\x80", "ends inside a varint"),
        (sized(2, b"abc")[:-1], "ends inside a field"),
        (tagged(2, 3), "has an unknown wire type 3"),
    )),
)
def test_index_refuses_a_malformed_file(data: bytes, problem: str) -> None:
    assert index(data) == Err(Malformed(message=f"the SCIP index {problem}"))


def test_symbol_reads_the_package_and_descriptors() -> None:
    found = symbol("rust-analyzer cargo types 0.1.0 lib/`a b`/XmlNode#get().")
    assert found is not None
    assert (found.package, found.name, found.owner) == (
        "types",
        "get",
        "XmlNode",
    )
    assert found.path == (
        Descriptor(name="lib", suffix="/"),
        Descriptor(name="a b", suffix="/"),
        Descriptor(name="XmlNode", suffix="#"),
        Descriptor(name="get", suffix="()"),
    )
    assert found.implementation is None


@pytest.mark.parametrize(
    ("text", "name", "implementation"),
    FrozenList((
        (
            "lib/impl#[XmlNode][Speak]speak().",
            "speak",
            Implementation(target="XmlNode", trait="Speak"),
        ),
        ("lib/impl#[G1]get(+1).", "get", Implementation(target="G1", trait="")),
        (
            "lib/impl#[`Bounded<u8, MIN, MAX>`]get().",
            "get",
            Implementation(target="Bounded<u8, MIN, MAX>", trait=""),
        ),
        (
            "lib/ops/impl#[u8][`Add<Self>`]add().",
            "add",
            Implementation(target="u8", trait="Add<Self>"),
        ),
        ("lib/impl#", "impl", Implementation(target="", trait="")),
    )),
)
def test_symbol_reads_an_implementation(
    text: str,
    name: str,
    implementation: Implementation,
) -> None:
    found = symbol(f"rust-analyzer cargo a 0.1.0 {text}")
    assert found is not None
    assert (found.name, found.implementation) == (name, implementation)


@pytest.mark.parametrize(
    "text",
    FrozenList(("local 4", "rust-analyzer cargo a")),
)
def test_symbol_skips_local_and_short_symbols(text: str) -> None:
    assert symbol(text) is None


def test_symbol_reads_variants_macros_and_top_level_names() -> None:
    variant = symbol("rust-analyzer cargo a 0.1.0 lib/Mode#On#")
    macro = symbol("rust-analyzer cargo a 0.1.0 lib/getter!")
    root = symbol("rust-analyzer cargo a 0.1.0 lib/")
    assert variant is not None
    assert macro is not None
    assert root is not None
    assert (variant.name, variant.owner) == ("On", "Mode")
    assert (macro.name, macro.last.suffix) == ("getter", "!")
    assert (root.name, root.owner) == ("lib", "")


@pytest.mark.parametrize(
    ("name", "expected"),
    FrozenList((
        ("crate::Bounded<u8>", "Bounded"),
        ("Speak", "Speak"),
        ("", ""),
    )),
)
def test_base_drops_the_path_and_arguments(name: str, expected: str) -> None:
    assert base(name) == expected
