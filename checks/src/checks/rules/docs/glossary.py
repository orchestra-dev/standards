import re
from contextlib import closing
from enum import Enum, auto
from itertools import accumulate, islice, pairwise, takewhile
from operator import attrgetter
from pathlib import PurePosixPath
from re import IGNORECASE, Pattern, escape
from typing import Final, final
from xml.parsers.expat import ErrorString
lazy from collections.abc import Iterable, Iterator

from defusedxml.ElementTree import DefusedXMLParser, ParseError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import record, stateful
from std.result import Err, catching
lazy from markdown_it.token import Token
lazy from std.collections import OrderedSet

from checks.base.guidance import generated
from checks.base.values import summarized, text
from checks.rules.docs.doc_links import (
    Scope,
    heading_text,
    is_markdown,
    line_breaks,
    markdown,
    parse,
    tokens_at,
)
lazy from checks.base.values import Outcome

AVOID: Final = re.compile(r"^_Avoid_:[ \t]*(.*)$")
TERM: Final = re.compile(r"^\*\*(.+?)\*\*:\s*")
QUALIFIER: Final = re.compile(r"^(?:as|which)\s", IGNORECASE)
SVG_LABELS: Final = FrozenOrderedSet("text", "title", "desc", "foreignObject")
SVG_POSITIONS: Final = FrozenOrderedSet("x", "y", "dx", "dy")
UNSEEN: Final = FrozenOrderedSet("style", "script")
UNSEEN_HTML: Final = re.compile(
    rf"<(/?)(?:{'|'.join(UNSEEN)})(?![\w-])",
    IGNORECASE,
)
BARE_URL: Final = re.compile(
    r"(?:\b[a-z][a-z\d+.-]*://|\bwww\.)\S+",
    IGNORECASE,
)
AUTOLINK: Final = "autolink"
CLOSING: Final = "/"


@final
@stateful
class Term:
    preferred: str
    avoided: FrozenList[Pattern[str]]


@final
@record
class Avoided:
    aliases: str


@final
@record
class Label:
    text: str
    lines: FrozenList[tuple[int, int]]

    def line_at(self, offset: int) -> int:
        return next(line for end, line in self.lines if offset < end)


def extended(span: tuple[int, int], part: tuple[int, int]) -> tuple[int, int]:
    end, _ = span
    length, line = part
    return end + length, line


def label_at(parts: OrderedSequence[tuple[int, str]]) -> Label:
    return Label(
        text="".join(content for _, content in parts),
        lines=FrozenList.of(
            accumulate(
                ((len(content), line) for line, content in parts),
                extended,
            ),
        ),
    )


def glossary_path(
    directory: PurePosixPath,
    *,
    files: Iterable[PurePosixPath],
) -> PurePosixPath | None:
    return next(
        (
            path
            for ancestor in (directory, *directory.parents)
            if (path := ancestor / "GLOSSARY.md") in files
        ),
        None,
    )


def is_labelled(path: PurePosixPath) -> bool:
    return is_markdown(path) or path.suffix.lower() == ".svg"


def is_read(path: PurePosixPath, *, scope: Scope) -> bool:
    return is_labelled(path) and scope.contains(path) and not generated(path)


def governed(
    scope: Scope,
) -> OrderedMapping[PurePosixPath, FrozenList[PurePosixPath]]:
    pairs = FrozenList.of(
        (path, glossary)
        for path in scope.files
        if is_read(path, scope=scope)
        and (glossary := glossary_path(path.parent, files=scope.files))
        is not None
    )
    return FrozenOrderedDict.of_pairs(
        (
            glossary,
            FrozenList.of(path for path, owner in pairs if owner == glossary),
        )
        for glossary in FrozenOrderedSet.of(glossary for _, glossary in pairs)
    )


def documents(scope: Scope) -> OrderedSet[PurePosixPath]:
    groups = governed(scope)
    return FrozenOrderedSet(
        *groups, *(path for paths in groups.values() for path in paths)
    )


def glossary_lines(
    inline: Token,
    *,
    opening: Token,
) -> Iterator[str | Avoided]:
    if opening.type == "heading_open":
        yield heading_text(inline.children or ())
    for line in inline.content.splitlines():
        if term := TERM.match(line):
            yield term[1]
        if avoid := AVOID.fullmatch(line.strip()):
            yield Avoided(aliases=avoid[1])


