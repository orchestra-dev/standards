from pathlib import PurePosixPath
from typing import Final, NamedTuple, final
lazy from collections.abc import Iterable, Iterator

import checks.base.stale
from checks.base import values
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, Topic
from checks.base.items import UNNAMED
from checks.base.stale import reported, stale_exceptions
from checks.base.values import Outcome
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.record import record
from std.result import Steps, collected, do
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records, Wanted
lazy from std.collections import OrderedSequence

from standards_rust.rules.cargo import CargoMetadata, is_library
from standards_rust.rules.catalog import API
from standards_rust.rules.rustdoc import (
    AsyncItem,
    Crate,
    FunctionPointer,
    Item,
    TraitObject,
    UnsupportedFormat,
    crate_wanted,
    read_crate,
)
from standards_rust.rules.verdicts import RunCompletion

ALLOWED: Final = FrozenOrderedSet(
    "core::borrow::Borrow",
    "core::clone::Clone",
    "core::cmp::Eq",
    "core::cmp::Ord",
    "core::cmp::PartialEq",
    "core::cmp::PartialOrd",
    "core::convert::AsRef",
    "core::convert::From",
    "core::convert::Into",
    "core::convert::TryFrom",
    "core::convert::TryInto",
    "core::default::Default",
    "core::fmt::Debug",
    "core::fmt::Display",
    "core::hash::Hash",
    "core::marker::Copy",
    "core::marker::Send",
    "core::marker::Sized",
    "core::marker::Sync",
)
ONLY_DATA: Final = (
    "; fix: take the plain values it would give, and keep the trait, closure"
    " or future in the shell, or, if it can't apply, an `api` exception with"
    " its reason"
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(API): Guided(
        note=(
            "take and return plain data in a core library's public API, with"
            " only the standard traits for comparing, converting, formatting"
            " and hashing as bounds, and keep traits, closures and futures in"
            " the shell. For a pure operation a reviewed `receiver-owned-trait`"
            " exception names the receiving crate, the production implementation"
            " in another crate and the dependency it keeps out"
        ),
        topic=Topic.TYPES,
        reach=Reach.CORE,
    ),
})


class FindingOrder(NamedTuple):
    path: PurePosixPath
    line: int
    message: str


@final
@record
class Finding:
    path: PurePosixPath
    line: int
    message: str = ""
    rule: str = ""

    def sort_key(self) -> FindingOrder:
        return FindingOrder(
            path=self.path, line=self.line, message=self.message
        )

    def reported(self, check: str) -> values.Finding:
        return values.Finding(
            rule=self.rule or check,
            message=self.message,
            path=PurePosixPath(self.path.as_posix()),
            line=self.line,
        )


def problems(item: Item, *, crate: Crate) -> Iterator[str]:
    match item:
        case AsyncItem():
            yield "is async"
        case _:
            pass
    for effect in item.effects:
        match effect:
            case TraitObject(traits=traits):
                names = ", ".join(map(crate.trait_name, traits))
                yield f"takes a trait object `dyn {names}`"
            case FunctionPointer():
                yield "takes a function pointer"
            case _:
                name = crate.trait_name(effect.trait)
                if name not in ALLOWED:
                    yield f"is bounded by `{name}`"


def crate_findings(crate: Crate | UnsupportedFormat) -> Iterator[Finding]:
    match crate:
        case UnsupportedFormat():
            version = crate.version
            message = (
                f"rustdoc JSON format {version} is untested; fix: check"
                f" rustdoc.py against it and add {version} to FORMATS"
            )
            yield Finding(
                path=PurePosixPath("rustdoc.py"), line=0, message=message
            )
            return
        case _:
            for item in crate.items:
                for message in FrozenOrderedSet.of(problems(item, crate=crate)):
                    yield Finding(
                        path=item.path,
                        line=item.line,
                        message=f"`{item.name}` {message}{ONLY_DATA}",
                        rule=API,
                    )


def documents(
    metadata: CargoMetadata,
    *,
    packages: Iterable[str],
) -> OrderedSequence[PurePosixPath]:
    if metadata.target_directory is None:
        return FrozenList()
    folder = metadata.target_directory / "doc"
    selected = FrozenOrderedSet.of(packages)
    targets = (
        target
        for package in metadata.packages
        if package.name in selected
        for target in package.targets
    )
    return FrozenList.of(
        folder / f"{target.name.replace('-', '_')}.json"
        for target in targets
        if target.name is not None and is_library(target)
    )


def wanted(
    documented: Iterable[str | None],
    *,
    records: Records,
) -> Iterator[Wanted]:
    return (
        found
        for document in documented
        for found in crate_wanted(document, records=records)
    )


@do
def run(
    documented: Iterable[str | None],
    *,
    exceptions: Exceptions,
    records: Records,
    completed: RunCompletion,
) -> Steps[Outcome, Malformed]:
    read = yield from collected(
        read_crate(document, records=records) for document in documented
    )
    crates = read
    findings = FrozenOrderedSet.of(
        finding for crate in crates for finding in crate_findings(crate)
    )
    stale = (
        stale_exceptions(
            exceptions.entries,
            found=FrozenList.of(
                checks.base.stale.Finding(
                    path=finding.path,
                    rule=finding.rule,
                    item=UNNAMED,
                )
                for finding in findings
            ),
            rule=API,
        )
        if completed is RunCompletion.COMPLETE
        and crates
        and all(isinstance(crate, Crate) for crate in crates)
        else FrozenList()
    )
    return reported(
        FrozenList.of(
            finding.reported(API)
            for finding in sorted(
                findings,
                key=Finding.sort_key,
            )
            if not exceptions.covers(
                finding.rule,
                path=finding.path,
                item=UNNAMED,
            )
        ),
        stale=stale,
    )
