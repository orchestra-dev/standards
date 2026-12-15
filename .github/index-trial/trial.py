"""Transfer just the exact-commit index and compare complete verifier records."""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

temp = Path(os.environ["RUNNER_TEMP"])
bundle = temp / "index-bundle"
checkout = Path.cwd()
index = checkout / ".git/librarian"
deps = Path.home() / ".cache/librarian/deps"
report = temp / "trial-report"
manifest = bundle / "manifest.json"
source_files = ("index.scip", "index.scip.json", "index.scip.deps.json")
parts = {"checks", "packages-python", "packages-rust", "packages-typescript",
         "packages-testkit", "packages-typescript-config", "root"}


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def identity():
    return {"commit": git("rev-parse", "HEAD"), "workspace": str(checkout),
            "machine": platform.machine(), "image": os.getenv("ImageVersion"),
            "python": subprocess.check_output([".venv/bin/python", "-VV"], text=True).strip()}


def files_in(dependencies):
    files = {f"repo/{name}": index / name for name in source_files}
    for dep in dependencies:
        elements = [dep["name"], dep["pin"], dep["environment"]]
        if not all(re.fullmatch(r"[\w-]+", element) for element in elements):
            raise ValueError("unexpected dependency identity")
        entry = Path(*elements)
        for name in source_files[:2]:
            files[str(Path("deps") / entry / name)] = deps / entry / name
    return files


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def interpreter(path):
    probe = "import platform,sys; print(sys.implementation.name,platform.python_version(),sys.version,platform.machine(),sep=chr(10))"
    return subprocess.check_output([path, "-I", "-S", "-c", probe], text=True)


def save():
    files = files_in(json.loads((index / source_files[2]).read_text()))
    for key, path in files.items():
        target = bundle / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    manifest.write_text(json.dumps({"identity": identity(), "tree_python": interpreter(index / "tree/venv/bin/python"), "files": {k: digest(p) for k,p in files.items()}}))


def restore():
    data = json.loads(manifest.read_text())
    if data["identity"] != identity():
        raise ValueError("runner environment or target commit differs")
    files = files_in(json.loads((bundle / "repo" / source_files[2]).read_text()))
    if {k: digest(bundle / k) for k in files} != data["files"]:
        raise ValueError("index manifest or content differs")
    # A cold build prepares the tracked tree's interpreter as a side effect.
    # Its build identity participates in every unit key, including workflows.
    subprocess.run([".venv/bin/python", "-I", str(Path(__file__).with_name("tree_env.py"))], check=True)
    if interpreter(index / "tree/venv/bin/python") != data["tree_python"]:
        raise ValueError("tracked-tree interpreter differs")
    for key, dest in files.items():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle / key, dest)


def verdicts(log):
    seen = {}
    rows = []
    statuses = Counter()
    for line in log.open():
        if not line.startswith("{"):
            continue
        item = json.loads(line)
        if item.get("record") == "check":
            statuses[item["status"]] += 1
            rows.append(json.dumps(item, sort_keys=True, separators=(",", ":")))
        elif item.get("record") == "run":
            name = Path(item["logs"]).name.rsplit(".", 1)[0]
            if name in seen or item["status"] != "passed" or item["errors"]:
                raise ValueError(f"unexpected run result for {name}")
            seen[name] = {"records": len(rows), "hash": hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()}
            rows.clear()
    if rows or set(seen) != parts or not statuses["recorded"]:
        raise ValueError("incomplete verifier output")
    return {"parts": seen, "statuses": dict(statuses)}


def summarize():
    report.mkdir(exist_ok=True)
    results = verdicts(temp / "verify.log")
    notes = {ref: git("rev-parse", f"refs/notes/librarian-{ref}") for ref in ("runs", "outcomes")}
    evidence = {"commit": git("rev-parse", "HEAD"), "notes": notes, **results}
    (report / "verdicts.json").write_text(json.dumps(evidence, indent=2))
    timing = [json.loads(p.read_text()) for p in sorted(Path(os.environ["TRIAL_TIMINGS"]).glob("*.json"))]
    (report / "timings.json").write_text(json.dumps(timing, indent=2))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print(f"Verified {len(results['parts'])} parts. Outcomes: {results['statuses']}.", file=out)
        print("\nPhase timings (seconds; package workers overlap):\n\n```json", file=out)
        print(json.dumps(timing, indent=2), "\n```", file=out)
    if os.environ["GITHUB_JOB"] == "restored":
        baseline = json.loads((temp / "baseline/verdicts.json").read_text())
        if baseline != evidence:
            raise ValueError("cold/restored notes tips or check records differ")
        if os.environ.get("INDEX_RESTORED") != "true":
            raise ValueError("cold fallback verified; index restore trial did not succeed")


if __name__ == "__main__":
    {"save": save, "restore": restore, "summarize": summarize}[sys.argv[1]]()
