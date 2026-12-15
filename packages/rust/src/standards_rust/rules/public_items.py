from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.schema import Records, Schema, Wanted, decoded
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    ReadableMapping,
)
from std.record import record
from std.result import Err, Ok, Result
from std.schema import FrozenJsonValue, Malformed

from standards_rust.rules.rustdoc import FORMATS, RUSTDOC_ENVELOPE

type Identifier = int | str


@final
@record
class OrdinaryMember:
    identifier: Identifier
    owner: str


@final
@record
class TraitMember:
    identifier: Identifier
    owner: str


@final
@record
class TupleMember:
    identifier: Identifier
    owner: str


type Member = OrdinaryMember | TraitMember | TupleMember


@final
@record
class PublicSpan:
    filename: str = "?"
    begin: FrozenList[int] = FrozenList()
    end: FrozenList[int] = FrozenList()


@final
@record
class StructInner:
    kind: FrozenJsonValue = None
    fields: FrozenList[Identifier] = FrozenList()


@final
@record
class EnumInner:
    variants: FrozenList[Identifier] = FrozenList()


@final
@record
class TraitInner:
    items: FrozenList[Identifier] = FrozenList()


@final
@record
class ImplBlock:
    target: FrozenJsonValue = None
    items: FrozenList[Identifier] = FrozenList()


@final
@record
class PublicInner:
    struct: StructInner | None = None
    union: StructInner | None = None
    enum: EnumInner | None = None
    trait: TraitInner | None = None
    impl: ImplBlock | None = None
    function: FrozenJsonValue = None
    constant: FrozenJsonValue = None
    static: FrozenJsonValue = None
    type_alias: FrozenJsonValue = None
    macro: FrozenJsonValue = None


@final
@record
class PublicEntry:
    crate_id: int
    inner: PublicInner
    name: str | None = None
    span: PublicSpan | None = None
    visibility: FrozenJsonValue = None


@final
@record
class PublicDocument:
    index: FrozenOrderedDict[str, PublicEntry]


PUBLIC_DOCUMENT: Final[Schema[PublicDocument]] = Schema(name="PublicDocument")


@final
@record
class OrdinaryItem:
    name: str
    path: PurePosixPath
    begin: int
    end: int
    owner: str = ""

    @property
    def qualified(self) -> str:
        return f"{self.owner}::{self.name}" if self.owner else self.name


@final
@record
class TraitItem:
    name: str
    path: PurePosixPath
    begin: int
    end: int
    owner: str = ""

    @property
    def qualified(self) -> str:
        return f"{self.owner}::{self.name}" if self.owner else self.name


@final
@record
class TupleField:
    name: str
    path: PurePosixPath
    begin: int
    end: int
    owner: str = ""

    @property
    def qualified(self) -> str:
        return f"{self.owner}::{self.name}" if self.owner else self.name


type PublicItem = OrdinaryItem | TraitItem | TupleField


def declares(inner: PublicInner) -> bool:
    return any(
        kind is not None
        for kind in (
            inner.function,
            inner.constant,
            inner.static,
            inner.type_alias,
            inner.macro,
            inner.struct,
            inner.union,
            inner.enum,
            inner.trait,
        )
    )


def rendered(node: FrozenJsonValue) -> str:
    match node:
        case {"resolved_path": {"path": str(path), **rest}}:
            *_, name = path.split("::")
            return f"{name}{generic_arguments(rest.get('args'))}"
        case {"primitive": str(name)} | {"generic": str(name)}:
            return name
        case {"borrowed_ref": {"type": inner}}:
            return f"&{rendered(inner)}"
        case {"slice": inner}:
            return f"[{rendered(inner)}]"
        case _:
            return "?"


def generic_arguments(node: FrozenJsonValue) -> str:
    match node:
        case {"angle_bracketed": {"args": [_, *_] as arguments}}:
            return f"<{', '.join(map(generic_argument, arguments))}>"
        case _:
            return ""


def generic_argument(node: FrozenJsonValue) -> str:
    match node:
        case {"type": inner}:
            return rendered(inner)
        case {"const": {"expr": str(expression)}}:
            return expression
        case {"lifetime": str(lifetime)}:
            return lifetime
        case _:
            return "?"


def located(entry: PublicEntry) -> PublicSpan | None:
    span = entry.span
    if span is None or span.filename.startswith("/") or not span.begin:
        return None
    return span


def item_of(
    entry: PublicEntry,
    *,
    owner: str = "",
    variant: type[PublicItem] = OrdinaryItem,
) -> PublicItem | None:
    span = located(entry)
    if span is None:
        return None
    begin, *_ = span.begin
    end, *_ = (*span.end, begin)
    return variant(
        name=entry.name or "",
        path=PurePosixPath(span.filename),
        begin=begin,
        end=end,
        owner=owner,
    )


