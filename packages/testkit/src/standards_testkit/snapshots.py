from dataclasses import replace
from typing import final
lazy from collections.abc import Callable, Iterable, Mapping, Sequence

from checks.runtime import schemas
from std.collections import FrozenList
from std.record import record
lazy from checks.base.schema import Records, Wanted
lazy from checks.rules.repository.drift import Snapshot
lazy from checks.runtime.schemas import Decoders

from standards_testkit.drift import bare

type Want = Callable[[Snapshot], Iterable[Wanted]]


@final
@record
class Snapshots:
    decoders: Decoders
    want: Want

    def __call__(
        self,
        project: Mapping[str, str],
        standards: Mapping[str, str],
        files: Sequence[str] = (),
        resolved: Mapping[str, str] | None = None,
    ) -> Snapshot:
        laid = bare(
            project,
            standards=standards,
            files=files,
            resolved=resolved,
        )

        def wanted(records: Records) -> FrozenList[Wanted]:
            return FrozenList(self.want(replace(laid, records=records)))

        return replace(laid, records=schemas.staged(self.decoders, want=wanted))
