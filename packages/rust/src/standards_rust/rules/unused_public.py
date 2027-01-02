from enum import Enum
from pathlib import PurePosixPath
from typing import Final, NamedTuple, final
lazy from collections.abc import Iterable, Iterator

import checks.base.stale
from checks.base import values
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from checks.base.stale import reported, stale_exceptions
from checks.base.values import (
    Failed,
    Outcome,
    Passed,
    Reason,
    Skipped,
    Verdict,
    text,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import amend, record, to
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from std.collections import OrderedSequence

from standards_rust.rules import scip
from standards_rust.rules.catalog import UNUSED_PUBLIC
from standards_rust.rules.public_items import (
    PublicItem,
    TraitItem,
    TupleField,
    UnreadDocument,
)
from standards_rust.rules.scip import Document, Occurrence, Symbol, base
from standards_rust.rules.verdicts import RunCompletion

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(UNUSED_PUBLIC): Guided(
        note=(
            "make an item `pub` only when code outside its crate, other than"
            " tests, uses it, and narrow the rest to `pub(crate)` or less"
        ),
        topic=Topic.MODULES,
    ),
})
TEST_FOLDERS: Final = FrozenOrderedSet("tests", "benches")
NOT_STARTED: Final = 127
UNKNOWN_BINARY: Final = "Unknown binary 'rust-analyzer'"
NO_CARGO: Final = Verdict(
    status=Skipped(
        reason=Reason(text="cargo not installed", fix="install cargo"),
    ),
)
NO_ANALYZER: Final = Verdict(
    status=Skipped(
        reason=Reason(
            text="rust-analyzer not installed",
            fix="rustup component add rust-analyzer",
        ),
    ),
)
NO_LIBRARIES: Final = Verdict(status=Passed())
UNINDEXED: Final = Verdict(
    status=Failed(
        reason=Reason(
            text=(
                "rust-analyzer could not index the workspace, or rustdoc could not"
                " document a library; see the log"
            ),
        ),
    ),
)


class Use(Enum):
    OUTSIDE = "outside"
    INSIDE = "inside"
    NONE = "none"
    UNKNOWN = "unknown"


@final
@record
class Library:
    package: str
    root: str
    items: FrozenOrderedSet[PublicItem] | UnreadDocument


class ReferenceOrigin(Enum):
    TEST = "test"
    PRODUCT = "product"


@final
@record
class Reference:
    package: str
    path: PurePosixPath
    origin: ReferenceOrigin
    occurrence: Occurrence

    @property
    def is_use(self) -> bool:
        occurrence = self.occurrence
        return not (
            self.origin is ReferenceOrigin.TEST
            or occurrence.defines
            or occurrence.imports
        )


type Grouped[K, V] = FrozenOrderedDict[K, FrozenOrderedSet[V]]
type NamedSymbol = tuple[str, Symbol]


def compact(text: str) -> str:
    return "".join(text.split())


def in_tests(path: PurePosixPath, *, root: str) -> bool:
    inner = path.relative_to(root)
    folders = FrozenOrderedSet.of(inner.parent.parts)
    return bool(TEST_FOLDERS & folders)


def package_of(
    roots: OrderedMapping[str, str],
    *,
    path: PurePosixPath,
) -> tuple[str, str]:
    return max(
        (
            (root, package)
            for package, root in roots.items()
            if path.is_relative_to(root)
        ),
        default=("", path.as_posix()),
    )


def keyed_groups[K, V](
    pairs: OrderedSequence[tuple[K, V]],
) -> Iterator[tuple[K, FrozenList[V]]]:
    keys = FrozenOrderedSet.of(key for key, _ in pairs)
    return (
        (key, FrozenList.of(value for found, value in pairs if found == key))
        for key in keys
    )


def grouped[K, V](pairs: OrderedSequence[tuple[K, V]]) -> Grouped[K, V]:
    return FrozenOrderedDict.of_pairs(
        (key, FrozenOrderedSet.of(values))
        for key, values in keyed_groups(pairs)
    )


