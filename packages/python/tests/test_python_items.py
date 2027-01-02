from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.ast_grep import Match, item_name
from checks.base.items import UNNAMED
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import dotted, entry
from standards_testkit.shells import reported_findings
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from checks.base.items import FindingItem

from standards_python.rules.items import python_items
from standards_python.rules.vulture import finding_of

TESTS: Final = """\
import pytest


class TestSizes:
    @pytest.mark.parametrize("size", list(map(int, "12")))
    def test_size(self, size: int) -> None:
        assert size
"""
NAMED: Final = (
    entry("tests/test_sizes.py", rule="list-map-filter")
    + 'names = ["TestSizes.test_size"]\n'
)


def test_a_decorator_s_finding_is_named_by_the_function_it_decorates(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "tests/test_sizes.py": TESTS,
        "exceptions.toml": NAMED,
    })
    rules = FrozenOrderedSet[str]("list-map-filter")
    assert (
        FrozenList.of(
            reported_findings(
                "python",
                root=tmp_path / "project",
                files=files,
                rules=rules,
                tools=SUBPROCESSES,
            )
        )
        == ()
    )


SIZES_PATH: Final = PurePosixPath("src/sizes.py")
SIZES: Final = """\
size = 2


class Sizes:
    @staticmethod
    @cache
    def size() -> int:
        return 2

    async def pause(self) -> None:
        pass

    type Counters = tuple[
        int, int
    ]


type Label = str
"""


def matched_at(line: int) -> FindingItem:
    match = Match(
        path=SIZES_PATH,
        line=line,
        column=4,
        rule="list-map-filter",
        message="",
        item=UNNAMED,
    )
    items = FrozenList.of(python_items(SIZES_PATH, text=SIZES))
    return item_name(match, items=items)


@pytest.mark.parametrize(
    ("line", "item"),
    FrozenList(
        (1, UNNAMED),
        (5, dotted("Sizes.size")),
        (8, dotted("Sizes.size")),
        (10, dotted("Sizes.pause")),
        (14, dotted("Sizes.Counters")),
        (18, dotted("Label")),
    ),
)
def test_a_match_is_named_by_the_python_items_around_it(
    line: int,
    item: FindingItem,
) -> None:
    assert matched_at(line) == item


def test_vulture_and_ast_grep_name_a_decorated_method_alike() -> None:
    vultured = finding_of(
        f"{SIZES_PATH}:5: unused method 'size' (60% confidence)",
        texts=FrozenOrderedDict.of({SIZES_PATH: SIZES}),
    )
    assert vultured.item == matched_at(5) == dotted("Sizes.size")
