import argparse
import tomllib
from collections import Counter
from pathlib import Path

from checks.runtime.stream import CheckLine, RunResult
from index import documents, one_test
from pydantic import TypeAdapter
from librarian.shell.infrastructure.index import META


LINES = TypeAdapter(CheckLine | RunResult)


def reports(path):
    parts = {}
    batch = []
    for line in path.open():
        if not line.startswith("{"):
            continue
        item = LINES.validate_json(line)
        if isinstance(item, CheckLine):
            batch.append((item, line.rstrip()))
        else:
            part = Path(item.logs).name.rsplit(".", 1)[0]
            if part in parts or item.errors:
                raise ValueError(f"duplicate or errored part {part}")
            parts[part] = (item.status, batch)
            batch = []
    with Path("checks.toml").open("rb") as source:
        declared = tomllib.load(source)["part"]
    expected = {"root" if p["path"] == "." else p["path"].replace("/", "-") for p in declared}
    if batch or parts.keys() != expected:
        raise ValueError(f"incomplete report {path}")
    return parts


def records(items):
    return Counter(line for _, line in items)


def compare(parent, candidate, reference, path):
    old, delta, full = map(reports, (parent, candidate, reference))
    if old.keys() != delta.keys() or old.keys() != full.keys():
        raise ValueError("different sets of verifier parts")
    inherited = 0
    calculated = 0
    statuses = Counter()
    for part, (expected, rows) in full.items():
        initial, baseline = old[part]
        actual, current = delta[part]
        if initial != "passed" or actual != expected:
            raise ValueError(f"unexpected verifier result in {part}")
        kept = [
            (item, line) for item, line in baseline if item.check == "rules"
            and item.scope.partition(" ")[2] != path
        ]
        if any(item.status != "recorded" for item, _ in kept):
            raise ValueError("baseline contains unproven rule records")
        if records(rows) != records([*kept, *current]):
            raise ValueError(f"incremental verdict differs from full verification in {part}")
        inherited += len(kept)
        calculated += len(current)
        statuses.update(item.status for item, _ in rows)
    print(f"{inherited} inherited, {calculated} recomputed, statuses {dict(statuses)}")


def indexed(folder):
    return Counter(documents((folder / "index.scip").read_bytes()))


def compare_index(candidate, reference):
    if indexed(candidate) != indexed(reference):
        raise ValueError("incremental SCIP documents differ from full rebuild")
    for name in ("index.scip.json", "index.scip.deps.json"):
        if (candidate / name).read_bytes() != (reference / name).read_bytes():
            raise ValueError(f"incremental {name} differs from full rebuild")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("parent_index", "candidate_index", "full_index", "parent_log", "candidate_log", "full_log"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    parent = META.validate_json((args.parent_index / "index.scip.json").read_bytes()).meta
    compare_index(args.candidate_index, args.full_index)
    compare(args.parent_log, args.candidate_log, args.full_log, one_test(parent.commit))
