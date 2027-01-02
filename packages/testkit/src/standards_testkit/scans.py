from checks.base import ast_grep
from std.result import Steps, do
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.schema import Records
lazy from checks.base.values import Outcome
lazy from std.schema import Malformed


@do
def scan_judged(
    scanned: ast_grep.Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
) -> Steps[Outcome, Malformed]:
    found = yield from ast_grep.named(
        scanned.report, items=scanned.items, records=records
    )
    return ast_grep.judged(found, scanned=scanned, exceptions=exceptions)