@final
@record
class Workspace:
    texts: FrozenOrderedDict[PurePosixPath, str]
    symbols: FrozenOrderedDict[str, Symbol]
    references: FrozenOrderedDict[str, FrozenList[Reference]]
    definitions: Grouped[tuple[PurePosixPath, int], NamedSymbol]
    named: Grouped[str, NamedSymbol]
    implementers: Grouped[str, str]

    def uses(self, name: str) -> Iterator[Reference]:
        return (
            reference
            for reference in self.references.get(name, ())
            if reference.is_use
        )

    def in_package(self, name: str, *, package: str) -> Iterator[NamedSymbol]:
        return (
            (symbol, found)
            for symbol, found in self.named.get(name, ())
            if found.package == package
        )

    def called(self, reference: Reference, *, found: Symbol) -> bool:
        lines = text(self.texts, path=reference.path).splitlines()
        at = reference.occurrence.line
        start = reference.occurrence.column + len(found.name)
        return any(
            line[start:].lstrip().startswith("(") for line in lines[at : at + 1]
        )

    def constructions(
        self,
        name: str,
        *,
        found: Symbol,
    ) -> Iterator[Reference]:
        return (
            reference
            for reference in self.uses(name)
            if self.called(reference, found=found)
        )


def document_references(
    document: Document,
    *,
    roots: OrderedMapping[str, str],
) -> Iterator[tuple[str, Reference]]:
    root, package = package_of(roots, path=document.path)
    origin = (
        ReferenceOrigin.TEST
        if in_tests(document.path, root=root)
        else ReferenceOrigin.PRODUCT
    )
    for occurrence in document.occurrences:
        yield (
            occurrence.symbol,
            Reference(
                package=package,
                path=document.path,
                origin=origin,
                occurrence=occurrence,
            ),
        )


def listed_references(
    documents: Iterable[Document],
    *,
    roots: OrderedMapping[str, str],
) -> FrozenOrderedDict[str, FrozenList[Reference]]:
    references = FrozenList.of(
        pair
        for document in documents
        for pair in document_references(document, roots=roots)
    )
    return FrozenOrderedDict.of_pairs(keyed_groups(references))


def implementing_packages[R: OrderedSequence[Reference]](
    symbols: OrderedMapping[str, Symbol],
    *,
    references: OrderedMapping[str, R],
) -> Grouped[str, str]:
    traits = (
        (name, implementation.trait)
        for name, found in symbols.items()
        if (implementation := found.implementation) is not None
    )
    return grouped(
        FrozenList.of(
            (base(trait), reference.package)
            for name, trait in traits
            if trait
            for reference in references.get(name, ())
            if reference.occurrence.defines
        ),
    )


def workspace(
    documents: OrderedSequence[Document],
    *,
    roots: OrderedMapping[str, str],
    texts: OrderedMapping[PurePosixPath, str],
) -> Workspace:
    symbols = FrozenOrderedDict.of_pairs(
        (occurrence.symbol, found)
        for document in documents
        for occurrence in document.occurrences
        if (found := scip.symbol(occurrence.symbol)) is not None
    )
    references = listed_references(documents, roots=roots)
    definitions = grouped(
        FrozenList.of(
            ((document.path, occurrence.line), (occurrence.symbol, symbol))
            for document in documents
            for occurrence in document.occurrences
            if occurrence.defines
            and (symbol := symbols.get(occurrence.symbol)) is not None
        ),
    )
    return Workspace(
        texts=FrozenOrderedDict.of_pairs(texts.items()),
        symbols=symbols,
        references=references,
        definitions=definitions,
        named=grouped(
            FrozenList.of(
                (found.name, (name, found)) for name, found in symbols.items()
            ),
        ),
        implementers=implementing_packages(symbols, references=references),
    )


def owner_matches(item: PublicItem, *, found: Symbol) -> bool:
    implementation = found.implementation
    if implementation is None:
        return not item.owner or found.owner == item.owner
    match item:
        case TraitItem():
            return False
        case _:
            pass
    if implementation.trait:
        return False
    if "<" in item.owner:
        return compact(implementation.target) == compact(item.owner)
    return base(implementation.target) == item.owner


