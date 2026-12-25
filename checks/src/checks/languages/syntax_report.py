from typing import Literal, TypedDict, final
lazy from pathlib import PurePosixPath

from librarian.core.process_inputs import CallOutcome
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record, stateful
from std.result import Err, Ok, Steps, collected, do
from std.schema import Malformed
lazy from std.collections import OrderedSet

from checks.base.imports import parsed_module
from checks.languages.judging import utf8
from checks.runtime.payloads import AstGrepRecord

type Language = Literal["Python", "Rust", "TypeScript", "Tsx", "JavaScript"]


class Source(TypedDict, closed=True):
    path: str
    text: str


@final
@record
class Request:
    language: Language
    argument: bytes


class Report(TypedDict, closed=True):
    path: str
    language: Language
    rules: FrozenList[str]
    applied: FrozenList[str]
    syntax: Literal["parsed", "lazyimports", "recovered"]
    findings: FrozenList[AstGrepRecord]


def covers(
    report: Report,
    *,
    path: PurePosixPath,
    language: Language,
    rules: OrderedSet[str],
) -> bool:
    registered = FrozenOrderedSet(report.get("rules"))
    applied = FrozenOrderedSet(report.get("applied"))
    return (
        report.get("path") == path.as_posix()
        and report.get("language") == language
        and len(registered) == len(report.get("rules"))
        and registered == rules
        and len(applied) == len(report.get("applied"))
        and not (applied - registered)
        and all(
            finding.get("file") == report.get("path")
            and finding.get("ruleId") in applied
            for finding in report.get("findings")
        )
    )


def outcome(report: Report, *, request: Request) -> CallOutcome:
    if report.get("findings"):
        return CallOutcome.FINDINGS
    syntax = report.get("syntax")
    if syntax == "recovered":
        return CallOutcome.INCOMPLETE
    if request.language != "Python":
        return (
            CallOutcome.CLEAN if syntax == "parsed" else CallOutcome.INCOMPLETE
        )
    match Json(Source, preserve_type=False).parse(request.argument.decode()):
        case Ok(source):
            parsed = parsed_module(
                source.get("text"), filename=report.get("path")
            )
            return (
                CallOutcome.CLEAN
                if isinstance(parsed, Ok)
                else CallOutcome.INCOMPLETE
            )
        case _:
            return CallOutcome.INCOMPLETE


@final
@stateful
class Answer:
    outcome: CallOutcome
    text: str


@do
def decoded(
    data: bytes,
    *,
    path: PurePosixPath,
    request: Request,
    rules: OrderedSet[str],
) -> Steps[Answer, Malformed]:
    match utf8(data):
        case Ok(text):
            pass
        case _:
            failure = yield from Err(
                Malformed(message="invalid syntax response encoding")
            )
            return failure
    report = yield from Json(Report, preserve_type=False).parse(text)
    if not covers(report, path=path, language=request.language, rules=rules):
        yield from Err(
            Malformed(message="unaccounted syntax inputs or findings")
        )
    codec = Json(AstGrepRecord, preserve_type=False)
    findings = report.get("findings")
    lines = yield from collected(map(codec.render, findings))
    rendered = "".join(line + "\n" for line in lines)
    return Answer(outcome=outcome(report, request=request), text=rendered)
