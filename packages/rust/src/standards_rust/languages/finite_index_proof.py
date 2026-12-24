from hashlib import sha256
from itertools import starmap
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Final, NamedTuple, Never

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
    grouped,
)
from std.effect import Steps, collected, do
from std.files import file_stat, read, resolved_path

from standards_rust.rules.resolved import Diagnostic, Report, Site, Target

INDEX: Final = "construct-expr-index"
PROOF: Final = "finite-native-index-proof"
MAX_DIGITS: Final = 20
type Digests = OrderedMapping[PurePosixPath, str]


class Coverage(NamedTuple):
    target: Target
    platform: str
    files: OrderedSet[PurePosixPath]
    candidates: OrderedMapping[Site, FrozenList[Diagnostic]]


def location(entry: Diagnostic) -> Site:
    return entry.site


def covered(report: Report) -> Coverage:
    candidates = grouped(
        (entry for entry in report.findings if entry.rule in {INDEX, PROOF}),
        by=location,
    )
    return Coverage(
        target=report.target,
        platform=report.platform,
        files=FrozenOrderedSet((*report.files, report.target.source)),
        candidates=candidates,
    )


def claim(profile: Coverage, site: Site) -> Diagnostic | None:
    if site.path not in profile.files:
        return None
    rows = profile.candidates.get(site, FrozenList())
    fallback = FrozenList(row for row in rows if row.rule == INDEX)
    positive = FrozenList(row for row in rows if row.rule == PROOF)
    match (fallback, positive):
        case ([checked], [proof]) if (
            proof.owner and proof.owner == checked.owner
        ):
            return proof
        case _:
            return None


def decimal(text: str) -> bool:
    return 1 <= len(text) <= MAX_DIGITS and text.isascii() and text.isdecimal()


def admitted(message: str, *, digest: str) -> bool:
    match message.split("|"):
        case [stamp, producer, access, largest, width] if (
            stamp == digest and decimal(largest) and decimal(width)
        ):
            limit = int(largest)
            extent = int(width)
        case _:
            return False
    match (producer, access):
        case ("map" | "find" | "loop", "scalar"):
            return limit < extent <= 2**64 - 1
        case ("loop", "prefix"):
            return limit <= extent <= 2**64 - 1
        case _:
            return False


def unanimous(
    site: Site,
    *,
    profiles: OrderedSequence[Coverage],
    digest: str,
) -> bool:
    owning = FrozenList(
        profile
        for profile in profiles
        if site.path in profile.files or site in profile.candidates
    )
    distinct = FrozenOrderedSet(
        (profile.target, profile.platform) for profile in owning
    )
    if len(distinct) != len(owning):
        return False
    claims = FrozenOrderedSet(claim(profile, site) for profile in owning)
    match FrozenList(claims):
        case [Diagnostic(message=message)]:
            return admitted(message, digest=digest)
        case _:
            return False


def confirmed(
    reports: OrderedSequence[Report],
    *,
    digests: Digests,
) -> OrderedSet[Site]:
    if not digests:
        return FrozenOrderedSet()
    sites = FrozenOrderedSet(
        row.site
        for report in reports
        for row in report.findings
        if row.rule == PROOF and row.site.path in digests
    )
    profiles = FrozenList(map(covered, reports))
    return FrozenOrderedSet(
        site
        for site in sites
        if (digest := digests.get(site.path)) is not None
        and unanimous(site, profiles=profiles, digest=digest)
    )


@do
def current_digest(path: Path) -> Steps[str | None, OSError]:
    canonical = yield from (path >> resolved_path)
    if canonical != path:
        return None
    metadata = yield from (path >> file_stat(follow_symlinks=False))
    if not S_ISREG(metadata.st_mode):
        return None
    content = yield from (path >> read(bytes))
    return "sha256=" + sha256(content).hexdigest()


@do
def unchanged(
    path: PurePosixPath,
    text: str,
) -> Steps[tuple[PurePosixPath, str | None], Never]:
    expected = "sha256=" + sha256(text.encode()).hexdigest()
    actual = yield from current_digest(Path(path)).merged()
    return path, expected if actual == expected else None


@do
def current(
    sources: OrderedMapping[PurePosixPath, str],
) -> Steps[Digests, Never]:
    checks = starmap(unchanged, sources.items())
    checked = yield from collected(checks, at_once=1)
    return FrozenOrderedDict(
        (path, digest) for path, digest in checked if digest is not None
    )
