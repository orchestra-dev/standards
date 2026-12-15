from enum import Enum, auto
from pathlib import Path
from typing import final
lazy from collections.abc import Iterator, Mapping

from std.collections import FrozenList, FrozenOrderedDict, grouped
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import (
    OrderedMapping,
    OrderedSequence,
    ReadableSequence,
)

lazy from standards_python.rules.failure_overlap import Candidate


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


def witness(candidate: Candidate, *, prefix: str, line: int) -> Iterator[str]:
    name = f"{prefix}_probe_{line}"
    signature = (
        f"def {name}{candidate.parameters}(value: {candidate.member}, "
        f"failure: {candidate.failure}, "
        f"is_failure: {prefix}_callable[[{prefix}_object], "
        f"{prefix}_type_is[{candidate.failure}]], /) -> None:"
    )
    # Narrow away the failure alternative, then ask whether the remainder admits it.
    for content in (
        "@staticmethod",
        signature,
        "    if not is_failure(value):",
        "        remaining = [value]",
        f"        {prefix}_reveal(remaining)",
        "        remaining.append(failure)",
    ):
        yield f"{candidate.indent}{content}"


def overlay(text: str, *, candidates: OrderedSequence[Candidate]) -> Overlay:
    prefix = "_standards_overlap"
    while prefix in text:
        prefix += "_"
    locations = grouped(candidates, by=lambda candidate: candidate.after)
    lines: list[str] = []
    probes: list[Probe] = []
    for line, original in enumerate(text.splitlines(), start=1):
        lines.append(original)
        for candidate in sorted(
            locations.get(line, ()),
            key=lambda each: len(each.indent),
            reverse=True,
        ):
            start = len(lines)
            probes.append(Probe(candidate=candidate, line=start))
            lines.extend(witness(candidate, prefix=prefix, line=start))
    lines.extend((
        f"from builtins import int as {prefix}_int, object as {prefix}_object, str as {prefix}_str",
        f"from collections.abc import Callable as {prefix}_callable",
        f"from typing import reveal_type as {prefix}_reveal",
        f"from typing_extensions import TypeIs as {prefix}_type_is",
        f"def {prefix}_control(value: {prefix}_int, wrong: {prefix}_str) -> None:",
        "    [value].append(wrong)",
    ))
    return Overlay(
        text="\n".join(lines) + "\n",
        probes=FrozenList(probes),
        control=len(lines) - 1,
    )


def overlays(
    root: Path,
    *,
    sources: OrderedMapping[str, str],
    candidates: OrderedSequence[Candidate],
) -> OrderedMapping[Path, Overlay]:
    groups = grouped(candidates, by=lambda candidate: candidate.path)
    return FrozenOrderedDict(
        (root / path, overlay(text, candidates=hits))
        for path, hits in groups.items()
        if (text := sources.get(path)) is not None
    )


def evidence(
    probe: Probe, *, diagnostics: ReadableSequence[ProbeDiagnostic]
) -> Evidence:
    code_at = FrozenOrderedDict(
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


def confirmed(
    prepared: OrderedMapping[Path, Overlay],
    *,
    reported: Mapping[Path, ReadableSequence[ProbeDiagnostic]],
) -> Result[FrozenList[Candidate], Malformed]:
    found: list[Candidate] = []
    for path, expanded in prepared.items():
        diagnostics = reported.get(path, ())
        if not any(
            row.line == expanded.control and row.code == "reportArgumentType"
            for row in diagnostics
        ):
            return Err(
                Malformed(
                    message=f"basedpyright did not validate failure overlap probes for {path}"
                )
            )
        for probe in expanded.probes:
            candidate = probe.candidate
            match evidence(probe, diagnostics=diagnostics):
                case Evidence.OVERLAP:
                    found.append(candidate)
                case Evidence.UNKNOWN:
                    return Err(
                        Malformed(
                            message=(
                                f"{candidate.path}:{candidate.line}: basedpyright could not compare "
                                f"`{candidate.failure}` to `{candidate.member}`"
                            )
                        )
                    )
                case Evidence.DISJOINT:
                    pass
    return Ok(FrozenList(found))
