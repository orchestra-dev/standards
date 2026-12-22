from typing import Final, final
lazy from pathlib import Path

from librarian.core import outcomes
from librarian.core.receipts import Coverage, Receipt
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Steps, do
lazy from std.schema import Malformed

CURRENT: Final = "standards-run"
RECEIPT: Final = "standards-receipt.json"
IMPORTED: Final = "STANDARDS_VERIFIED_RECEIPT"


@final
@record
class Expected:
    coverage: Coverage
    audited: FrozenList[str]


@final
@record
class Evidence:
    receipt: Receipt
    passes: FrozenOrderedDict[str, outcomes.Evidence]


@do
def evidence_text(evidence: Evidence) -> Steps[str, Malformed]:
    text = yield from Json(Evidence).render(evidence)
    return f"{text}\n"


def run_name(id_: int, *, attempt: int) -> str:
    return f"github-{id_}-{attempt}"


def expected(path: Path) -> Path:
    return path.with_name(f"{path.name}.executions.json")


def artifact_name(tree: str, *, attempt: int) -> str:
    return f"queue-{tree}-{attempt}.json"
