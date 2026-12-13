lazy from pathlib import PurePath


def logs_of(
    project: PurePath,
    *,
    logs: PurePath | None,
    beside: bool,
) -> PurePath:
    return logs or (
        project.parent / "logs" if beside else project.parent.parent / "logs"
    )