def field_ids(
    inner: StructInner,
) -> tuple[FrozenList[Identifier], type[Member]]:
    match inner.kind:
        case {"plain": {"fields": FrozenList(found)}}:
            return FrozenList(
                field for field in found if isinstance(field, int | str)
            ), OrdinaryMember
        case {"tuple": FrozenList(found)}:
            return FrozenList(
                field for field in found if isinstance(field, int | str)
            ), TupleMember
        case _:
            return FrozenList(inner.fields), OrdinaryMember


def field_members(
    index: ReadableMapping[str, PublicEntry],
    *,
    name: str,
    owned: StructInner,
) -> Iterator[Member]:
    found, variant = field_ids(owned)
    for field in found:
        entry = index.get(str(field))
        if entry is not None and entry.visibility == "public":
            yield variant(identifier=field, owner=name)


def members(
    index: ReadableMapping[str, PublicEntry],
    *,
    name: str,
    inner: PublicInner,
) -> Iterator[Member]:
    for owned in (inner.struct, inner.union):
        if owned is not None:
            yield from field_members(index, name=name, owned=owned)
    variants = inner.enum.variants if inner.enum is not None else ()
    yield from (
        OrdinaryMember(identifier=variant, owner=name) for variant in variants
    )
    items = inner.trait.items if inner.trait is not None else ()
    yield from (TraitMember(identifier=member, owner=name) for member in items)


def impl_members(
    index: ReadableMapping[str, PublicEntry],
    *,
    implementation: ImplBlock,
) -> Iterator[Member]:
    owner = rendered(implementation.target)
    for member in implementation.items:
        entry = index.get(str(member))
        if entry is not None and entry.visibility == "public":
            yield OrdinaryMember(identifier=member, owner=owner)


def owned_items(index: ReadableMapping[str, PublicEntry]) -> Iterator[Member]:
    for entry in index.values():
        if entry.crate_id != 0:
            continue
        inner = entry.inner
        if inner.impl is not None:
            yield from impl_members(index, implementation=inner.impl)
        elif entry.visibility == "public":
            yield from members(index, name=entry.name or "", inner=inner)


def exported(entry: PublicEntry) -> bool:
    public = entry.crate_id == 0 and entry.visibility == "public"
    return public and declares(entry.inner)


def member_item(member: Member, *, entry: PublicEntry) -> PublicItem | None:
    match member:
        case TraitMember():
            variant = TraitItem
        case TupleMember():
            variant = TupleField
        case _:
            variant = OrdinaryItem
    return item_of(entry, owner=member.owner, variant=variant)


def public_items(
    index: ReadableMapping[str, PublicEntry],
) -> FrozenList[PublicItem]:
    owned = FrozenList(owned_items(index))
    nested = FrozenOrderedSet(str(member.identifier) for member in owned)
    top = (
        item_of(entry)
        for identifier, entry in index.items()
        if identifier not in nested and exported(entry)
    )
    inner = (
        member_item(member, entry=entry)
        for member in owned
        if (entry := index.get(str(member.identifier))) is not None
    )
    return FrozenList(
        FrozenOrderedSet(item for item in (*top, *inner) if item is not None),
    )


@final
@record
class UnreadDocument:
    version: int | None


def public_wanted(
    sources: Iterable[str | None],
    *,
    records: Records,
) -> Iterator[Wanted]:
    return (
        wanted
        for source in sources
        for wanted in source_wanted(source, records=records)
    )


def source_wanted(
    source: str | None,
    *,
    records: Records,
) -> FrozenList[Wanted]:
    if source is None:
        return FrozenList()
    envelope = Wanted(schema=RUSTDOC_ENVELOPE, text=source)
    version = decoded(records, schema=RUSTDOC_ENVELOPE, source=source)
    if (
        not isinstance(version, Ok)
        or version.value.format_version not in FORMATS
    ):
        return FrozenList((envelope,))
    return FrozenList((envelope, Wanted(schema=PUBLIC_DOCUMENT, text=source)))


def read_public(
    source: str | None,
    *,
    records: Records,
) -> Result[FrozenList[PublicItem] | UnreadDocument, Malformed]:
    if source is None:
        return Ok(UnreadDocument(version=None))
    envelope = decoded(records, schema=RUSTDOC_ENVELOPE, source=source)
    if isinstance(envelope, Err):
        return Err(envelope.error)
    version = envelope.value.format_version
    if version not in FORMATS:
        return Ok(UnreadDocument(version=version))
    document = decoded(records, schema=PUBLIC_DOCUMENT, source=source)
    if isinstance(document, Err):
        return Err(document.error)
    return Ok(public_items(document.value.index))
