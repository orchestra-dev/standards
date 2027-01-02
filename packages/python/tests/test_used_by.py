from pathlib import Path

import pygit2
from standards_testkit.worktrees import commit_index, tracked_project
from std.collections import FrozenList, FrozenOrderedDict
from std.result import raised
from std.runtime import run

from standards_python.languages.used_by import Readers, recorded


def test_the_command_records_what_a_checkout_uses(tmp_path: Path) -> None:
    shop = tracked_project(
        tmp_path / "shop",
        files=FrozenOrderedDict.of({
            "src/shop/a.py": "from app.core import kept\n",
            "tests/test_a.py": "from app.core import dropped\n",
        }),
    )
    remotes = pygit2.Repository(shop).remotes
    _ = remotes.create("origin", "https://example.com/acme/shop")
    commit = commit_index(shop)
    app = tracked_project(
        tmp_path / "app",
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.standards]\ninterfaces = ["app.core"]\n',
            "src/app/core.py": (
                "def kept() -> None: ...\ndef dropped() -> None: ...\n"
            ),
        }),
    )
    readers = Readers(checkouts=FrozenList(shop))
    _ = raised(readers >> recorded(root=app) > run)
    assert (app / "used-by.toml").read_text(encoding="utf-8") == (
        '[[user]]\nrepository = "acme/shop"\n'
        f'commit = "{commit}"\nnames = [\n    "kept",\n]\n'
    )
