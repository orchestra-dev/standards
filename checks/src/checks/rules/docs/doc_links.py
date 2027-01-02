import re
from enum import Enum, auto
from functools import reduce
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Final, final
from unicodedata import category
from urllib.parse import unquote, urlsplit
lazy from collections.abc import Iterable, Iterator

from markdown_it import MarkdownIt, rules_inline
from markdown_it.token import Token
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.record import record
lazy from markdown_it.parser_inline import RuleFuncInlineType
lazy from markdown_it.rules_inline import StateInline

from checks.base.guidance import generated
from checks.base.values import normalized, summarized, text
lazy from checks.base.values import Outcome


@final
@record
class Link:
    destination: str
    target: PurePosixPath
    anchor: str


@final
@record
class Span:
    line: int
    content: str
    path: PurePosixPath


@final
@record
class Scope:
    prefix: PurePosixPath
    files: FrozenOrderedSet[PurePosixPath]
    parts: FrozenList[PurePosixPath]

    def owns(self, path: PurePosixPath) -> bool:
        holders = FrozenList.of(
            part for part in self.parts if path.is_relative_to(part)
        )
        return not holders or max(holders, key=depth) == self.prefix

    def contains(self, path: PurePosixPath) -> bool:
        return path.is_relative_to(self.prefix) and self.owns(path)

    @property
    def sources(self) -> FrozenList[PurePosixPath]:
        return FrozenList.of(filter(self.reads, self.files))

    def reads(self, path: PurePosixPath) -> bool:
        return is_markdown(path) and self.contains(path) and not generated(path)

    def links(
        self,
        texts: OrderedMapping[PurePosixPath, str],
    ) -> Iterator[tuple[PurePosixPath, Link]]:
        return (
            (source, link)
            for source in self.sources
            for destination in destinations(tokens_at(texts, path=source))
            if (link := relative_link(source, destination=destination))
            is not None
        )


def depth(path: PurePosixPath) -> int:
    return len(path.parts)


def scope_of(
    files: Iterable[PurePosixPath],
    *,
    prefix: PurePosixPath,
    parts: Iterable[PurePosixPath] = (),
) -> Scope:
    return Scope(
        prefix=prefix,
        files=FrozenOrderedSet.of(files),
        parts=FrozenList.of(parts),
    )


def is_markdown(path: PurePosixPath) -> bool:
    return path.suffix.lower() in {".md", ".markdown"}


SOURCE_BREAK: Final = "source_break"
SLUG_PUNCTUATION: Final = FrozenOrderedSet.of(" _-")


def source_breaks(rule: RuleFuncInlineType) -> RuleFuncInlineType:
    def apply(state: StateInline, silent: object) -> bool:
        start = state.pos
        previous = len(state.tokens)
        matched = rule(state, silent is True)
        if matched and silent is not True:
            represented = sum(map(line_breaks, state.tokens[previous:]))
            skipped = state.src.count("\n", start, state.pos) - represented
            breaks = FrozenList.of(
                Token(SOURCE_BREAK, "", 0, level=state.level)
                for _ in range(skipped)
            )
            state.tokens.extend(breaks)
            state.tokens_meta.extend(None for _ in breaks)
        return matched

    return apply


def markdown() -> MarkdownIt:
    parser = MarkdownIt()
    for name, rule in (
        ("backticks", rules_inline.backtick),
        ("link", rules_inline.link),
        ("image", rules_inline.image),
        ("html_inline", rules_inline.html_inline),
    ):
        parser.inline.ruler.at(name, source_breaks(rule))
    return parser


def parse(source: str) -> FrozenList[Token]:
    return FrozenList.of(markdown().parse(source))


def tokens_at(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    path: PurePosixPath,
) -> FrozenList[Token]:
    return parse(text(texts, path=path))


def destinations(tokens: Iterable[Token]) -> Iterator[str]:
    return (
        target
        for token in tokens
        for target in (
            token.attrGet("href"),
            token.attrGet("src"),
            *destinations(token.children or ()),
        )
        if isinstance(target, str)
    )


def relative_link(source: PurePosixPath, *, destination: str) -> Link | None:
    if destination.startswith("/"):
        return None
    url = urlsplit(destination)
    if url.scheme:
        return None
    target = normalized(str(source.parent / unquote(url.path)))
    return Link(
        destination=destination,
        target=PurePosixPath(target) if url.path else source,
        anchor=unquote(url.fragment),
    )


