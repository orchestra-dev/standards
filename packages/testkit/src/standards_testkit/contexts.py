from enum import StrEnum, auto
lazy from pathlib import PurePath


class LogsLocation(StrEnum):
    BESIDE_PROJECT = auto()
    BESIDE_WORKSPACE = auto()


def logs_of(
    project: PurePath,
    *,
    logs: PurePath | None,
    location: LogsLocation,
) -> PurePath:
    return logs or (
        project.parent / "logs"
        if location is LogsLocation.BESIDE_PROJECT
        else project.parent.parent / "logs"
    )
