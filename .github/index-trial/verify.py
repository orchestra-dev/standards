"""Time the production verifier, including its forked package workers."""
import json
import os
import sys
from collections import defaultdict
from functools import wraps
from pathlib import Path
from time import monotonic

from checks import cli
from checks.runtime import notes, runner

timings = defaultdict(float)


def measure(module, name, label):
    original = getattr(module, name)

    @wraps(original)
    def timed(*args, **kwargs):
        start = monotonic()
        try:
            return original(*args, **kwargs)
        finally:
            timings[label] += monotonic() - start

    setattr(module, name, timed)


measure(notes, "notes_fetched", "notes sync")
measure(cli, "warmed", "initial index and database")
measure(cli, "staged", "all parts wall time")
measure(runner, "opened", "open part index")
measure(runner, "keyed", "calculate keys")
measure(runner, "standings", "look up and classify outcomes")
part_checked = cli.part_checked


@wraps(part_checked)
def timed_part(shell, *, mode, stage, pins, part):
    before = timings.copy()
    start = monotonic()
    try:
        return part_checked(shell, mode=mode, stage=stage, pins=pins, part=part)
    finally:
        report = {k: v - before.get(k, 0) for k, v in timings.items() if v != before.get(k)}
        report["part wall time"] = monotonic() - start
        path = Path(os.environ["TRIAL_TIMINGS"]) / f"part-{os.getpid()}.json"
        path.write_text(json.dumps({"part": part.path, **report}))


cli.part_checked = timed_part
sys.argv = ["checks", "verify"]
start = monotonic()
status = cli.main()
summary = {k: timings[k] for k in ("notes sync", "initial index and database", "all parts wall time")}
summary["verifier wall time"] = monotonic() - start
(Path(os.environ["TRIAL_TIMINGS"]) / "total.json").write_text(json.dumps(summary))
sys.exit(status)
