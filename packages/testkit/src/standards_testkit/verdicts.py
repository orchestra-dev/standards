lazy from collections.abc import Iterable

from checks.base.values import Verdict
from checks.plan.declaration import Command, PerDefinition, Whole
from checks.runtime.adapters import completed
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
            return completed(run(given))
        case PerDefinition(run=run):
            work = run(given, definitions=FrozenList.of(definitions))
        case step:
            work = step(given, selected=FrozenList.of(selected))
    return completed(work)
