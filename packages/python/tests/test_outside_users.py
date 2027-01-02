from pathlib import Path, PurePosixPath
from typing import Final

import pygit2
from checks.base.modules import module_name
from standards_testkit.helpers import ok
from standards_testkit.worktrees import commit_index, tracked_project
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.result import raised
from std.runtime import run

from standards_python.languages.sourced import used_by_at
from standards_python.languages.unused import findings, loaded_names
from standards_python.rules.outside_users import (
    OutsideUser,
    UsedBy,
    outside_names,
    repository_name,
)
from standards_python.rules.pyproject import Pyproject, PythonTools
from standards_python.used_by import Readers, recorded

CORE: Final = PurePosixPath("src/app/core.py")
PACKAGES: Final = FrozenOrderedSet(module_name("app"))
OFFERED: Final = FrozenOrderedSet("kept", "dropped")
DECLARED: Final = Pyproject(
    tools=PythonTools(interfaces=FrozenList(module_name("app.core")))
)
SOURCES: Final = FrozenOrderedDict.of({
    CORE: "def kept():\n    pass\n\n\ndef dropped():\n    pass\n"
})


def names(path: str, *, text: str) -> FrozenList[str]:
    return outside_names(
        FrozenOrderedDict.of({PurePosixPath(path): text}),
        offered=OFFERED,
        packages=PACKAGES,
    )


def used_by(*used: str) -> UsedBy:
    return UsedBy(
        user=FrozenList(
            OutsideUser(
                repository="acme/shop",
                commit="0" * 40,
                names=FrozenList.of(used),
            )
        )
    )


def reported(users: UsedBy | None) -> FrozenList[str] | None:
    paths = FrozenList(CORE)
    loaded = loaded_names(DECLARED, paths=paths, sources=SOURCES, used_by=users)
    found = findings("sources", paths=paths, sources=SOURCES, loaded=loaded)
    return FrozenList.of(found) if found is not None else None


def test_an_imported_name_and_an_attribute_are_used_outside() -> None:
    assert names("src/shop/a.py", text="from app.core import kept\n") == (
        "kept",
    )
    assert names(
        "src/shop/a.py", text="import app.core\napp.core.dropped()\n"
    ) == ("dropped",)


def test_a_file_that_does_not_import_the_project_uses_nothing() -> None:
    assert names("src/shop/a.py", text="kept()\n") == ()


def test_a_test_in_another_repository_is_not_a_user() -> None:
    text = "from app.core import kept\n"
    assert names("tests/test_a.py", text=text) == ()


def test_a_public_name_no_other_repository_uses_is_unused() -> None:
    assert reported(used_by("kept")) == (
        f"{CORE}:5: unused function 'dropped' (60% confidence)",
    )


def test_without_a_record_of_users_the_public_names_count_as_used() -> None:
    assert reported(None) == ()


def test_a_repository_is_named_by_its_owner_and_name() -> None:
    for origin in (
        "https://github.com/acme/shop",
        "https://github.com/acme/shop.git",
        "git@github.com:acme/shop.git",
    ):
        assert repository_name(origin) == "acme/shop"


def committed(root: Path, *, files: OrderedMapping[str, str]) -> Path:
    project = tracked_project(root, files=files)
    repository = pygit2.Repository(str(project))
    _ = repository.remotes.create("origin", "https://example.com/acme/shop")
    _ = commit_index(project)
    return project


def test_the_command_records_what_a_checkout_uses(tmp_path: Path) -> None:
    shop = committed(
        tmp_path / "shop",
        files=FrozenOrderedDict.of({
            "src/shop/a.py": "from app.core import kept\n",
            "tests/test_a.py": "from app.core import dropped\n",
        }),
    )
    app = tracked_project(
        tmp_path / "app",
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.standards]\ninterfaces = ["app.core"]\n',
            CORE.as_posix(): SOURCES[CORE],
        }),
    )
    readers = Readers(checkouts=FrozenList(shop))
    _ = raised(readers >> recorded(root=app) > run)
    written = ok(used_by_at(app))
    assert written == UsedBy(
        user=FrozenList(
            OutsideUser(
                repository="acme/shop",
                commit=str(pygit2.Repository(str(shop)).head.target),
                names=FrozenList("kept"),
            )
        )
    )
