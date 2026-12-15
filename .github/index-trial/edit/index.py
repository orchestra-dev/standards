import argparse
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from time import monotonic

from librarian.core.indexers import SCIP_PYTHON
from librarian.core.scip import DOCUMENT_PATH, INDEX_DOCUMENTS, document, fields, snapshot
from librarian.shell.application import Librarian, _index_plan
from librarian.shell.infrastructure.index import META, unwrapped, wire_index_meta
from std.collections import FrozenList


def git(*args):
    return subprocess.check_output(["git", *args])


def varint(value):
    raw = bytearray()
    while value >= 128:
        raw.append((value & 127) | 128)
        value >>= 7
    raw.append(value)
    return bytes(raw)


def document_path(data):
    paths = (entry.value for entry in unwrapped(fields(data)) if entry.number == DOCUMENT_PATH)
    path, = paths
    return path.decode()


def documents(data):
    for field in unwrapped(fields(data)):
        if field.number == INDEX_DOCUMENTS:
            yield document_path(field.value), field.value


def splice(original, path, replacement):
    buffers = []
    hits = 0
    for field in unwrapped(fields(original)):
        data = field.value
        if field.number == INDEX_DOCUMENTS and document_path(data) == path:
            hits += 1
            data = replacement
        buffers.extend((varint(field.number << 3 | 2), varint(len(data)), data))
    if hits != 1:
        raise ValueError("expected one indexed document for the changed file")
    return b"".join(buffers)


def one_test(parent):
    if git("status", "--porcelain", "-z") or git("rev-parse", "HEAD^").decode().strip() != parent:
        raise ValueError("trial requires a clean direct child of the indexed commit")
    changes = git("diff", "--name-status", "-z", parent, "HEAD").decode().split("\0")
    if len(changes) != 3:
        raise ValueError("trial requires one modified file")
    status, path, end = changes
    changed = Path(path)
    if status != "M" or end or "tests" not in changed.parts or not changed.match("test_*.py"):
        raise ValueError("trial requires one modified Python test module")
    return path


def build(parent_dir, output):
    started = monotonic()
    old = META.validate_json((parent_dir / "index.scip.json").read_bytes()).meta
    path = one_test(old.commit)
    output.mkdir(parents=True, exist_ok=False)
    index = output / "index.scip"
    env = dict(os.environ, LIBRARIAN_DB=str(output / "librarian.db"), LIBRARIAN_SCIP=str(index))
    app = Librarian.at(Path.cwd(), environment=env)
    plan = _index_plan(app)
    command, = (cmd for cmd in plan.commands if SCIP_PYTHON in cmd)
    if plan.commands != old.commands:
        raise ValueError("indexer commands changed")
    partial = output / "changed.scip"
    app.indexer.index(app.tree.synced().root, plan=replace(
        plan, python_files=FrozenList((path,)), commands=FrozenList((command,)), tsconfig=None,
    ), output=partial)
    changed, = (data for name, data in documents(partial.read_bytes()) if name == path)
    index.write_bytes(splice((parent_dir / index.name).read_bytes(), path, changed))
    fresh = unwrapped(document(changed))
    source = Path(path).read_bytes()
    files = FrozenList(snapshot(f.path, source=source) if str(f.path) == path else f for f in old.files)
    errors = FrozenList(f.path for f in files if (fresh.reports_error if str(f.path) == path else f.path in old.syntax_errors))
    meta = replace(old, commit=git("rev-parse", "HEAD").decode().strip(), files=files, syntax_errors=errors)
    (output / "index.scip.json").write_bytes(META.dump_json(wire_index_meta(meta)))
    copyfile(parent_dir / "index.scip.deps.json", output / "index.scip.deps.json")
    print(f"patched {path} in {monotonic() - started:.2f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("parent_index", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.parent_index.resolve(), args.output.resolve())
