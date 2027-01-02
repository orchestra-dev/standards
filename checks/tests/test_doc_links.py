from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from markdown_it import MarkdownIt
from markdown_it.token import Token
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import amend, to

from checks.base.values import summarized
from checks.rules.docs.doc_links import (
    SOURCE_BREAK,
    SPAN_FIX,
    findings,
    inline_spans,
    parse,
    scope_of,
    targets,
)
from tests.web_fixtures import web_fixture
lazy from checks.base.values import Outcome

ROOT: Final = PurePosixPath()
FILES: Final = (
    PurePosixPath("README.md"),
    PurePosixPath("docs/guide.md"),
    PurePosixPath("docs/image.png"),
)
GUIDE: Final = "# What's new?\n"


def keyed(
    texts: OrderedMapping[str, str],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), text) for path, text in texts.items()
    )


def checked(
    texts: OrderedMapping[str, str],
    prefix: PurePosixPath = ROOT,
    *,
    files: Iterable[PurePosixPath] = FILES,
) -> Outcome:
    scope = scope_of(files, prefix=prefix)
    sources = keyed(texts)
    return summarized(findings(scope, texts=sources))


def read(
    texts: OrderedMapping[str, str],
    prefix: PurePosixPath = ROOT,
) -> FrozenList[str]:
    scope = scope_of(FILES, prefix=prefix)
    paths = FrozenOrderedSet(
        *scope.sources, *targets(scope, sources=keyed(texts))
    )
    return FrozenList.of(map(str, paths))


def test_missing_relative_file_and_heading_fail() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": "[gone](docs/gone.md) [old](docs/guide.md#old)",
        "docs/guide.md": GUIDE,
    })
    outcome = checked(texts)

    assert outcome.status == 1
    assert outcome.lines == (
        "README.md: docs/gone.md; fix: link to an existing project path",
        "README.md: docs/guide.md#old; fix: use an existing heading anchor",
        "Found 2 issues",
    )


def test_relative_files_directories_and_heading_anchors_resolve() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": (
            "[guide](docs/guide.md#whats-new) [docs](docs/) "
            "![image](docs/image.png) [web](https://example.org/missing)"
        ),
        "docs/guide.md": (
            f"{GUIDE}[here](#whats-new) [readme](../README.md) "
            "[email](mailto:docs@example.org)"
        ),
    })

    assert read(FrozenOrderedDict[str, str]()) == ("README.md", "docs/guide.md")
    assert read(texts) == ("README.md", "docs/guide.md")
    assert checked(texts).status == 0


def test_titles_encoded_paths_unicode_and_duplicate_headings_resolve() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": (
            '[duplicate](docs/other%20guide.md#caf%C3%A9-1 "Title")\n'
            "[image](docs/image.png#asset)\n"
            "`[literal](ignored.md)`\n"
            "\n```md\n[example](absent.md)\n```\n"
        ),
        "docs/other guide.md": "# Café\n\nCafé\n====\n",
    })

    assert (
        checked(
            texts, files=(*FILES, PurePosixPath("docs/other guide.md"))
        ).status
        == 0
    )


def test_a_heading_inside_a_code_example_does_not_resolve() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": "[guide](docs/guide.md#example)",
        "docs/guide.md": "```markdown\n# Example\n```\n",
    })

    assert checked(texts).status == 1


def test_nested_projects_can_link_to_ancestors_without_checking_their_links() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "docs/guide.md": "[up](../README.md#here)",
        "README.md": "# Here\n\n[ignored](missing.md)",
    })

    assert read(texts, PurePosixPath("docs")) == ("docs/guide.md", "README.md")
    assert checked(texts, PurePosixPath("docs")).status == 0


def test_a_missing_image_and_a_missing_heading_of_the_same_file_fail() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": (
            "# Here\n\n![gone](docs/gone.png) [here](#here) [there](#there)"
            " [root](/absent.md) [top](./)"
        ),
    })
    assert checked(texts).lines == (
        "README.md: docs/gone.png; fix: link to an existing project path",
        "README.md: #there; fix: use an existing heading anchor",
        "Found 2 issues",
    )


def test_a_generated_skill_file_is_no_source() -> None:
    files = (
        PurePosixPath(".agents/skills/standards-python/SKILL.md"),
        PurePosixPath("docs/guide.md"),
    )
    assert scope_of(files, prefix=ROOT).sources == (
        PurePosixPath("docs/guide.md"),
    )


def test_a_markdown_extension_file_is_a_source() -> None:
    texts = FrozenOrderedDict.of({"docs/a.markdown": "[gone](gone.md)"})
    assert checked(texts, files=(PurePosixPath("docs/a.markdown"),)).lines == (
        "docs/a.markdown: gone.md; fix: link to an existing project path",
        "Found 1 issues",
    )


