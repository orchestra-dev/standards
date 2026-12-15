lazy from collections.abc import Iterable

from checks.base.values import Verdict
from checks.plan.declaration import Command, PerDefinition, Whole
from std.collections import FrozenList
lazy from checks.plan.declaration import Check, Context, Definition


def ran(
    check: Check,
    *,
    given: Context,
    selected: Iterable[str] = (),
    definitions: Iterable[Definition] = (),
) -> Verdict:
    match check.run:
        case Command():
            raise AssertionError(check.name)
        case Verdict() as verdict:
            return verdict
        case Whole(run=run):
            return run(given)
        case PerDefinition(run=run):
            return run(given, definitions=FrozenList(definitions))
        case step:
            return step(given, selected=FrozenList(selected))
