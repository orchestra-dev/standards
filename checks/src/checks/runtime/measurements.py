from json import dumps
from os import getpid
from pathlib import Path
from time import time_ns
lazy from collections.abc import Mapping

from std.collections import FrozenList, FrozenOrderedDict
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
        location, *_ = origin_of(repo.value).partition("?")
        origin, *_ = location.partition("#")
        name = Path(origin.rstrip("/")).name.removesuffix(".git") or root.name
        part = project.relative_to(root).as_posix()
    else:
        name = project.name
        part = "."
    return FrozenOrderedDict({
        "repo": name,
        "part": part,
        "language": run.package.language,
    })


def point(count: int, *, attributes: Mapping[str, str], at: int) -> JsonValue:
    return FrozenOrderedDict[str, JsonValue]({
        "asInt": str(count),
        "timeUnixNano": str(at),
        "attributes": FrozenList(
            FrozenOrderedDict[str, JsonValue]({
                "key": name,
                "value": FrozenOrderedDict({"stringValue": value}),
            })
            for name, value in attributes.items()
        ),
    })


def write(
    run: Run,
    *,
    repo: Result[Repository, GitFailure],
    survivors: Mapping[str, int],
) -> None:
    attributes = resource(run, repo=repo)
    at = time_ns()
    points = FrozenList(
        point(
            count,
            attributes=FrozenOrderedDict({**attributes, "function": function}),
            at=at,
        )
        for function, count in survivors.items()
    )
    gauge = FrozenOrderedDict({"dataPoints": points})
    metric = FrozenOrderedDict[str, JsonValue]({
        "name": "mutation.survivors",
        "gauge": gauge,
    })
    scope = FrozenOrderedDict({"metrics": FrozenList((metric,))})
    batch = FrozenOrderedDict({"scopeMetrics": FrozenList((scope,))})
    payload = FrozenOrderedDict({"resourceMetrics": FrozenList((batch,))})
    root = Path(
        run.environment.get("HOME") or Path.home()
    ) / TELEMETRY.relative_to("~")
    path = root / "standards" / f"metrics-{getpid()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        _ = file.write(
            dumps(payload, separators=(",", ":"), default=dict) + "\n"
        )