def declarations(tokens: Iterable[Token]) -> Iterator[str | Avoided]:
    for before, inline in pairwise(tokens):
        if inline.type == "inline":
            yield from glossary_lines(
                inline,
                opening=before,
            )


def avoided(preferred: str | None, *, avoid: str) -> Iterator[Term]:
    def unqualified(item: str) -> bool:
        return not QUALIFIER.match(item)

    if preferred is not None:
        yield Term(
            preferred=preferred,
            avoided=FrozenList.of(
                whole_phrase(item.strip("`"))
                for item in takewhile(
                    unqualified,
                    (item.strip() for item in avoid.split(",")),
                )
                if item.strip("`")
            ),
        )


type Preference = tuple[str | None, str | Avoided | None]


def carried(state: Preference, declared: str | Avoided) -> Preference:
    preferred, previous = state
    kept = previous if isinstance(previous, str) and previous else preferred
    return kept, declared


def terms(tokens: Iterable[Token]) -> Iterator[Term]:
    states = accumulate(declarations(tokens), carried, initial=(None, None))
    for preferred, declared in islice(states, 1, None):
        match declared:
            case Avoided(aliases=aliases):
                yield from avoided(preferred, avoid=aliases)
            case str():
                if declared:
                    yield Term(preferred=declared, avoided=FrozenList())
            case None:
                pass


def markdown_part(
    token: Token,
    *,
    index: int,
    hidden: OrderedSet[int],
) -> str | None:
    match token.type:
        case "text" if index in hidden:
            return "\x00"
        case "text":
            return BARE_URL.sub("\x00", token.content)
        case "softbreak" | "hardbreak":
            return "\n"
        case "code_inline" | "image":
            return "\x00"
        case _:
            return None


def unseen_slash(previous: str, token: Token) -> str:
    if token.type == "html_inline" and (
        tag := UNSEEN_HTML.match(token.content)
    ):
        return tag[1]
    return previous


def markdown_parts(inline: Token, *, start: int) -> Iterator[tuple[int, str]]:
    children = inline.children or ()
    slashes = accumulate(children, unseen_slash, initial=CLOSING)
    hidden = FrozenOrderedSet(
        *(
            index + 1
            for index, token in enumerate(children)
            if token.type == "link_open" and token.markup == AUTOLINK
        ),
        *(index for index, slash in enumerate(slashes) if slash != CLOSING),
    )
    return (
        (
            start
            + sum(line_breaks(child) for child in islice(children, index)),
            part,
        )
        for index, token in enumerate(children)
        if (part := markdown_part(token, index=index, hidden=hidden))
        is not None
    )


def html_label(block: Token) -> Label:
    start, _ = block.map or FrozenList[int]()
    [inline] = markdown().parseInline(block.content)
    parts = markdown_parts(inline, start=start + 1)
    return label_at(FrozenList.of(parts))


class MarkdownRole(Enum):
    DOCUMENT = auto()
    GLOSSARY = auto()


def markdown_labels(
    tokens: Iterable[Token],
    *,
    role: MarkdownRole,
) -> Iterator[Label]:
    for token in tokens:
        if token.type == "html_block":
            yield html_label(token)
        if token.type != "inline":
            continue
        start, _ = token.map or FrozenList[int]()
        excluded = FrozenOrderedSet.of(
            number
            for number, line in enumerate(token.content.splitlines(), start + 1)
            if role is MarkdownRole.GLOSSARY and AVOID.fullmatch(line.strip())
        )
        yield label_at(
            FrozenList.of(
                (line, "\x00" if line in excluded else content)
                for line, content in markdown_parts(token, start=start + 1)
            ),
        )


@final
class SvgTarget:
    __slots__: tuple[str, ...] = (
        "labels",
        "line",
        "open_tags",
        "parts",
        "unseen",
    )

    def __init__(self) -> None:
        self.line = 1
        self.open_tags = FrozenList[str]()
        self.parts = FrozenList[tuple[int, str]]()
        self.labels = FrozenList[Label]()
        self.unseen = FrozenList[bool]()

    def at_line(self, number: int) -> None:
        self.line = number

    def start(self, tag: str, *attributes: Iterable[str]) -> None:
        _, _, local = tag.rpartition("}")
        if self.open_tags and any(
            not SVG_POSITIONS.isdisjoint(given) for given in attributes
        ):
            self.parts += ((self.line, "\n"),)
        if not self.open_tags and local not in SVG_LABELS:
            return
        self.open_tags += (tag,)
        self.unseen += (local in UNSEEN,)

    def end(self, _tag: str) -> None:
        self.open_tags = self.open_tags[:-1]
        self.unseen = self.unseen[:-1]
        if self.open_tags or not self.parts:
            return
        self.labels += (label_at(self.parts),)
        self.parts = FrozenList()

    def data(self, content: str) -> None:
        if self.open_tags and not any(self.unseen):
            self.parts += ((self.line, content),)


