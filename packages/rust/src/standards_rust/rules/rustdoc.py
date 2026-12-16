from pathlib import PurePosixPath
from typing import Final, final

from checks.base.schema import Records, Schema, Wanted, decoded
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.record import record
from std.result import Ok, Steps, do
from std.schema import Malformed

from standards_rust.rules.rust_paths import RustPath

FORMATS: Final = FrozenOrderedSet((61,))


@final
@record
class RustdocEnvelope:
    format_version: int | None = None


@final
@record
class ItemId:
    text: str


@final
@record
class Reference:
    id: ItemId
    path: RustPath


@final
@record
class TraitObject:
    traits: FrozenList[Reference]


@final
@record
class TraitBound:
    trait: Reference


@final
@record
class FunctionPointer:
    pass


type Effect = TraitObject | TraitBound | FunctionPointer


@final
@record
class SynchronousItem:
    name: str
    path: PurePosixPath
    line: int
    effects: FrozenList[Effect]


@final
@record
class AsyncItem:
    name: str
    path: PurePosixPath
    line: int
    effects: FrozenList[Effect]


type Item = SynchronousItem | AsyncItem


@final
@record
class ExplicitImplementation:
    trait: Reference | None = None
    items: FrozenList[ItemId] = FrozenList()


@final
@record
class GeneratedImplementation:
    trait: Reference | None = None
    items: FrozenList[ItemId] = FrozenList()


type Implementation = ExplicitImplementation | GeneratedImplementation


@final
@record
class DocumentedItem:
    crate_id: int
    implementation: Implementation
    item: Item


@final
@record
class RustdocDocument:
    index: FrozenOrderedDict[ItemId, DocumentedItem]
    paths: FrozenOrderedDict[ItemId, RustPath]


def foreign(
    implementation: Implementation,
    *,
    local: OrderedSet[ItemId],
) -> bool:
    trait = implementation.trait
    return isinstance(implementation, GeneratedImplementation) or (
        trait is not None and trait.id not in local
    )


def foreign_methods(
    index: OrderedMapping[ItemId, DocumentedItem],
) -> OrderedSet[ItemId]:
    local = FrozenOrderedSet(
        identifier for identifier, item in index.items() if item.crate_id == 0
    )
    return FrozenOrderedSet(
        member
        for identifier, item in index.items()
        if identifier in local and foreign(item.implementation, local=local)
        for member in item.implementation.items
    )


@final
@record
class Crate:
    items: FrozenList[Item]
    paths: FrozenOrderedDict[ItemId, RustPath]

    def trait_name(self, trait: Reference) -> str:
        return str(self.paths.get(trait.id) or trait.path)


@final
@record
class UnsupportedFormat:
    version: int | None


RUSTDOC_ENVELOPE: Final[Schema[RustdocEnvelope]] = Schema(
    name="RustdocEnvelope",
)
RUSTDOC_DOCUMENT: Final[Schema[RustdocDocument]] = Schema(
    name="RustdocDocument",
)


def crate_wanted(source: str | None, *, records: Records) -> FrozenList[Wanted]:
    if source is None:
        return FrozenList()
    envelope = Wanted(schema=RUSTDOC_ENVELOPE, text=source)
    match decoded(records, schema=RUSTDOC_ENVELOPE, source=source):
        case Ok(found) if found.format_version in FORMATS:
            return FrozenList((
                envelope,
                Wanted(schema=RUSTDOC_DOCUMENT, text=source),
            ))
        case _:
            return FrozenList((envelope,))


def own_item(item: DocumentedItem) -> bool:
    return item.crate_id == 0 and not isinstance(
        item.implementation, GeneratedImplementation
    )


@do
def read_crate(
    source: str | None,
    *,
    records: Records,
) -> Steps[Crate | UnsupportedFormat, Malformed]:
    if source is None:
        return UnsupportedFormat(version=None)
    envelope = yield from decoded(
        records, schema=RUSTDOC_ENVELOPE, source=source
    )
    version = envelope.format_version
    if version not in FORMATS:
        return UnsupportedFormat(version=version)
    document = yield from decoded(
        records, schema=RUSTDOC_DOCUMENT, source=source
    )
    excluded = foreign_methods(document.index)
    return Crate(
        items=FrozenList(
            entry.item
            for identifier, entry in document.index.items()
            if identifier not in excluded and own_item(entry)
        ),
        paths=document.paths,
    )