def test_heading_anchors_keep_inline_text_marks_and_numbers() -> None:
    headings = (
        "# A `b` c\n"
        + web_fixture("test_doc_links/bold-heading.html")
        + "# ![Logo](docs/image.png) *Intro*\n"
        + "# Step 2: Café snake_case\n"
        + "# [Linked `b` c](README.md)\n"
        + "# Dup\n# Dup\n# Dup\n# Dup-1\n"
    )
    anchors = (
        "a-b-c",
        "bold-move",
        "logo-intro",
        "step-2-café-snake_case",
        "linked-b-c",
        "dup",
        "dup-1",
        "dup-2",
        "dup-1-1",
    )
    links = " ".join(f"[x](#{anchor})" for anchor in anchors)
    texts = FrozenOrderedDict.of({
        "README.md": f"{headings}\n{links} [x](#dup-3)"
    })
    assert checked(texts).lines == (
        "README.md: #dup-3; fix: use an existing heading anchor",
        "Found 1 issues",
    )


def test_a_source_break_is_a_bare_token_that_nests_nothing() -> None:
    children = FrozenList.of(
        (child.type, child.tag, child.nesting, child.level, child.content)
        for token in parse("[a](x\n'title') after\n")
        for child in token.children or ()
    )
    assert children == (
        ("link_open", "a", 1, 0, ""),
        ("text", "", 0, 1, "a"),
        ("link_close", "a", -1, 0, ""),
        (SOURCE_BREAK, "", 0, 0, ""),
        ("text", "", 0, 0, " after"),
    )


def test_a_code_span_naming_a_renamed_file_fails_on_its_line() -> None:
    texts = FrozenOrderedDict.of({
        "README.md": "# Files\n\nSee `docs/guide.md` and\n`docs/old.md:12-40`.\n",
    })
    assert checked(texts).lines == (
        f"README.md:4: `docs/old.md:12-40`; {SPAN_FIX}",
        "Found 1 issues",
    )


ROOTED: Final = "`docs/image.png` `image.png` `guide.md` `./guide.md:3`"


def test_code_spans_resolve_from_the_root_the_doc_folder_or_a_bare_name() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "docs/guide.md": f"{ROOTED}\n`../README.md` `docs/` `README.md`",
    })
    assert checked(texts).status == 0


@pytest.mark.parametrize(
    "span",
    FrozenList(
        "**/tests/**",
        "docs/[a-z].md",
        "--config=gone/x.toml",
        "https://example.org/gone.md",
        "<part>/config.toml",
        "no-gone",
        "PT009",
        "uv run gone/x.py",
        "/etc/gone.toml",
    ),
)
def test_globs_flags_urls_placeholders_and_rule_ids_are_not_paths(
    span: str,
) -> None:
    texts = FrozenOrderedDict.of({"README.md": f"`{span}`"})
    assert checked(texts).status == 0


def test_a_code_span_in_a_fenced_block_is_not_read() -> None:
    texts = FrozenOrderedDict.of({"README.md": "```md\n`docs/gone.md`\n```\n"})
    assert checked(texts).status == 0


@pytest.mark.parametrize(
    "span",
    FrozenList("docs/gone", "gone.md", "docs/X", "docs/gone/"),
)
def test_a_missing_folder_path_or_bare_file_name_fails(span: str) -> None:
    texts = FrozenOrderedDict.of({"README.md": f"`{span}`"})
    assert checked(texts).lines == (
        f"README.md:1: `{span}`; {SPAN_FIX}",
        "Found 1 issues",
    )


def test_a_bare_word_with_a_trailing_slash_is_not_a_path() -> None:
    texts = FrozenOrderedDict.of({"README.md": "`gone/`"})
    assert checked(texts).status == 0


@pytest.mark.parametrize(
    "before",
    FrozenList(
        "one\n\ntwo  \n",
        "one\n\ntwo\\\n",
        "one\n\ntwo\n",
        "one\n\n[a](docs/guide.md\n'title') ",
        "one\n\n`docs/image.png`\n",
    ),
)
def test_a_code_span_is_reported_on_the_line_it_sits_on(before: str) -> None:
    texts = FrozenOrderedDict.of({
        "README.md": f"{before}`docs/gone.md`\n",
        "docs/guide.md": GUIDE,
    })
    assert checked(texts).lines == (
        f"README.md:4: `docs/gone.md`; {SPAN_FIX}",
        "Found 1 issues",
    )


def test_a_part_reports_a_code_span_under_its_own_path() -> None:
    texts = FrozenOrderedDict.of({"docs/guide.md": "`gone.md`"})
    assert checked(texts, PurePosixPath("docs")).lines == (
        f"guide.md:1: `gone.md`; {SPAN_FIX}",
        "Found 1 issues",
    )


def test_an_inline_token_without_a_source_map_starts_on_the_first_line() -> (
    None
):
    [parsed] = MarkdownIt().parseInline("`docs/gone.md`")
    inline = amend(parsed, to(Token, map=None))
    assert [found.line for found in inline_spans(inline)] == [1]


def test_a_skill_folder_link_is_checked() -> None:
    texts = FrozenOrderedDict.of({
        ".agents/skills/build/SKILL.md": "[worker](WORKER.md)",
    })

    assert checked(
        texts, files=(PurePosixPath(".agents/skills/build/SKILL.md"),)
    ).lines == (
        ".agents/skills/build/SKILL.md: WORKER.md; fix: link to an existing project path",
        "Found 1 issues",
    )
