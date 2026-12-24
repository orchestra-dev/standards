from hashlib import sha256
lazy from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from std import runtime
from std.collections import FrozenList

from standards_rust.languages.resolved import AnalysisMode, analysed
from standards_rust.rules.resolved import RULES
from tests.compiler import inventory_libraries
from tests.crates import crate


def test_integer_mask_inventory_records_the_exact_primitive_site(
    tmp_path: Path,
) -> None:
    source = (
        "pub type Mask = u16;\n"
        "pub fn flipped(value: Mask) -> Mask { !value }\n"
        "pub fn negate(value: bool) -> bool { !value }\n"
        "pub fn borrowed(value: &u16) -> u16 { !value }\n"
    )
    crate(tmp_path, source=source)
    given = real(tmp_path, tools=SUBPROCESSES)
    _ = ok(
        analysed(given, mode=AnalysisMode.INVENTORY) > runtime.run(core_limit=1)
    )
    reports = ok(inventory_libraries(given) > runtime.run(core_limit=1))
    rule = "primitive-integer-complement"
    records = FrozenList(
        (
            row.site.line,
            row.site.byte_column,
            row.site.end_byte_column,
            row.message,
        )
        for report in reports
        for row in report.findings
        if row.rule == rule
    )
    _, line, _, _ = source.splitlines()
    start = line.index("!value")
    digest = sha256(source.encode()).hexdigest()
    assert records == FrozenList((
        (2, start, start + len("!value"), f"u16|{digest}"),
    ))
    assert rule not in RULES
