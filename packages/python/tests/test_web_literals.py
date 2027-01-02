from ast import parse
from pathlib import Path
from string import Template
from typing import Final

import pytest
from std.collections import FrozenList

from standards_python.rules.web_literals import findings

FIXTURES: Final = Path(__file__).with_name("fixtures") / "web_literals"
SCRIPTS: Final = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "packages/typescript/src/standards_typescript/config/fixtures/web-literals/python"
)


def fixture(name: str) -> str:
    folder = SCRIPTS if name.endswith((".ts", ".tsx")) else FIXTURES
    return (folder / name).read_text(encoding="utf-8")


def assembled_examples() -> str:
    opening = fixture("opening-tag.html").strip()
    selector, body = fixture("stylesheet.css").split("{", 1)
    keyword, module = fixture("side-effect-import.ts").strip().split(" ", 1)
    template = Template(fixture("assembly.py.txt"))
    raw = (FIXTURES / "byte-markup.html").read_bytes()
    page = fixture("formatted-page.html").strip()
    component = fixture("component-template.tsx").strip()
    closing = fixture("closing-tag.html").strip()
    return template.substitute(
        angle=repr(opening[:1]),
        opening=repr(opening[1:]),
        selector=repr(f"{selector}{{"),
        declarations=repr(body),
        import_prefix=repr(keyword[:2]),
        import_rest=repr(f"{keyword[2:]} "),
        module=repr(module),
        raw=repr(raw),
        html=repr(page),
        jsx=repr(component),
        section_start=repr(opening),
        section_end=repr(closing),
    )


def test_assembled_literals_report_once_at_the_expression() -> None:
    text = assembled_examples()
    assert FrozenList.of(
        (finding.line, finding.column, finding.message)
        for finding in findings(parse(text))
    ) == FrozenList(
        (1, 11, "Move this HTML source into an .html file"),
        (2, 8, "Move this CSS source into a .css file"),
        (3, 9, "Move this JavaScript or TypeScript source into a .ts file"),
        (4, 8, "Move this HTML source into an .html file"),
        (5, 12, "Move this HTML source into an .html file"),
        (6, 11, "Move this JSX source into a .tsx file"),
        (7, 8, "Move this HTML source into an .html file"),
    )


@pytest.mark.parametrize(
    ("asset", "target"),
    FrozenList(
        ("opening-tag.html", ".html"),
        ("closing-tag.html", ".html"),
        ("text-and-markup.html", ".html"),
        ("hostile-image.html", ".html"),
        ("hostile-script.html", ".html"),
        ("event-handler.html", ".html"),
        ("inline-unquoted-handler.html", ".html"),
        ("inline-style.html", ".html"),
        ("stylesheet.css", ".css"),
        ("declaration.css", ".css"),
        ("empty-selector.css", ".css"),
        ("inline-declarations.css", ".css"),
        ("dom-operation.ts", ".ts"),
        ("history-back.ts", ".ts"),
        ("script-fragment.ts", ".ts"),
        ("dom-assignment.ts", ".ts"),
        ("typed-constant.ts", ".ts"),
        ("side-effect-import.ts", ".ts"),
        ("named-import.ts", ".ts"),
        ("viewer.tsx", ".tsx"),
    ),
)
def test_web_source_is_reported(asset: str, *, target: str) -> None:
    source = fixture(asset)
    [finding] = findings(parse(f"content = {source!r}"))
    assert (finding.line, finding.column) == (1, 10)
    assert target in finding.message


def test_ordinary_data_is_valid() -> None:
    text = fixture("data.py.txt")
    tree = parse(text)
    assert not FrozenList.of(findings(tree))
