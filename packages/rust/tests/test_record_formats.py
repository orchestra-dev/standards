import pytest
from std.collections import FrozenList, FrozenOrderedDict
from tree_sitter import Node
lazy from checks.base.collections import ReadableSequence

from standards_rust.rules.policy import bound_path, record_lines
from standards_rust.rules.sources import named_children, parse


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    FrozenList((
        (
            "data.rs",
            """
use std::fs::{read_to_string as read, write, self as disk};

fn data() {
    std::fs::write(path, fields.join("|"))?;
    read(path)?.trim().split_once('|');
    write(path, fields.join("|"))?;
    disk::write(path, fields.join("|"))?;
    fs::read_to_string(path)?.trim().split_once('|');
    println!("{}", fields.join("|"));
    stdout.split('|');
}
""",
            FrozenList((5, 6, 7, 8)),
        ),
    )),
)
def test_only_flags_delimiters_at_file_io(
    file: str,
    text: str,
    expected: ReadableSequence[int],
) -> None:
    assert FrozenList(record_lines(parse(file, text=text))) == expected


@pytest.mark.parametrize(
    ("file", "text", "flagged"),
    FrozenList((
        (
            "a.rs",
            (
                "use std::fs::read_to_string as read;\n"
                "fn f() { read(path)?.splitn(2, '|'); }\n"
            ),
            True,
        ),
        (
            "a.rs",
            (
                "use std::fs::read_to_string as read;\n"
                "fn f() { read(path)?.to_lowercase().split_once('|'); }\n"
            ),
            False,
        ),
        (
            "a.rs",
            (
                'use std::fs::write;\nfn f() { write(path, &fields.join("|")); }\n'
            ),
            True,
        ),
        (
            "a.rs",
            (
                'use std::fs::write;\nfn f() { write(path, &mut (fields.join("|"))); }\n'
            ),
            True,
        ),
        (
            "a.rs",
            'fn f() { std::fs::write::<_, _>(path, fields.join("|")); }\n',
            True,
        ),
        (
            "a.rs",
            (
                "use std::fs::write;\n"
                'fn f() { write::<_, _>(path, fields.join("|")); }\n'
            ),
            True,
        ),
        (
            "a.rs",
            "fn f() { std::fs::read_to_string::<_>(path)?.split('|'); }\n",
            True,
        ),
        ("a.rs", "fn f() { std::fs::write::<_, _>(path, text); }\n", False),
        (
            "a.rs",
            (
                "use std::fs::read_to_string as read;\n"
                "fn f() { read(path)?.split(a|b); }\n"
            ),
            False,
        ),
        (
            "a.rs",
            (
                "use std::fs::read_to_string as read;\n"
                "fn f() { read(path)?.find('|'); }\n"
            ),
            False,
        ),
        (
            "a.rs",
            (
                "use std::fs::read_to_string as read;\n"
                "fn f() { read(path)?.split(other, '|'); }\n"
            ),
            False,
        ),
        (
            "a.rs",
            (
                'use std::fs::write;\nfn f() { write(path, text, &fields.join("|")); }\n'
            ),
            False,
        ),
    )),
)
def test_only_a_delimiter_in_the_data_or_separator_argument_is_flagged(
    file: str,
    text: str,
    *,
    flagged: bool,
) -> None:
    found = FrozenList(record_lines(parse(file, text=text)))
    assert found == (FrozenList((text.count("\n"),)) if flagged else ())


def test_a_field_callee_binds_its_base_before_the_dot() -> None:
    syntax = parse("a.rs", text="fn f() { disk.write(path); }\n").syntax
    assert isinstance(syntax, Node)
    (call,) = (
        node
        for node in named_children(syntax)
        if node.type == "call_expression"
    )
    callee = call.child_by_field_name("function")
    assert callee is not None
    assert (
        bound_path(callee, bindings=FrozenOrderedDict.of({"disk": "std::fs"}))
        == "std::fs.write"
    )
