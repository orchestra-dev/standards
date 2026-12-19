from ast import parse
from pathlib import Path
from typing import Final

import pytest
from standards_python.rules.web_literals import findings
from std.collections import FrozenList

FIXTURES: Final = Path(__file__).with_name("fixtures") / "web_literals"


def test_assembled_literals_report_once_at_the_expression() -> None:
    text = (FIXTURES / "assembly.py.txt").read_text(encoding="utf-8")
    assert FrozenList(
        (finding.line, finding.column, finding.message)
        for finding in findings(parse(text))
    ) == FrozenList((
        (1, 11, "Move this HTML source into an .html file"),
        (2, 8, "Move this CSS source into a .css file"),
        (3, 9, "Move this JavaScript or TypeScript source into a .ts file"),
        (4, 8, "Move this HTML source into an .html file"),
        (5, 12, "Move this HTML source into an .html file"),
        (6, 11, "Move this JSX source into a .tsx file"),
        (7, 8, "Move this HTML source into an .html file"),
    ))


@pytest.mark.parametrize(
    ("asset", "target"),
    FrozenList((
        ("opening-tag.html", ".html"),
        ("closing-tag.html", ".html"),
        ("hostile-image.html", ".html"),
        ("hostile-script.html", ".html"),
        ("event-handler.html", ".html"),
        ("inline-unquoted-handler.html", ".html"),
        ("inline-style.html", ".html"),
        ("stylesheet.css", ".css"),
        ("declaration.css", ".css"),
        ("inline-declarations.css", ".css"),
        ("dom-operation.ts", ".ts"),
        ("script-fragment.ts", ".ts"),
        ("dom-assignment.ts", ".ts"),
        ("typed-constant.ts", ".ts"),
        ("side-effect-import.ts", ".ts"),
        ("named-import.ts", ".ts"),
        ("viewer.tsx", ".tsx"),
    )),
)
def test_web_source_is_reported(asset: str, *, target: str) -> None:
    source = (FIXTURES / asset).read_text(encoding="utf-8")
    (finding,) = findings(parse(f"content = {source!r}"))
    assert (finding.line, finding.column) == (1, 10)
    assert target in finding.message


def test_ordinary_data_is_valid() -> None:
    text = (FIXTURES / "data.py.txt").read_text(encoding="utf-8")
    assert not FrozenList(findings(parse(text)))
