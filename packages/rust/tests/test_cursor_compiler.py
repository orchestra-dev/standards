from pathlib import Path
from typing import Final

from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet

from standards_rust.languages.resolved import analysed
from tests.crates import crate

CURSORS: Final = """\
enum Short { End }

struct Reader<'input> {
    remaining: &'input [u8],
}

impl<'input> Reader<'input> {
    fn read(&mut self, count: usize) -> Result<&'input [u8], Short> {
        let (head, tail) = self.remaining.split_at_checked(count).ok_or(Short::End)?;
        self.remaining = tail;
        Ok(head)
    }
}

fn two_reads(input: &[u8]) -> Result<usize, Short> {
    let mut reader = Reader { remaining: input };
    let first = reader.read(1)?;
    let second = reader.read(1)?;
    Ok(first.len() + second.len())
}

struct Buffer {
    storage: Vec<u8>,
}

impl Buffer {
    fn read<'loan>(&'loan mut self, count: usize) -> Result<&'loan [u8], Short> {
        self.storage.get(..count).ok_or(Short::End)
    }
}
"""


def test_compiler_proves_only_the_caller_input_loan(tmp_path: Path) -> None:
    crate(
        tmp_path,
        source=CURSORS,
    )
    inspection = analysed(real(tmp_path, tools=SUBPROCESSES))
    reports = ok(inspection > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    expected = FrozenOrderedSet((
        ("cursor-impl-parameter", 7),
        ("cursor-impl-argument", 7),
        ("cursor-result-loan", 8),
    ))
    assert reports
    for target in reports:
        assert (
            FrozenOrderedSet(
                (finding.rule, finding.site.line)
                for finding in target.findings
                if finding.rule.startswith("cursor-")
            )
            == expected
        )
