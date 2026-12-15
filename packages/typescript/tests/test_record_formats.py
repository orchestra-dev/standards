import pytest
from standards_typescript.rules.policy import (
    TYPESCRIPT,
    node_text,
    parse,
    record_lines,
)
from std.collections import FrozenList
from tree_sitter import Parser
lazy from checks.base.collections import ReadableSequence


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    FrozenList((
        (
            "data.ts",
            """
import * as disk from "node:fs";
import {readFile as read, writeFile, type readFileSync} from "node:fs/promises";
const fs = fake;
await disk.promises.writeFile(path, fields.join("|"));
(await read(path, "utf8")).trim().split("|");
await writeFile(path, fields.join("|"));
fs.writeFile(path, fields.join("|"));
readFileSync(path).split("|");
console.log(fields.join("|"));
result.stdout.split("|");
""",
            FrozenList((5, 6, 7)),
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
            "a.ts",
            (
                'import {readFileSync as read} from "fs";\n'
                'read(path, "utf8")!.split("|");\n'
            ),
            True,
        ),
        (
            "a.ts",
            (
                'import disk from "node:fs";\n'
                'disk.writeFileSync(path, fields.join("|"));\n'
            ),
            True,
        ),
        (
            "a.ts",
            (
                'import type disk from "node:fs";\n'
                'disk.writeFileSync(path, fields.join("|"));\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import {type readFile as read} from "node:fs/promises";\n'
                'read(path).split("|");\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import disk from "other";\n'
                'disk.writeFileSync(path, fields.join("|"));\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import {readFileSync as read} from "fs";\n'
                'read(path).split(other, "|");\n'
                "read(path).split(a|b);\n"
                'read(path).indexOf("|");\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import {writeFileSync as write} from "fs";\n'
                'write(path, text, fields.join("|"));\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import {readFileSync as read} from "fs";\nread(path).splitn(2, "|");\n'
            ),
            True,
        ),
        (
            "a.ts",
            (
                'import {readFileSync as read} from "fs";\n'
                'read(path).toLowerCase().split("|");\n'
            ),
            False,
        ),
        (
            "a.ts",
            (
                'import disk = require("fs");\n'
                'disk.writeFileSync(path, fields.join("|"));\n'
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


def test_a_node_of_an_edited_tree_reads_as_empty_text() -> None:
    tree = Parser(TYPESCRIPT).parse(b"x;")
    tree.edit(0, 0, 1, (0, 0), (0, 0), (0, 1))
    assert not node_text(tree.root_node)
