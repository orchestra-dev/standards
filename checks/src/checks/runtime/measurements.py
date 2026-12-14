from json import dumps
from os import getpid
from pathlib import Path
from time import time_ns
lazy from collections.abc import Mapping

from std.collections import FrozenList
from std.result import Ok
from std.telemetry import TELEMETRY
lazy from std.result import Result
lazy from std.schema import JsonValue

from checks.runtime.git import origin_of, top
lazy from checks.base.git_index import GitFailure
lazy from checks.runtime.git import Repository
lazy from checks.runtime.package import Run


def resource(
    run: Run, *, repo: Result[Repository, GitFailure]
) -> Mapping[str, str]:
    project = Path(run.project)
    if isinstance(repo, Ok):
        root = Path(top(repo.value))
        origin = origin_of(repo.value).partition("?")[0].partition("#")[0]
        name = Path(origin.rstrip("/")).name.removesuffix(".git") or root.name
        part = project.relative_to(root).as_posix()
    else:
        name = project.name
        part = "."
    return {"repo": name, "part": part, "language": run.package.language}


def point(count: int, *, attributes: Mapping[str, str], at: int) -> JsonValue:
    return {
        "asInt": str(count),
        "timeUnixNano": str(at),
        "attributes": FrozenList(
            {"key": name, "value": {"stringValue": value}}
            for name, value in attributes.items()
        ),
    }


def write(
    run: Run,
    *,
    repo: Result[Repository, GitFailure],
    survivors: Mapping[str, int],
) -> None:
    attributes = resource(run, repo=repo)
    at = time_ns()
    points = FrozenList(
        point(count, attributes={**attributes, "function": function}, at=at)
        for function, count in survivors.items()
    )
    metric = {"name": "mutation.survivors", "gauge": {"dataPoints": points}}
    scope = {"metrics": (metric,)}
    payload = {"resourceMetrics": ({"scopeMetrics": (scope,)},)}
    root = Path(
        run.environment.get("HOME") or Path.home()
    ) / TELEMETRY.relative_to("~")
    path = root / "standards" / f"metrics-{getpid()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        _ = file.write(dumps(payload, separators=(",", ":")) + "\n")
