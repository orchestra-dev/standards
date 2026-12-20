import pytest
from std.collections import FrozenList, OrderedSequence
from tree_sitter import Parser

from standards_typescript.rules.policy import (
    TYPESCRIPT,
    node_text,
    parse,
    record_lines,
)
from tests.web_fixtures import web_fixture


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    FrozenList((
        (
            "data.ts",
            web_fixture(
                "test_record_formats/only-flags-delimiters-at-file-io.ts"
            ),
            FrozenList((5, 6, 7)),
        ),
    )),
)
def test_only_flags_delimiters_at_file_io(
    file: str,
    text: str,
    expected: OrderedSequence[int],
) -> None:
    source = parse(file, text=text)
    assert FrozenList(record_lines(source)) == expected


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    FrozenList((
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged.ts"
                )
            ),
            (2,),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-2.ts"
                )
            ),
            (2,),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-3.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-4.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-5.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-6.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-7.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-8.ts"
                )
            ),
            (2,),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-9.ts"
                )
            ),
            (),
        ),
        (
            "a.ts",
            (
                web_fixture(
                    "test_record_formats/only-a-delimiter-in-the-data-or-separator-argument-is-flagged-10.ts"
                )
            ),
            (),
        ),
    )),
)
def test_only_a_delimiter_in_the_data_or_separator_argument_is_flagged(
    file: str,
    text: str,
    *,
    expected: OrderedSequence[int],
) -> None:
    source = parse(file, text=text)
    found = FrozenList(record_lines(source))
    assert found == expected


def test_a_node_of_an_edited_tree_reads_as_empty_text() -> None:
    tree = Parser(TYPESCRIPT).parse(b"x;")
    tree.edit(0, 0, 1, (0, 0), (0, 0), (0, 1))
    assert not node_text(tree.root_node)
