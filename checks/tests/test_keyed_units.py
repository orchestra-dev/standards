from enum import Enum, auto

import pytest
from librarian.core import units
from librarian.core.keys import Version
from librarian.core.python_bindings import ModuleName
from librarian.core.selection import Named, UnknownName
from librarian.core.symbols import Name, QualName
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.values import ScopeName
from checks.runtime.units import Grown, keyed_of, units_of


class LibrarianReply(Enum):
    MISSING = auto()
    UNKNOWN_NAME = auto()


@pytest.mark.parametrize("reply", FrozenList(LibrarianReply))
def test_a_unit_without_a_key_reports_the_cause(
    *,
    reply: LibrarianReply,
) -> None:
    unknown = UnknownName(
        name=Named(
            module=ModuleName("checker"),
            qualname=QualName(parts=FrozenList((Name("absent"),))),
        )
    )
    scope = Grown(
        scope=ScopeName("."),
        checks=FrozenList((
            units.Check(
                tool=units.Tool(
                    name=units.ToolName("lint"), version=Version("1")
                ),
                rule=units.RuleTool(id=units.RuleId("lint")),
                config=FrozenList(),
                reach=units.Local(),
            ),
        )),
        subject=units.Whole(),
    )
    keys = FrozenOrderedDict(
        (unit, unknown)
        for unit in units_of((scope,))
        if reply is LibrarianReply.UNKNOWN_NAME
    )
    found = keyed_of(
        scope,
        check="python lint",
        keys=keys,
    )
    cause = (
        "librarian returned no key"
        if reply is LibrarianReply.MISSING
        else "checker:absent names no symbol"
    )
    assert found == (
        f"python lint [.]: {cause};"
        " fix: correct the inputs and refresh librarian"
    )
