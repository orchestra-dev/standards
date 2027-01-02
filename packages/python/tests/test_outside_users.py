from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.modules import module_name
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.rules.outside_users import outside_names, repository_name

PACKAGES: Final = FrozenOrderedSet(module_name("app"))
OFFERED: Final = FrozenOrderedSet("kept", "dropped")
SOURCE: Final = PurePosixPath("src/shop/a.py")


def names(path: PurePosixPath, *, text: str) -> FrozenList[str]:
    return outside_names(
        FrozenOrderedDict.of({path: text}), offered=OFFERED, packages=PACKAGES
    )


def test_an_imported_name_and_an_attribute_are_used_outside() -> None:
    assert names(SOURCE, text="from app.core import kept\n") == ("kept",)
    text = "import app.core\napp.core.dropped()\n"
    assert names(SOURCE, text=text) == ("dropped",)


def test_a_file_that_does_not_import_the_project_uses_nothing() -> None:
    assert names(SOURCE, text="kept()\n") == ()


def test_a_test_in_another_repository_is_not_a_user() -> None:
    path = PurePosixPath("tests/test_a.py")
    assert names(path, text="from app.core import kept\n") == ()


@pytest.mark.parametrize(
    "origin",
    FrozenList(
        "https://github.com/acme/shop",
        "https://github.com/acme/shop.git",
        "git@github.com:acme/shop.git",
    ),
)
def test_a_repository_is_named_by_its_owner_and_name(origin: str) -> None:
    assert repository_name(origin) == "acme/shop"
