"""Prepare Librarian's normal tracked-tree environment on an index cache hit."""
from pathlib import Path

from pygit2 import Repository
from librarian.core.hermetic import TreeRun
from librarian.shell.infrastructure.trees import TrackedTree

tree = TrackedTree.of(Repository(str(Path.cwd() / ".git")))
with tree.run() as ready:
    if not isinstance(ready, TreeRun):
        raise RuntimeError(f"tracked-tree setup failed: {ready!r}")
