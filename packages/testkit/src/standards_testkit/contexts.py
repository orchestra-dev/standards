from enum import StrEnum, auto
lazy from pathlib import PurePath


class LogsLocation(StrEnum):
    BESIDE_PROJECT = auto()
    BESIDE_WORKSPACE = auto()


def logs_of[P: PurePath](
    project: P,
    *,
    logs: P | None,
    location: LogsLocation,
) -> P:
    return logs or (
        project.parent / "logs"
        if location is LogsLocation.BESIDE_PROJECT
        else project.parent.parent / "logs"
    )