def targets(
    scope: Scope,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet.of(
        link.target
        for _, link in scope.links(sources)
        if heading_target(link, files=scope.files)
    )


def heading_text(tokens: Iterable[Token]) -> str:
    return "".join(
        token.content
        if token.type in {"text", "code_inline"}
        else heading_text(token.children or ())
        for token in tokens
    )


def slug(title: str) -> str:
    return "".join(
        character.replace(" ", "-")
        for character in title.lower()
        if character in SLUG_PUNCTUATION
        or category(character).startswith(("L", "M", "N"))
    )


def free_anchor(used: OrderedSet[str], *, base: str, suffix: int = 0) -> str:
    anchor = f"{base}-{suffix}" if suffix else base
    if anchor not in used:
        return anchor
    return free_anchor(used, base=base, suffix=suffix + 1)


def add_anchor(used: OrderedSet[str], base: str) -> FrozenOrderedSet[str]:
    return used | FrozenOrderedSet(free_anchor(used, base=base))


def anchors(source: str) -> FrozenOrderedSet[str]:
    return reduce(
        add_anchor,
        (
            slug(heading_text(inline.children or ()))
            for before, inline in pairwise(parse(source))
            if before.type == "heading_open"
        ),
        FrozenOrderedSet[str](),
    )


PATH_EXTENSIONS: Final = (
    ".py",
    ".rs",
    ".ts",
    ".tsx",
    ".toml",
    ".json",
    ".yml",
    ".yaml",
    ".md",
    ".sh",
    ".env",
    ".lock",
)
NOT_A_PATH: Final = re.compile(r"\s|[*?\[\]{}<>]|://|^[-/~]")
SPAN_FIX: Final = "fix: name a path that exists, or drop the code span"
LINE_SUFFIX: Final = re.compile(r":\d+(?:-\d+)?$")


def span_path(content: str) -> PurePosixPath | None:
    if not content or NOT_A_PATH.search(content):
        return None
    path = LINE_SUFFIX.sub("", content).rstrip("/")
    if "/" in path or path.endswith(PATH_EXTENSIONS):
        return PurePosixPath(path)
    return None


def line_breaks(token: Token) -> int:
    return 1 if token.type in {"softbreak", "hardbreak", SOURCE_BREAK} else 0


def inline_code(inline: Token) -> Iterator[tuple[int, str]]:
    first = next(iter(inline.map or (0,))) + 1
    children = inline.children or ()
    return (
        (first + sum(map(line_breaks, children[:index])), token.content)
        for index, token in enumerate(children)
        if token.type == "code_inline"
    )


def inline_spans(inline: Token) -> Iterator[Span]:
    return (
        Span(line=line, content=content, path=path)
        for line, content in inline_code(inline)
        if (path := span_path(content)) is not None
    )


def path_spans(tokens: Iterable[Token]) -> Iterator[Span]:
    return (
        span
        for token in tokens
        if token.type == "inline"
        for span in inline_spans(token)
    )


def span_target(
    source: PurePosixPath,
    *,
    path: PurePosixPath,
    paths: OrderedSet[PurePosixPath],
    names: OrderedMapping[str, PurePosixPath],
) -> PurePosixPath | None:
    if depth(path) == 1:
        return names.get(path.name)
    candidates = (
        normalized((base / path).as_posix())
        for base in (source.parent, *source.parent.parents)
    )
    return next(
        (
            candidate
            for candidate in map(PurePosixPath, candidates)
            if candidate in paths
        ),
        None,
    )


def heading_target(link: Link, *, files: OrderedSet[PurePosixPath]) -> bool:
    return (
        bool(link.anchor) and link.target in files and is_markdown(link.target)
    )


def finding(
    source: PurePosixPath,
    *,
    link: Link,
    paths: OrderedSet[PurePosixPath],
    headings: OrderedMapping[PurePosixPath, FrozenOrderedSet[str]],
) -> str:
    if link.target not in paths:
        return f"{source}: {link.destination}; fix: link to an existing project path"
    match headings.get(link.target):
        case None:
            return ""
        case anchors if link.anchor and link.anchor not in anchors:
            return f"{source}: {link.destination}; fix: use an existing heading anchor"
        case _:
            return ""


def span_findings(
    scope: Scope,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    paths: OrderedSet[PurePosixPath],
) -> Iterator[str]:
    names = named(scope.files)
    return (
        f"{source.relative_to(scope.prefix)}:{span.line}: `{span.content}`; {SPAN_FIX}"
        for source in scope.sources
        for span in path_spans(tokens_at(texts, path=source))
        if span_target(source, path=span.path, paths=paths, names=names) is None
    )


def run(scope: Scope, *, texts: OrderedMapping[PurePosixPath, str]) -> Outcome:
    return summarized(findings(scope, texts=texts))


def with_folders(
    files: OrderedSet[PurePosixPath],
) -> FrozenOrderedSet[PurePosixPath]:
    return FrozenOrderedSet.of(files) | FrozenOrderedSet.of(
        parent for file in files for parent in file.parents
    )


def named(
    files: OrderedSet[PurePosixPath],
) -> OrderedMapping[str, PurePosixPath]:
    return FrozenOrderedDict.of_pairs((file.name, file) for file in files)


class TargetLookup(Enum):
    PATH = auto()
    HEADINGS = auto()


@final
@record
class Target:
    path: PurePosixPath
    lookup: TargetLookup


def reached(
    source: PurePosixPath,
    *,
    text: str,
    files: OrderedSet[PurePosixPath],
) -> OrderedSet[Target]:
    tokens = parse(text)
    paths = with_folders(files)
    names = named(files)
    links = FrozenList.of(
        link
        for destination in destinations(tokens)
        if (link := relative_link(source, destination=destination)) is not None
        and link.target in paths
    )
    return FrozenOrderedSet(
        *(
            Target(
                path=link.target,
                lookup=TargetLookup.HEADINGS
                if heading_target(link, files=files)
                else TargetLookup.PATH,
            )
            for link in links
        ),
        *(
            Target(path=found, lookup=TargetLookup.PATH)
            for span in path_spans(tokens)
            if (
                found := span_target(
                    source,
                    path=span.path,
                    paths=paths,
                    names=names,
                )
            )
            is not None
        ),
    )


def findings(
    scope: Scope,
    *,
    texts: OrderedMapping[PurePosixPath, str],
) -> FrozenList[str]:
    links = FrozenList.of(scope.links(texts))
    paths = with_folders(scope.files)
    headings = FrozenOrderedDict.of_pairs(
        (target, anchors(text(texts, path=target)))
        for target in targets(scope, sources=texts)
    )
    return FrozenList.of(
        issue
        for source, link in links
        if (
            issue := finding(
                source.relative_to(scope.prefix),
                link=link,
                paths=paths,
                headings=headings,
            )
        )
    ) + FrozenList.of(span_findings(scope, texts=texts, paths=paths))
