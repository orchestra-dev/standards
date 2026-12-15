from pathlib import PurePosixPath
from typing import Final, final

from checks.base.schema import Records, Schema, Wanted, decoded
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    Membership,
    OrderedSet,
    ReadableMapping,
)
from std.record import record
from std.result import Err, Ok, Result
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
    local: Membership[ItemId],
) -> bool:
    trait = implementation.trait
    return isinstance(implementation, GeneratedImplementation) or (
        trait is not None and trait.id not in local
    )


def foreign_methods(
    index: ReadableMapping[ItemId, DocumentedItem],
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
    version = decoded(records, schema=RUSTDOC_ENVELOPE, source=source)
    if (
        not isinstance(version, Ok)
        or version.value.format_version not in FORMATS
    ):
        return FrozenList((envelope,))
    return FrozenList((envelope, Wanted(schema=RUSTDOC_DOCUMENT, text=source)))


def own_item(item: DocumentedItem) -> bool:
    return item.crate_id == 0 and not isinstance(
        item.implementation, GeneratedImplementation
    )


def read_crate(
    source: str | None,
    *,
    records: Records,
) -> Result[Crate | UnsupportedFormat, Malformed]:
    if source is None:
        return Ok(UnsupportedFormat(version=None))
    envelope = decoded(records, schema=RUSTDOC_ENVELOPE, source=source)
    if isinstance(envelope, Err):
        return Err(envelope.error)
    version = envelope.value.format_version
    if version not in FORMATS:
        return Ok(UnsupportedFormat(version=version))
    document = decoded(records, schema=RUSTDOC_DOCUMENT, source=source)
    if isinstance(document, Err):
        return Err(document.error)
    excluded = foreign_methods(document.value.index)
    return Ok(
        Crate(
            items=FrozenList(
                entry.item
                for identifier, entry in document.value.index.items()
                if identifier not in excluded and own_item(entry)
            ),
            paths=document.value.paths,
        ),
    )
