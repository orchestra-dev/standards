from typing import final
lazy from collections.abc import Callable, Iterable

from checks.languages.policies import policy_judged
from checks.runtime import schemas
from std.collections import FrozenList, OrderedMapping
from std.record import amend, stateful, to
lazy from checks.base.schema import Records, Wanted
lazy from checks.base.values import Outcome
lazy from checks.languages.policies import Standard
lazy from checks.rules.repository.drift import Snapshot
lazy from checks.rules.repository.policy import Policy
lazy from checks.runtime.schemas import Decoders

from standards_testkit.drift import bare
from standards_testkit.helpers import ok

type Want = Callable[[Snapshot], Iterable[Wanted]]


@final
@stateful
class PolicyCases:
    standard: Standard

    def __call__(
        self,
        asked: Policy,
        texts: OrderedMapping[str, str],
    ) -> Outcome:
        return ok(policy_judged(asked, standard=self.standard, found=texts))


@final
@stateful
class Snapshots:
    decoders: Decoders
    want: Want

    def __call__(
        self,
        project: OrderedMapping[str, str],
        standards: OrderedMapping[str, str],
        files: Iterable[str] = (),
        resolved: OrderedMapping[str, str] | None = None,
    ) -> Snapshot:
        laid = bare(
            project,
            standards=standards,
            files=files,
            resolved=resolved,
        )

        def wanted(records: Records) -> FrozenList[Wanted]:
            staged = amend(laid, to(Snapshot, records=records))
            return FrozenList.of(self.want(staged))

        return amend(
            laid,
            to(Snapshot, records=schemas.staged(self.decoders, want=wanted)),
        )
