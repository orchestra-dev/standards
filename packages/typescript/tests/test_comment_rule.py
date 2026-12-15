from typing import Final

import pytest
from checks.rules.repository.policy import Policy
from standards_testkit.helpers import entry, lines, posix_paths
from standards_typescript.rules.drift import TYPESCRIPT
from standards_typescript.rules.drift import TYPESCRIPT
from std.collections import FrozenList, FrozenOrderedDict, ReadableMapping

from tests.texts import policy_run

STD: Final = "C:/standards"
RESHAPE: Final = (
    "fix: name, type or restructure the code so it needs none,"
    " or, if it explains what we can't reshape, a `comment` exception with"
    " its reason"
)


def checked(texts: ReadableMapping[str, str]) -> FrozenList[str]:
    files = FrozenList(path for path in texts if path != "exceptions.toml")
    return lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(files),
            ),
            texts,
        ),
    )


def failed(*places: str, why: str = "comment") -> FrozenList[str]:
    return FrozenList((
        *(f"{place}: {why}; {RESHAPE}" for place in places),
        f"Found {len(places)} issues",
    ))


def test_a_biome_ignore_suppresses_nothing_so_it_is_reported_as_a_comment() -> (
    None
):
    text = "const a = 1;\n// biome-ignore lint: x\n"
    assert checked(FrozenOrderedDict.of({"a.ts": text})) == failed("a.ts:2")


DIRECTIVE: Final = "triple-slash directive; fix: name it in `compilerOptions.types` in tsconfig.json"


def test_a_triple_slash_directive_fails_naming_compiler_options_types() -> None:
    text = '/// <reference types="x" />\nconst a = 1;\n'
    assert checked(FrozenOrderedDict.of({"a.ts": text})) == (
        f"a.ts:1: {DIRECTIVE}",
        "Found 1 issues",
    )


def hidden(place: str, tag: str) -> str:
    return (
        f"{place}: knip tag `{tag}` takes the code after it out of the"
        " dead-code checks; fix: remove it"
    )


@pytest.mark.parametrize(
    "tag",
    FrozenList(("@public", "@beta", "@alias", "@internal")),
)
def test_a_knip_tag_fails_even_under_a_comment_exception(tag: str) -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.ts", rule="comment"),
        "a.ts": f"const a = 1;\n/** {tag} */\nexport const b = a;\n",
    })
    assert checked(texts) == (hidden("a.ts:2", tag), "Found 1 issues")


def test_a_knip_tag_in_a_line_comment_fails() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.ts", rule="comment"),
        "a.ts": "// note\n// @internal\nexport const b = 1;\n",
    })
    assert checked(texts) == (hidden("a.ts:2", "@internal"), "Found 1 issues")


def test_a_knip_tag_fails_beside_the_comment_it_sits_in() -> None:
    text = "/** @public */\nexport const b = 1;\n"
    assert checked(FrozenOrderedDict.of({"a.ts": text})) == (
        hidden("a.ts:1", "@public"),
        f"a.ts:1: JSDoc comment; {RESHAPE}",
        "Found 2 issues",
    )


@pytest.mark.parametrize(
    ("text", "exceptions"),
    FrozenList((
        (
            "/** @publicly @param b */\nexport const b = 1;\n",
            entry("a.ts", rule="comment"),
        ),
        ('export const b = "@public";\n', ""),
    )),
    ids=FrozenList(("other-tag", "string")),
)
def test_text_that_is_no_knip_tag_passes(text: str, exceptions: str) -> None:
    texts = FrozenOrderedDict.of({"exceptions.toml": exceptions, "a.ts": text})
    assert checked(texts) == ("All checks passed",)


@pytest.mark.parametrize(
    ("file", "text", "why"),
    FrozenList((
        ("a.ts", "const a = 1;\n// note\n", "comment"),
        ("a.ts", "const a = 1;\n/** note */\n", "JSDoc comment"),
    )),
)
def test_a_comment_fails_by_file_and_line_with_the_fix(
    file: str,
    text: str,
    why: str,
) -> None:
    assert checked(FrozenOrderedDict.of({file: text})) == failed(
        f"{file}:2",
        why=why,
    )


@pytest.mark.parametrize(
    "text",
    FrozenList((
        'const a = "// not a comment";\n',
        "const a = `// not ${b} a comment`;\n",
        "const a = /\\/\\/ not a comment/;\n",
    )),
)
def test_a_comment_marker_inside_a_literal_passes(text: str) -> None:
    assert checked(FrozenOrderedDict.of({"a.ts": text})) == (
        "All checks passed",
    )


def test_a_licence_header_passes() -> None:
    assert checked(
        FrozenOrderedDict.of({
            "a.ts": "// SPDX-License-Identifier: MIT\n// Copyright 2026 Someone\nconst a = 1;\n",
        }),
    ) == ("All checks passed",)


def test_a_comment_exception_is_a_known_rule() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.ts", rule="comment"),
        "a.ts": "// x\n",
    })
    assert checked(texts) == ("All checks passed",)


@pytest.mark.parametrize("linter", FrozenList(("eslint", "oxlint")))
def test_a_suppression_is_reported_once_as_a_suppression(linter: str) -> None:
    marker = f"// {linter}-disable"
    assert checked(FrozenOrderedDict.of({"a.ts": f"{marker}\n"})) == (
        (
            f"a.ts:1: `{marker}` silences oxlint; fix: change the code so"
            " oxlint passes, or, if the rule can't apply, an exception for that"
            " rule with its reason"
        ),
        "Found 1 issues",
    )
