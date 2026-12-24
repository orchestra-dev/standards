from hashlib import sha256
from typing import Final, assert_never
lazy from collections.abc import Iterator
lazy from pathlib import PurePosixPath

from checks.base.comments import ParseStatus
from checks.base.items import ItemName
from checks.runtime.git import resolved
from std.codec import Json, JsonValue
from std.collections import FrozenList, FrozenOrderedDict
from std.result import raised
lazy from checks.plan.declaration import Context
lazy from librarian.shell.interfaces.verification import (
    PythonCleanEvidence,
    PythonCleanPlan,
)

from standards_python.rules import bool_rules
from standards_python.rules.source import rule_of
lazy from standards_python.rules.source import Finding

DESTINATION: Final = "LIBRARIAN_PAIRED_EVIDENCE"
RUNNER: Final = "LIBRARIAN_PAIRED_RUNNER_REVISION"


def row(*fields: tuple[str, JsonValue]) -> str:
    payload = FrozenOrderedDict(fields)
    return raised(Json.render(payload)) + "\n"


def raw(
    path: PurePosixPath,
    *,
    finding: Finding,
) -> FrozenOrderedDict[str, JsonValue]:
    return FrozenOrderedDict[str, JsonValue]((
        ("path", str(path)),
        ("rule", rule_of(finding)),
        (
            "item",
            finding.item.dotted()
            if isinstance(finding.item, ItemName)
            else None,
        ),
        ("line", finding.line),
        ("column", finding.column),
        ("message", finding.message),
    ))


def proof_of(
    proof: PythonCleanEvidence | None,
) -> FrozenOrderedDict[str, JsonValue] | None:
    match proof:
        case None:
            return None
        case _:
            dependencies = FrozenList(
                FrozenOrderedDict[str, str]((("key", name), ("answer", digest)))
                for name, digest in proof.imports.items()
            )
            return FrozenOrderedDict[str, JsonValue]((
                ("context_sha256", proof.snapshot),
                ("sha256", proof.content),
                ("role", proof.role),
                ("dependencies", dependencies),
            ))


def inventory_entry(
    path: PurePosixPath,
    *,
    plan: PythonCleanPlan,
) -> FrozenOrderedDict[str, str]:
    data = raised(plan.read_file(path))
    return FrozenOrderedDict((
        ("path", str(path)),
        ("sha256", sha256(data).hexdigest()),
    ))


def observations(
    context: Context,
    *,
    plan: PythonCleanPlan,
    scan: bool_rules.Scan,
    validation_seconds: float,
) -> Iterator[str]:
    inventory = FrozenList(
        inventory_entry(path, plan=plan) for path in scan.files
    )
    yield row(
        ("record", "begin"),
        ("head", resolved(context.project, revision="HEAD")),
        ("tree", raised(context.snapshot).tree),
        ("runner_revision", context.environment.get(RUNNER)),
        ("inventory", inventory),
    )
    for path, result in scan.files.items():
        match scan.reasons.get(path):
            case None:
                message = f"Missing Boolean scan decision for {path}"
                raise ValueError(message)
            case reason:
                pass
        match result:
            case bool_rules.FileScan():
                yield visit(
                    path,
                    result=result,
                    reason=reason,
                    proof=plan.recorded.get(path),
                )
            case bool_rules.Reused():
                yield reuse(path, reason=reason, plan=plan)
            case _:
                assert_never(result)
    yield row(("record", "end"), ("validation_seconds", validation_seconds))


def visit(
    path: PurePosixPath,
    *,
    result: bool_rules.FileScan,
    reason: str,
    proof: PythonCleanEvidence | None,
) -> str:
    parsed = (
        "parsed" if result.parse_status is ParseStatus.COMPLETE else "unparsed"
    )
    findings = FrozenList(
        raw(path, finding=finding) for finding in result.findings
    )
    return row(
        ("record", "visit"),
        ("path", str(path)),
        ("reason", reason),
        ("parse", parsed),
        ("findings", findings),
        ("proof", proof_of(proof)),
    )


def reuse(
    path: PurePosixPath,
    *,
    reason: str,
    plan: PythonCleanPlan,
) -> str:
    decision = plan.decisions.get(path)
    if decision is None or not decision.reuse or decision.evidence is None:
        message = f"Missing Boolean reuse evidence for {path}"
        raise ValueError(message)
    return row(
        ("record", "reuse"),
        ("path", str(path)),
        ("reason", reason),
        ("findings", ()),
        ("proof", proof_of(decision.evidence)),
    )
