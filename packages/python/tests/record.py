import sys
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from typing import Final
lazy from collections.abc import Sequence

from checks.runtime.process import SUBPROCESSES
from standards_testkit.recorded import overlaid
from standards_testkit.recordings import Recorder, check_run, record
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
lazy from standards_testkit.catalogued import Case

from tests.cases import CASES, EXAMPLE, RECORDED, SCANS

COMMAND: Final = (
    "(cd packages/python && uv run --frozen -q python -m tests.record)"
)
OUTPUTS: Final = FrozenOrderedDict.of({
    "ruff.json": FrozenList(("RUFF",)),
    **FrozenOrderedDict((scan, FrozenList(("AST_GREP",))) for scan in SCANS),
    "actionlint.jsonl": FrozenList(("ACTIONLINT", "SHELLCHECK")),
})


def example(case: Case) -> OrderedMapping[str, str]:
    return overlaid(EXAMPLE, files=case.sources(), removed=case.removed)


def main(chosen: Sequence[str]) -> int:
    scratch = Path(mkdtemp(prefix="recorded."))
    recorder = Recorder(
        laid=example,
        folder=RECORDED,
        outputs=OUTPUTS,
        tools=SUBPROCESSES,
    )
    cases = FrozenList(
        case for case in CASES if not chosen or case.record in chosen
    )
    names = record(
        recorder,
        cases=cases,
        scratch=scratch,
        run_check=check_run("python"),
    )
    _ = sys.stdout.write(f"recorded {len(names)} cases in {RECORDED}\n")
    rmtree(scratch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
