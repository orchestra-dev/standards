from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from markdown_it import MarkdownIt
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

from checks.rules.docs.doc_links import scope_of
from checks.rules.docs.glossary import documents, markdown_parts, run
from tests.web_fixtures import web_fixture
lazy from checks.base.values import Outcome

GLOSSARY: Final = (
    "# Terms\n\n"
    "## Core\n\n"
    "The part that makes decisions.\n"
    "_Avoid_: factory, decision maker\n\n"
    "**Shell**:\n"
    "The part that applies decisions.\n"
    "_Avoid_: adapter, which names an unrelated concept\n\n"
    "**Factory reset**:\n"
    "Restores the defaults.\n"
)
ROOT: Final = PurePosixPath()
FILES: Final = (
    PurePosixPath("GLOSSARY.md"),
    PurePosixPath("docs/guide.md"),
    PurePosixPath("docs/figure.svg"),
    PurePosixPath("other/README.md"),
    PurePosixPath("other/GLOSSARY.md"),
)
COMMAND: Final = PurePosixPath("docs")


def keyed(
    texts: OrderedMapping[str, str],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict(
        (PurePosixPath(path), text) for path, text in texts.items()
    )


def checked(
    prefix: PurePosixPath,
    texts: OrderedMapping[str, str],
    *,
    files: Iterable[PurePosixPath] = FILES,
) -> Outcome:
    return run(scope_of(files, prefix=prefix), texts=keyed(texts))


DEFAULT_SVG: Final = web_fixture("test_glossary/inputs.html")


def inputs(
    markdown: str = "",
    svg: str = DEFAULT_SVG,
) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of({
        "GLOSSARY.md": GLOSSARY,
        "docs/guide.md": markdown,
        "docs/figure.svg": svg,
        "other/README.md": "The factory.",
    })


def test_project_glossary_and_scoped_docs_are_inputs() -> None:
    assert not documents(scope_of((), prefix=COMMAND))
    assert FrozenList(map(str, documents(scope_of(FILES, prefix=COMMAND)))) == (
        "GLOSSARY.md",
        "docs/guide.md",
        "docs/figure.svg",
    )


def test_visible_markdown_reports_file_line_and_preferred_term() -> None:
    markdown = (
        "# The FACTORY\n\n"
        "The docs call it a\n"
        "[decision **maker**](factory.md).\n\n"
        "An **adapter** runs it.\n"
    )
    outcome = checked(COMMAND, inputs(markdown))
    assert outcome.status == 1
    assert outcome.lines == (
        'guide.md:1: "FACTORY"; fix: use "Core"',
        'guide.md:4: "decision maker"; fix: use "Core"',
        'guide.md:6: "adapter"; fix: use "Shell"',
        "Found 3 issues",
    )


def test_corrected_docs_and_glossary_declarations_pass() -> None:
    markdown = (
        "# The core\n\n"
        "The core is neither a factoryship nor factories.\n"
        "Use a factory reset, which names an unrelated concept.\n"
        "[The code](factory.md) uses `factory`.\n\n"
        "```md\n"
        "# Factory\n"
        "```\n"
    )
    assert checked(ROOT, inputs(markdown)).status == 0
    assert checked(COMMAND, inputs(markdown)).status == 0


def test_svg_labels_are_checked_and_attributes_and_comments_are_skipped() -> (
    None
):
    svg = web_fixture(
        "test_glossary/svg-labels-are-checked-and-attributes-and-comments-are-skipped-svg.html"
    )
    assert checked(COMMAND, inputs(svg=svg)).lines == (
        'figure.svg:4: "adapter"; fix: use "Shell"',
        'figure.svg:5: "FACTORY"; fix: use "Core"',
        "Found 2 issues",
    )


def test_locations_follow_multiline_code_and_punctuation() -> None:
    assert checked(
        COMMAND,
        inputs("Use `one\ntwo` and the factory.\n"),
    ).lines == ('guide.md:2: "factory"; fix: use "Core"', "Found 1 issues")


def test_svg_locations_follow_multiline_tags() -> None:
    assert checked(
        COMMAND,
        inputs(
            svg=web_fixture(
                "test_glossary/svg-locations-follow-multiline-tags.html"
            ),
        ),
    ).lines == ('figure.svg:2: "factory"; fix: use "Core"', "Found 1 issues")


def test_a_shared_glossary_checks_only_the_docs_its_part_owns() -> None:
    repository = FrozenOrderedDict.of({
        "GLOSSARY.md": GLOSSARY,
        "README.md": "# Factory",
        "docs/guide.md": "# Factory",
        "docs/figure.svg": web_fixture("test_glossary/inputs.html"),
        "other/README.md": "# Factory",
        "other/GLOSSARY.md": "# Other",
    })
    files = (*FILES, PurePosixPath("README.md"))
    parts = (PurePosixPath(), COMMAND)
    part = scope_of(files, prefix=COMMAND, parts=parts)
    assert run(part, texts=keyed(repository)).lines == (
        'guide.md:1: "Factory"; fix: use "Core"',
        "Found 1 issues",
    )
    root = scope_of(files, prefix=ROOT, parts=parts)
    assert run(root, texts=keyed(repository)).lines == (
        'README.md:1: "Factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_a_folder_glossary_without_a_gate_governs_its_documents() -> None:
    files = (
        PurePosixPath("GLOSSARY.md"),
        PurePosixPath("docs/GLOSSARY.md"),
        PurePosixPath("docs/a.md"),
    )
    repository = FrozenOrderedDict.of({
        "GLOSSARY.md": "## Shell\n",
        "docs/GLOSSARY.md": GLOSSARY,
        "docs/a.md": "# Factory",
    })
    root = scope_of(files, prefix=ROOT, parts=(PurePosixPath(),))
    assert FrozenList(map(str, documents(root))) == (
        "GLOSSARY.md",
        "docs/GLOSSARY.md",
        "docs/a.md",
    )
    assert run(root, texts=keyed(repository)).lines == (
        'docs/a.md:1: "Factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_a_document_outside_every_part_is_checked_once() -> None:
    files = (
        PurePosixPath("GLOSSARY.md"),
        PurePosixPath("README.md"),
        PurePosixPath("one/a.md"),
        PurePosixPath("two/b.md"),
    )
    repository = FrozenOrderedDict.of({
        "GLOSSARY.md": GLOSSARY,
        "README.md": "# Factory",
        "one/a.md": "x",
        "two/b.md": "x",
    })
    parts = (PurePosixPath("one"), PurePosixPath("two"))
    assert FrozenList(
        line
        for prefix in (ROOT, PurePosixPath("one"), PurePosixPath("two"))
        for line in run(
            scope_of(files, prefix=prefix, parts=parts),
            texts=keyed(repository),
        ).lines
    ) == (
        'README.md:1: "Factory"; fix: use "Core"',
        "Found 1 issues",
        "All checks passed",
        "All checks passed",
    )


def test_malformed_svg_reports_its_location() -> None:
    outcome = checked(
        COMMAND,
        inputs(
            svg=web_fixture(
                "test_glossary/malformed-svg-reports-its-location.html"
            )
        ),
    )

    assert outcome.status == 1
    assert outcome.lines == (
        "figure.svg:2: invalid SVG XML (mismatched tag)",
        "Found 1 issues",
    )


TERMS: Final = (
    "## Core\n\n"
    "_Avoid_: factory, `X-ray`, X, ``\n\n"
    "## Reset factory\n\n"
    "## Factory reset\n"
)


def flagged(
    markdown: str,
    glossary: str = TERMS,
    name: str = "doc.md",
) -> FrozenList[str]:
    texts = FrozenOrderedDict.of({"GLOSSARY.md": glossary, name: markdown})
    return checked(
        ROOT, texts, files=(PurePosixPath("GLOSSARY.md"), PurePosixPath(name))
    ).lines


@pytest.mark.parametrize(
    ("markdown", "line"),
    FrozenList((
        ("a\nUse `one\ntwo` and factory.", 3),
        ('[a\nb](x.md\n"t") factory', 3),
        ('[a  \nb](x.md\n"t") factory', 3),
        ("[`a\nb`](x.md) factory", 2),
        ("`a\nb` c\nfactory", 3),
        ("a  \nfactory", 2),
        ("a\n<b\nc>factory", 3),
    )),
)
def test_lines_follow_breaks_and_code_links_and_html_that_span_lines(
    markdown: str,
    line: int,
) -> None:
    assert flagged(markdown) == (
        f'doc.md:{line}: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "markdown",
    FrozenList(("the`x`factory", "the![i](p.png)factory")),
)
def test_code_and_images_hide_their_text_but_still_end_a_word(
    markdown: str,
) -> None:
    assert flagged(markdown) == (
        'doc.md:1: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "markdown",
    FrozenList(("<https://example.com/factory>", "<factory@example.com>")),
)
def test_an_autolink_shows_only_its_destination_and_is_skipped(
    markdown: str,
) -> None:
    assert flagged(f"{markdown}\nA factory.") == (
        'doc.md:2: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_only_an_avoided_word_inside_a_preferred_term_is_allowed() -> None:
    assert flagged("A factory reset and a factory.") == (
        'doc.md:1: "factory"; fix: use "Core"',
        "Found 1 issues",
    )
    assert flagged("Use the reset factory.") == ("All checks passed",)


def test_aliases_drop_backticks_and_empty_aliases() -> None:
    assert flagged("An X-ray, an X and `` here.") == (
        'doc.md:1: "X"; fix: use "Core"',
        'doc.md:1: "X-ray"; fix: use "Core"',
        "Found 2 issues",
    )


def test_an_avoided_alias_before_any_term_names_no_term() -> None:
    glossary = "_Avoid_: factory\n\n## Core\n\n_Avoid_: adapter\n"
    assert flagged("A factory adapter.", glossary) == (
        'doc.md:1: "adapter"; fix: use "Core"',
        "Found 1 issues",
    )


def test_the_glossary_prose_is_checked_beside_its_avoid_lines() -> None:
    glossary = "## Core\n_Avoid_: factory\nfactory is wrong.\n"
    assert flagged("", glossary) == (
        'GLOSSARY.md:3: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_an_avoid_line_outside_the_glossary_is_checked() -> None:
    assert flagged("_Avoid_: factory\n") == (
        'doc.md:1: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_docs_pass_without_a_glossary_or_without_avoided_terms() -> None:
    files = (PurePosixPath("docs/guide.md"),)
    texts = FrozenOrderedDict.of({"docs/guide.md": "x"})
    assert FrozenList(map(str, documents(scope_of(files, prefix=ROOT)))) == ()
    assert checked(ROOT, texts, files=files).lines == ("All checks passed",)
    assert flagged("A factory.", "## Core\n") == ("All checks passed",)


@pytest.mark.parametrize(
    ("svg", "found"),
    FrozenList((
        (
            (
                '<s:svg xmlns:s="http://www.w3.org/2000/svg">'
                "<s:text>factory</s:text></s:svg>"
            ),
            ('figure.svg:1: "factory"; fix: use "Core"', "Found 1 issues"),
        ),
        (
            web_fixture(
                "test_glossary/svg-labels-are-whole-text-elements.html"
            ),
            ("All checks passed",),
        ),
        (
            web_fixture(
                "test_glossary/svg-labels-are-whole-text-elements-3.html"
            ),
            ('figure.svg:1: "factory"; fix: use "Core"', "Found 1 issues"),
        ),
        (
            web_fixture(
                "test_glossary/svg-labels-are-whole-text-elements-5.html"
            ),
            (
                'figure.svg:1: "decision maker"; fix: use "Core"',
                "Found 1 issues",
            ),
        ),
        (
            web_fixture(
                "test_glossary/svg-labels-are-whole-text-elements-7.html"
            ),
            (
                "figure.svg:2: invalid SVG XML (no element found)",
                "Found 1 issues",
            ),
        ),
    )),
)
def test_svg_labels_are_whole_text_elements(
    svg: str,
    found: Iterable[str],
) -> None:
    assert checked(COMMAND, inputs(svg=svg)).lines == FrozenList(found)


def test_only_the_text_an_autolink_opens_is_hidden() -> None:
    (inline,) = MarkdownIt().parseInline(
        "see <https://example.com> or [factory](factory)",
    )
    assert FrozenList(markdown_parts(inline, start=3)) == (
        (3, "see "),
        (3, "\x00"),
        (3, " or "),
        (3, "factory"),
    )


SVG_NAME: Final = "figure.svg"


@pytest.mark.parametrize(
    ("svg", "found"),
    FrozenList((
        (
            (
                web_fixture(
                    "test_glossary/separately-positioned-tspans-end-a-word.html"
                )
            ),
            ("All checks passed",),
        ),
        (
            (
                web_fixture(
                    "test_glossary/separately-positioned-tspans-end-a-word-3.html"
                )
            ),
            ('figure.svg:2: "factory"; fix: use "Core"', "Found 1 issues"),
        ),
    )),
)
def test_separately_positioned_tspans_end_a_word(
    svg: str,
    found: Iterable[str],
) -> None:
    assert flagged(svg, name=SVG_NAME) == FrozenList(found)


def test_svg_foreign_object_text_is_read() -> None:
    svg = web_fixture("test_glossary/svg-foreign-object-text-is-read-svg.html")
    assert flagged(svg, name=SVG_NAME) == (
        'figure.svg:2: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_svg_style_inside_text_is_not_read() -> None:
    svg = web_fixture(
        "test_glossary/svg-style-inside-text-is-not-read-svg.html"
    )
    assert flagged(svg, name=SVG_NAME) == ("All checks passed",)


def test_markdown_html_blocks_are_read_without_their_markup() -> None:
    markdown = web_fixture(
        "test_glossary/markdown-html-blocks-are-read-without-their-markup-markdown.html"
    )
    assert flagged(markdown) == (
        'doc.md:3: "factory"; fix: use "Core"',
        "Found 1 issues",
    )


def test_bare_urls_are_skipped_but_end_a_word() -> None:
    markdown = "See https://example.com/factory and\nwww.example.com/factory.\n"
    assert flagged(f"{markdown}A factory.") == (
        'doc.md:3: "factory"; fix: use "Core"',
        "Found 1 issues",
    )
