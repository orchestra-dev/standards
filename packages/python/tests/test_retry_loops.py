from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from std.collections import FrozenList

from standards_python.languages.sourced import indexed
from standards_python.rules.retry_loops import findings

POLL: Final = """from asyncio import sleep as pause
async def wait(scan):
    while True:
        found = await scan
        if value(found):
            return found
        await pause(0.05)
"""
BOUNDED: Final = """import time as clock
def acquire():
    for attempt in range(4):
        tried = lock()
        if not isinstance(tried, Held):
            return tried
        clock.sleep(backoff(attempt))
"""
WRITE: Final = """from time import sleep
def publish():
    for attempt in range(3):
        try:
            return write()
        except BlockingIOError:
            sleep(backoff(attempt))
"""


def messages(source: str) -> Iterator[str]:
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("worker.py"), root=Path.cwd())
    return (finding.message for finding in findings(tree, kinds=kinds))


@pytest.mark.parametrize(
    "source",
    FrozenList((
        POLL,
        POLL.replace("asyncio", "anyio"),
        POLL.replace("await scan", "await scan()"),
        BOUNDED,
        WRITE,
        WRITE
        .replace("from time", "from asyncio")
        .replace("def publish", "async def publish")
        .replace("return write()", "return await write()")
        .replace("sleep(backoff", "await sleep(backoff"),
        "import time\nwhile True:\n    if ready(): break\n    time.sleep(1)",
        "import time\nwhile True:\n    status = scan()\n    if not status:\n        time.sleep(1)\n        continue\n    break",
    )),
)
def test_retries_name_the_failure_and_count_the_initial_attempt(
    source: str,
) -> None:
    (line,) = messages(source)
    assert "retry(on=Pending)[schedule](body)" in line
    assert "take(n - 1)" in line
    assert "publication" in line


@pytest.mark.parametrize(
    "source",
    FrozenList((
        BOUNDED.replace("range(4)", "items"),
        BOUNDED.replace("lock()", "send(attempt)"),
        BOUNDED.replace("import time", "import foreign"),
        POLL.replace("wait(scan)", "wait(scan, pause)"),
        POLL.replace("await scan", "await queue.get()"),
        POLL.replace("await scan", "await channel.receive()"),
        POLL.replace("value(found)", "finished"),
        POLL.replace("return found", "log(found)"),
        POLL.replace("await pause(0.05)", "if slowing: await pause(0.05)"),
        POLL.replace(
            "await pause(0.05)", "notify(found)\n        await pause(0.05)"
        ),
        WRITE.replace("BlockingIOError", "Exception"),
        WRITE.replace("write()", "write(attempt)"),
        WRITE.replace("return write()", "send()"),
        WRITE.replace("sleep(backoff(attempt))", "log()"),
        "import time\nfor item in jobs:\n    send(item)\n    time.sleep(1)",
        "def run(work): return work.repeated(4)",
        "from elsewhere import Effect\ndef run(work: Effect): return work.repeated(4)",
    )),
)
def test_distinct_work_and_unresolved_delays_are_left_alone(
    source: str,
) -> None:
    assert not FrozenList(messages(source))


@pytest.mark.parametrize(
    "source",
    FrozenList((
        "from std.effect import Effect as Work\ndef run(work: Work[int]): return work.repeated(4)",
        "from std.effect import settled\njob = settled(value)\njob.repeated(2)",
        "from std.effect import effect\n@effect\nasync def job(): return value\njob().repeated(2)",
    )),
)
def test_obsolete_repetition_requires_a_known_effect(source: str) -> None:
    (line,) = messages(source)
    assert "Effect.repeated" in line
