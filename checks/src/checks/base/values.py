import re
from dataclasses import field
from functools import cache, reduce
from pathlib import PurePath, PurePosixPath
from typing import Final, Literal, NewType, assert_never, final
lazy from collections.abc import Iterable

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
lazy from std.collections import OrderedMapping, OrderedSequence

ScopeName = NewType("ScopeName", str)

DRIVE: Final = re.compile(r"[A-Za-z]:/")


@final
@record
class Finding:
    rule: str
    message: str
    path: PurePosixPath | None = None
    line: int | None = None


@final
@record
class Reason:
    text: str
    fix: str | None = None


@final
@record
class Passed: ...


@final
@record
class Failed:
    reason: Reason | None = None


@final
@record
class Flaky: ...


@final
@record
class Skipped:
    reason: Reason


type Status = Passed | Failed | Flaky | Skipped
type StatusName = Literal["passed", "failed", "flaky", "skipped"]


@final
@record
class Verdict:
    survivors: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict
    )
    status: Status
    findings: FrozenList[Finding] = field(default_factory=FrozenList)
    passed: FrozenList[str] = field(default_factory=FrozenList)
    owned: FrozenOrderedDict[str, FrozenList[Finding]] = field(
        default_factory=FrozenOrderedDict,
    )
    duration_by_scope: FrozenOrderedDict[ScopeName, int] = field(
        default_factory=FrozenOrderedDict,
    )
    unrun: FrozenOrderedDict[str, Reason] = field(
        default_factory=FrozenOrderedDict,
    )


def status_name(status: Status) -> StatusName:
    match status:
        case Passed():
            return "passed"
        case Failed():
            return "failed"
        case Flaky():
            return "flaky"
        case Skipped():
            return "skipped"
        case _:
            assert_never(status)


def reason_of(status: Status) -> Reason | None:
    match status:
        case Failed(reason=reason):
            return reason
        case Skipped(reason=reason):
            return reason
        case Passed() | Flaky():
            return None
        case _:
            assert_never(status)


@final
@record
class Outcome:
    survivors: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict
    )
    lines: FrozenList[str] = field(default_factory=FrozenList)
    status: int = 0
    writes: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict,
    )
    findings: FrozenList[Finding] = field(default_factory=FrozenList)


@cache
def matches(path: PurePosixPath, *, glob: str) -> bool:
    return path.full_match(glob)


def joined_path[P: PurePath](base: P, *, segments: Iterable[str]) -> P:
    def appended(path: P, segment: str) -> P:
        return path / segment

    return reduce(appended, segments, base)


def posix(raw: str) -> str:
    return raw.replace("\\", "/")


def resolve_part(parts: OrderedSequence[str], part: str) -> FrozenList[str]:
    if part == "." or (not part and parts):
        return FrozenList(parts)
    if part == ".." and parts and next(reversed(parts)) != "..":
        return FrozenList(
            parts if len(parts) == 1 and not next(iter(parts)) else parts[:-1]
        )
    return FrozenList((*parts, part))


def normalized(raw: str) -> str:
    empty = FrozenList[str]()
    return "/".join(reduce(resolve_part, posix(raw).split("/"), empty))


def absolute(raw: str, *, cwd: str) -> str:
    given = posix(raw)
    if given.startswith("/") or DRIVE.match(given):
        return given
    return f"{posix(cwd)}/{given}"


def relative(raw: str, *, cwd: str) -> str:
    return normalized(absolute(raw, cwd=cwd)).removeprefix(
        f"{normalized(cwd)}/",
    )


def summarized(
    lines: OrderedSequence[str],
    *,
    passing: str = "All checks passed",
) -> Outcome:
    summary = f"Found {len(lines)} issues" if lines else passing
    return Outcome(
        lines=FrozenList((*lines, summary)),
        status=1 if lines else 0,
    )


def listing(lines: Iterable[str]) -> Outcome:
    return Outcome(lines=FrozenList(line for line in lines if line))


def text[P](texts: OrderedMapping[P, str], *, path: P) -> str:
    return texts.get(path, "")


def reach[N: Iterable[str]](
    names: OrderedSet[str],
    *,
    edges: OrderedMapping[str, N],
) -> FrozenOrderedSet[str]:
    more = FrozenOrderedSet(
        other
        for name in names
        for other in edges.get(name, ())
        if other not in names
    )
    return (
        reach(FrozenOrderedSet((*names, *more)), edges=edges)
        if more
        else FrozenOrderedSet(names)
    )


def any_match(path: PurePosixPath, *, globs: Iterable[str]) -> bool:
    return any(matches(path, glob=glob) for glob in globs)
