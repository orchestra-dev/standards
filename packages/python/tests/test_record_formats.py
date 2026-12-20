import pytest
from checks.rules.repository.policy import Policy
from standards_testkit.helpers import entry, posix_paths
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_python.rules.drift import PYTHON
from standards_python.rules.policy import parse, record_lines
from tests.policies import policy_run


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    FrozenList((
        (
            "data.py",
            """
path.write_text('|'.join(fields))
path.read_text().strip().split(sep='|')
print('|'.join(fields))
result.stdout.split('|')
""",
            FrozenList((2, 3)),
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
    ("file", "text", "lines"),
    FrozenList((
        ("a.py", "path.write_text(data='|'.join(fields))\n", (1,)),
        ("a.py", "path.write_text(data=text)\n", ()),
        ("a.py", "path.write_text(sep.join(fields))\n", ()),
        ("a.py", "path.write_text('|'.upper())\n", ()),
        ("a.py", "path.write_text(text, '|'.join(fields))\n", ()),
        ("a.py", "path.read_text().split('|')\n", (1,)),
        ("a.py", "path.read_text().split(sep, '|')\n", ()),
        ("a.py", "path.read_text().split(sep=other)\n", ()),
    )),
)
def test_only_a_delimiter_in_the_data_or_separator_argument_is_flagged(
    file: str,
    text: str,
    *,
    lines: OrderedSequence[int],
) -> None:
    source = parse(file, text=text)
    found = FrozenList(record_lines(source))
    assert found == lines


def test_policy_honors_path_scoped_format_exception() -> None:
    source = "path.write_text(','.join(columns))\n"
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards="/standards",
            files=posix_paths(("external.py", "internal.py")),
        ),
        FrozenOrderedDict.of({
            "exceptions.toml": entry(
                "external.py",
                rule="record-format",
                reason="vendor requires delimited input",
            ),
            "external.py": source,
            "internal.py": source,
        }),
    )
    assert outcome.status == 1
    assert outcome.lines == (
        (
            "internal.py:1: [record-format] handwritten delimited file record;"
            " fix: use a codec with a declared record type"
        ),
        "Found 1 issues",
    )
