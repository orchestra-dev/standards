lazy from pathlib import Path

from checks.cli import commanded

from tests.queue_data import PARTS, QueueCase, grouped, topic, verify_at


def queued(
    tmp_path: Path,
    *,
    scenario: QueueCase = QueueCase.MATCHED,
    parts: str = PARTS,
    fixture: str = "initial",
) -> tuple[Path, str]:
    project = topic(tmp_path, parts=parts)
    if scenario is not QueueCase.UNPROVEN:
        assert (
            commanded(
                verify_at(project, scope="pr/17", fixture=fixture),
                given=("verify", "--proof", "publish"),
            )
            == 0
        )
    return grouped(project, scenario=scenario)
