from enum import Enum, auto
from itertools import chain
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict
from std.consumers import grouped
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules.failure_overlap import Candidate, candidate_path


@final
@record
class ProbeDiagnostic:
    line: int
    code: str
    message: str


@final
@record
class Probe:
    candidate: Candidate
    line: int


@final
@record
class Overlay:
    text: str
    probes: FrozenList[Probe]
    control: int


class Evidence(Enum):
    OVERLAP = auto()
    DISJOINT = auto()
    UNKNOWN = auto()


def witness(candidate: Candidate, *, prefix: str, name: str) -> Iterator[str]:
    signature = (
        f"def {name}{candidate.parameters}(value: {candidate.member}, "
        f"failure: {candidate.failure}, "
        f"is_failure: {prefix}_callable[[{prefix}_object], "
        f"{prefix}_type_is[{candidate.failure}]], /) -> None:"
    )
    for content in (
        "@staticmethod",
        signature,
        "    if not is_failure(value):",
        "        remaining = [value]",
        f"        {prefix}_reveal(remaining)",
        "        remaining.append(failure)",
    ):
        yield f"{candidate.indent}{content}"


def prefix_for(text: str) -> str:
    stem = "_standards_overlap_"
    return next(
        prefix
        for index in range(text.count(stem) + 1)
        if (prefix := f"{stem}{index}_") not in text
    )


def after(candidate: Candidate) -> int:
    return candidate.after


def depth(candidate: Candidate) -> int:
    return len(candidate.indent)


def rewritten(
    text: str,
    *,
    prefix: str,
    candidates: OrderedSequence[Candidate],
) -> Iterator[tuple[str, Candidate | None]]:
    locations = candidates ^ grouped(by=after)
    for line, original in enumerate(text.splitlines(), start=1):
        yield original, None
        choices = sorted(locations.get(line, ()), key=depth, reverse=True)
        for index, candidate in enumerate(choices):
            name = f"{prefix}_probe_{line}_{index}"
            for offset, generated in enumerate(
                witness(candidate, prefix=prefix, name=name)
            ):
                yield generated, candidate if offset == 0 else None


def control_lines(prefix: str) -> OrderedSequence[str]:
    return FrozenList(
        f"from builtins import int as {prefix}_int, object as {prefix}_object, str as {prefix}_str",
        f"from collections.abc import Callable as {prefix}_callable",
        f"from typing import reveal_type as {prefix}_reveal",
        f"from typing_extensions import TypeIs as {prefix}_type_is",
        f"def {prefix}_control(value: {prefix}_int, wrong: {prefix}_str) -> None:",
        "    [value].append(wrong)",
    )


def overlay(text: str, *, candidates: OrderedSequence[Candidate]) -> Overlay:
    prefix = prefix_for(text)
    expanded = FrozenList.of(
        rewritten(text, prefix=prefix, candidates=candidates)
    )
    tail = control_lines(prefix)
    return Overlay(
        text="\n".join(chain((line for line, _ in expanded), tail)) + "\n",
        probes=FrozenList.of(
            Probe(candidate=candidate, line=index)
            for index, (_, candidate) in enumerate(expanded)
            if candidate is not None
        ),
        control=len(expanded) + len(tail) - 1,
    )


def overlays(
    *,
    sources: OrderedMapping[PurePosixPath, str],
    candidates: OrderedSequence[Candidate],
) -> OrderedMapping[PurePosixPath, Overlay]:
    groups = candidates ^ grouped(by=candidate_path)
    return FrozenOrderedDict.of_pairs(
        (path, overlay(text, candidates=hits))
        for path, hits in groups.items()
        if (text := sources.get(path)) is not None
    )


def evidence(
    probe: Probe,
    *,
    diagnostics: Iterable[ProbeDiagnostic],
) -> Evidence:
    code_at = FrozenOrderedDict.of_pairs(
        ((row.line, row.code), row.message)
        for row in diagnostics
        if probe.line <= row.line <= probe.line + 5
    )
    if any(
        code.startswith("reportUnknown")
        or code
        in {
            "reportUndefinedVariable",
            "reportUnboundVariable",
            "reportPossiblyUnboundVariable",
            "reportInvalidTypeForm",
            "reportMissingImports",
        }
        for _, code in code_at
    ):
        return Evidence.UNKNOWN
    if (probe.line + 3, "reportUnreachable") in code_at:
        return Evidence.DISJOINT
    if not code_at.get((probe.line + 4, ""), "").startswith(
        'Type of "remaining"'
    ):
        return Evidence.UNKNOWN
    return (
        Evidence.DISJOINT
        if (probe.line + 5, "reportArgumentType") in code_at
        else Evidence.OVERLAP
    )


def file_results(
    path: PurePosixPath,
    *,
    expanded: Overlay,
    diagnostics: OrderedSequence[ProbeDiagnostic],
) -> Iterator[Result[Candidate, Malformed]]:
    if not any(
        row.line == expanded.control and row.code == "reportArgumentType"
        for row in diagnostics
    ):
        yield Err(
            Malformed(
                message=f"basedpyright did not validate failure overlap probes for {path}"
            )
        )
        return
    for probe in expanded.probes:
        candidate = probe.candidate
        match evidence(probe, diagnostics=diagnostics):
            case Evidence.OVERLAP:
                yield Ok(candidate)
            case Evidence.UNKNOWN:
                yield Err(
                    Malformed(
                        message=(
                            f"{candidate.path}:{candidate.line}: basedpyright could not compare "
                            f"`{candidate.failure}` to `{candidate.member}`"
                        )
                    )
                )
                return
            case _:
                pass


def confirmed(
    prepared: OrderedMapping[PurePosixPath, Overlay],
    *,
    reported: OrderedMapping[PurePosixPath, OrderedSequence[ProbeDiagnostic]],
) -> Result[FrozenList[Candidate], Malformed]:
    empty = FrozenList[ProbeDiagnostic]()
    return collected(
        result
        for path, expanded in prepared.items()
        for result in file_results(
            path,
            expanded=expanded,
            diagnostics=reported.get(path, empty),
        )
    )