def defined(space: Workspace, *, item: PublicItem) -> FrozenList[str]:
    found = FrozenOrderedSet.of(
        name
        for line in range(item.begin - 1, item.end)
        for name, found in space.definitions.get((item.path, line), ())
        if found.name == item.name and owner_matches(item, found=found)
    )
    return FrozenList.of(found)[:1]


def expanded(
    space: Workspace,
    *,
    item: PublicItem,
    package: str,
) -> OrderedSequence[str]:
    return FrozenList.of(
        name
        for name, found in space.in_package(item.name, package=package)
        if found.last.suffix not in {"/", "["}
        and owner_matches(item, found=found)
    )


def implemented(space: Workspace, *, item: PublicItem) -> Iterator[str]:
    return (
        name
        for name, found in space.named.get(item.name, ())
        if (implementation := found.implementation) is not None
        and base(implementation.trait) == item.owner
    )


def implemented_elsewhere(
    space: Workspace,
    *,
    item: PublicItem,
    package: str,
) -> bool:
    return any(
        found != package for found in space.implementers.get(item.owner, ())
    )


def owner_symbols(
    space: Workspace,
    *,
    item: PublicItem,
    package: str,
) -> Iterator[NamedSymbol]:
    return (
        (name, found)
        for name, found in space.in_package(item.owner, package=package)
        if found.implementation is None and found.last.suffix == "#"
    )


def item_references(
    space: Workspace,
    *,
    item: PublicItem,
    symbols: Iterable[str],
) -> Iterator[Reference]:
    through_impls = (
        implemented(space, item=item) if isinstance(item, TraitItem) else ()
    )
    return (
        reference
        for name in (*symbols, *through_impls)
        for reference in space.uses(name)
    )


def tuple_references(
    space: Workspace,
    *,
    item: PublicItem,
    package: str,
) -> Iterator[Reference]:
    owners = (
        owner_symbols(space, item=item, package=package)
        if isinstance(item, TupleField)
        else ()
    )
    return (
        reference
        for name, found in owners
        for reference in space.constructions(name, found=found)
    )


def symbols_of(
    space: Workspace,
    *,
    item: PublicItem,
    package: str,
) -> OrderedSequence[str] | None:
    found = defined(space, item=item) or expanded(
        space,
        item=item,
        package=package,
    )
    return found if len(found) <= 1 else None


def use_of(space: Workspace, *, item: PublicItem, package: str) -> Use:
    symbols = symbols_of(space, item=item, package=package)
    if symbols is None:
        return Use.UNKNOWN
    found = (
        *item_references(space, item=item, symbols=symbols),
        *tuple_references(space, item=item, package=package),
    )
    elsewhere = isinstance(item, TraitItem) and implemented_elsewhere(
        space,
        item=item,
        package=package,
    )
    if elsewhere or any(reference.package != package for reference in found):
        return Use.OUTSIDE
    return Use.INSIDE if found else Use.NONE


def qualified(item: PublicItem) -> str:
    return f"{base(item.owner)}::{item.name}" if item.owner else item.name


def rule_of(item: PublicItem) -> str:
    return f"{UNUSED_PUBLIC}:{qualified(item)}"


def message(item: PublicItem, *, use: Use, package: str) -> str:
    name = f"`{qualified(item)}`"
    exception = f"an `{rule_of(item)}` exception with its reason"
    match use:
        case Use.INSIDE:
            return (
                f"{name} is public but used only inside `{package}`; fix:"
                f" narrow it to `pub(crate)` or less, or, if it stays"
                f" public on purpose, {exception}"
            )
        case Use.UNKNOWN:
            return (
                f"{name} is written inside a macro body that several types"
                f" expand, so its uses are unknown; fix: define it outside"
                f" the macro, or {exception}"
            )
        case _:
            return (
                f"{name} is public but no code outside tests uses it; fix:"
                f" delete it or narrow its visibility, or, if only code a"
                f" derive generates or a serde string attribute reads it,"
                f" {exception}"
            )


