from json import dumps
from os import getpid
from pathlib import Path
from time import time_ns

from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok
from std.telemetry import TELEMETRY
lazy from std.codec import json
lazy from std.collections import OrderedMapping
lazy from std.result import Result

from checks.runtime.git import origin_of, top
lazy from checks.base.git_index import GitFailure
lazy from checks.runtime.git import Repository
lazy from checks.runtime.package import Run


def resource(
    run: Run, *, repo: Result[Repository, GitFailure]
) -> FrozenOrderedDict[str, str]:
    project = Path(run.project)
    match repo:
        case Ok(found):
            root = Path(top(found))
            location, *_ = origin_of(found).partition("?")
            origin, *_ = location.partition("#")
            name = (
                Path(origin.rstrip("/")).name.removesuffix(".git") or root.name
            )
            part = project.relative_to(root).as_posix()
        case _:
            name = project.name
            part = "."
    return FrozenOrderedDict.of({
        "repo": name,
        "part": part,
        "language": run.package.language,
    })


def point(
    count: int, *, attributes: OrderedMapping[str, str], at: int
) -> json.Value:
    return FrozenOrderedDict[str, json.Value].of({
        "asInt": str(count),
        "timeUnixNano": str(at),
        "attributes": FrozenList(
            FrozenOrderedDict[str, json.Value].of({
                "key": name,
                "value": FrozenOrderedDict.of({"stringValue": value}),
            })
            for name, value in attributes.items()
        ),
    })


def write(
    run: Run,
    *,
    repo: Result[Repository, GitFailure],
    survivors: OrderedMapping[str, int],
) -> None:
    attributes = resource(run, repo=repo)
    at = time_ns()
    points = FrozenList(
        point(
            count,
            attributes=FrozenOrderedDict.of({
                **attributes,
                "function": function,
            }),
            at=at,
        )
        for function, count in survivors.items()
    )
    gauge = FrozenOrderedDict.of({"dataPoints": points})
    metric = FrozenOrderedDict[str, json.Value].of({
        "name": "mutation.survivors",
        "gauge": gauge,
    })
    scope = FrozenOrderedDict.of({"metrics": FrozenList((metric,))})
    batch = FrozenOrderedDict.of({"scopeMetrics": FrozenList((scope,))})
    payload = FrozenOrderedDict.of({"resourceMetrics": FrozenList((batch,))})
    root = Path(
        run.environment.get("HOME") or Path.home()
    ) / TELEMETRY.relative_to("~")
    path = root / "standards" / f"metrics-{getpid()}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        _ = file.write(
            dumps(payload, separators=(",", ":"), default=dict) + "\n"
        )