def svg_labels(source: str) -> FrozenList[Label]:
    target = SvgTarget()
    with closing(DefusedXMLParser(target=target)) as parser:
        for number, chunk in enumerate(source.splitlines(keepends=True), 1):
            target.at_line(number)
            parser.feed(chunk)
            parser.flush()
    return FrozenList.of(target.labels)


def whole_phrase(phrase: str) -> Pattern[str]:
    words = r"\s+".join(escape(word) for word in phrase.split())
    return re.compile(rf"(?<!\w){words}(?!\w)", IGNORECASE)


@final
@record
class Occurrence:
    start: int
    end: int
    replacement: str
    matched: str


def term_matches(term: Term, *, text: str) -> Iterator[Occurrence]:
    return (
        Occurrence(
            start=match.start(),
            end=match.end(),
            replacement=term.preferred,
            matched=match.group(),
        )
        for avoided in term.avoided
        for match in avoided.finditer(text)
    )


def findings(
    path: PurePosixPath,
    *,
    label: Label,
    glossary: OrderedSequence[Term],
    protections: OrderedSequence[Pattern[str]],
) -> Iterator[str]:
    preferred = FrozenList.of(
        match.span()
        for pattern in protections
        for match in pattern.finditer(label.text)
    )
    occurrences = sorted(
        (
            match
            for term in glossary
            for match in term_matches(term, text=label.text)
        ),
        key=attrgetter("start", "end", "replacement", "matched"),
    )
    for found in occurrences:
        if any(
            first <= found.start and found.end <= last
            for first, last in preferred
        ):
            continue
        line = label.line_at(found.start)
        used = " ".join(found.matched.split())
        yield f'{path}:{line}: "{used}"; fix: use "{found.replacement}"'


@catching(ParseError)
def labels_of(
    path: PurePosixPath,
    *,
    source: str,
    tokens: OrderedSequence[Token],
) -> Iterable[Label]:
    return (
        markdown_labels(
            tokens or parse(source),
            role=MarkdownRole.GLOSSARY if tokens else MarkdownRole.DOCUMENT,
        )
        if tokens or is_markdown(path)
        else svg_labels(source)
    )


def document_findings(
    path: PurePosixPath,
    *,
    source: str,
    tokens: OrderedSequence[Token],
    glossary: OrderedSequence[Term],
    protections: OrderedSequence[Pattern[str]],
) -> Iterator[str]:
    match labels_of(path, source=source, tokens=tokens):
        case Err(error):
            line, _ = error.position
            yield f"{path}:{line}: invalid SVG XML ({ErrorString(error.code)})"
            return
        case returned:
            labels = returned.value
    for label in labels:
        yield from findings(
            path,
            label=label,
            glossary=glossary,
            protections=protections,
        )


def glossary_findings(
    name: PurePosixPath,
    *,
    paths: Iterable[PurePosixPath],
    texts: OrderedMapping[PurePosixPath, str],
    project: PurePosixPath,
) -> Iterator[str]:
    tokens = tokens_at(texts, path=name)
    declared = FrozenList.of(terms(tokens))
    if not any(term.avoided for term in declared):
        return
    protections = FrozenList.of(
        whole_phrase(term.preferred) for term in declared if not term.avoided
    )
    for path in paths:
        yield from document_findings(
            path.relative_to(project),
            source=text(texts, path=path),
            tokens=tokens if path == name else FrozenList(),
            glossary=declared,
            protections=protections,
        )


def run(scope: Scope, *, texts: OrderedMapping[PurePosixPath, str]) -> Outcome:
    project = scope.prefix
    return summarized(
        FrozenOrderedSet.of(
            finding
            for name, paths in governed(scope).items()
            for finding in glossary_findings(
                name,
                paths=paths,
                texts=texts,
                project=project,
            )
        ),
    )