class FindingOrder(NamedTuple):
    path: PurePosixPath
    line: int
    rule: str


@final
@record
class Finding:
    path: PurePosixPath
    line: int
    message: str
    rule: str

    def reported(self) -> values.Finding:
        return values.Finding(
            rule=self.rule,
            message=self.message,
            path=PurePosixPath(self.path.as_posix()),
            line=self.line,
        )


def unread(library: Library, *, version: int | None) -> Finding:
    text = (
        f"rustdoc JSON format {version} for `{library.package}` is"
        f" untested; fix: check public_items.py against it and add"
        f" {version} to FORMATS"
    )
    return Finding(
        path=PurePosixPath(library.root),
        line=0,
        message=text,
        rule=UNUSED_PUBLIC,
    )


def library_findings(
    space: Workspace,
    *,
    library: Library,
) -> Iterator[Finding]:
    match library.items:
        case UnreadDocument():
            yield unread(library, version=library.items.version)
            return
        case _:
            for item in library.items:
                use = use_of(space, item=item, package=library.package)
                if use is not Use.OUTSIDE:
                    yield Finding(
                        path=item.path,
                        line=item.begin,
                        message=message(item, use=use, package=library.package),
                        rule=rule_of(item),
                    )


def findings(
    space: Workspace,
    *,
    libraries: Iterable[Library],
) -> FrozenList[Finding]:
    def sort_key(found: Finding) -> FindingOrder:
        return FindingOrder(path=found.path, line=found.line, rule=found.rule)

    reported = FrozenOrderedSet.of(
        finding
        for library in libraries
        for finding in library_findings(space, library=library)
    )
    return FrozenList.of(
        sorted(
            reported,
            key=sort_key,
        ),
    )


def run(
    space: Workspace,
    *,
    libraries: Iterable[Library],
    exceptions: Exceptions,
    completed: RunCompletion,
) -> Outcome:
    found = findings(space, libraries=libraries)
    stale = (
        stale_exceptions(
            FrozenList.of(
                entry
                for entry in exceptions.entries
                if entry.rule.startswith(f"{UNUSED_PUBLIC}:")
            ),
            found=FrozenList.of(
                checks.base.stale.Finding(
                    path=finding.path,
                    rule=finding.rule,
                    item=UNNAMED,
                )
                for finding in found
            ),
        )
        if completed is RunCompletion.COMPLETE
        else FrozenList()
    )
    return reported(
        FrozenList.of(
            finding.reported()
            for finding in found
            if not exceptions.covers(
                finding.rule,
                path=finding.path,
                item=UNNAMED,
            )
        ),
        stale=stale,
    )


def rooted_libraries(
    found: OrderedSequence[
        tuple[str, FrozenOrderedSet[PublicItem] | UnreadDocument]
    ],
    *,
    roots: OrderedMapping[str, str],
) -> Result[FrozenList[Library], Malformed]:
    if unrooted := FrozenList.of(
        name for name, _ in found if name not in roots
    ):
        return Err(
            Malformed(
                message=f"cargo metadata gives no source root for {', '.join(unrooted)}",
            ),
        )
    return Ok(
        FrozenList.of(
            Library(package=name, root=root, items=items)
            for name, items in found
            if (root := roots.get(name)) is not None
        ),
    )


def stopped(
    statuses: OrderedMapping[str, int],
    *,
    indexed: int,
    log: str,
) -> Verdict | None:
    if not statuses:
        return NO_LIBRARIES
    if NOT_STARTED in statuses.values():
        return NO_CARGO
    if indexed == NOT_STARTED or (indexed and UNKNOWN_BINARY in log):
        return NO_ANALYZER
    if indexed or all(statuses.values()):
        return UNINDEXED
    return None


def settled(checked: Verdict, *, statuses: OrderedMapping[str, int]) -> Verdict:
    if any(statuses.values()):
        return amend(UNINDEXED, to(Verdict, findings=checked.findings))
    return checked
