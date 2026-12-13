from functools import partial
from tokenize import TokenError, TokenInfo, generate_tokens, tok_name
lazy from collections.abc import Iterator, Mapping

from std.collections import FrozenList, FrozenOrderedSet
from std.result import Ok, catching

from standards_python.rules.mutmut import Lexeme, diff_side, rewords


@catching(TokenError)
def token_after(found: Iterator[TokenInfo]) -> TokenInfo | None:
    return next(found, None)


def next_token(found: Iterator[TokenInfo]) -> TokenInfo | None:
    match token_after(found):
        case Ok(token):
            return token
        case _:
            return None


def tokens(text: str) -> Iterator[TokenInfo]:
    lines = iter(text.splitlines(keepends=True))
    found = generate_tokens(partial(next, lines, ""))
    return iter(partial(next_token, found), None)


def lexemes(text: str) -> FrozenList[Lexeme]:
    return FrozenList(
        Lexeme(kind=tok_name.get(token.type, ""), text=token.string)
        for token in tokens(text)
    )


def reworded(diff: str) -> bool:
    return rewords(
        lexemes(diff_side(diff, marker="-")),
        after=lexemes(diff_side(diff, marker="+")),
    )


def reworded_keys(diffs: Mapping[str, str]) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        key for key, diff in diffs.items() if reworded(diff)
    )
