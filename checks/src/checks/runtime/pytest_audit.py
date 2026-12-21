from concurrent.futures import Future
from dataclasses import field, replace
from functools import partial
from pathlib import Path
from typing import Final, Never, final

from librarian.core.holds import Commit
from librarian.core.units import TestCase
from librarian.shell.pytest_audit import PytestRun
from std.collections import FrozenList
from std.effect import Steps, do
from std.record import stateful
lazy from librarian.core.units import Unit
lazy from librarian.shell.interfaces.library import Keys
lazy from librarian.shell.pytest_audit import AuditResult, PytestAudit
lazy from std.collections import OrderedSequence

lazy from checks.plan.declaration import Finished, Invocation, Launch
lazy from checks.plan.selection import Scoped
lazy from checks.plan.units import Keyed
lazy from checks.runtime.units import Opened

PLUGIN: Final = "librarian.shell.interfaces.pytest_reads"
ARGUMENTS: Final = FrozenList(("-p", PLUGIN))


@final
@stateful
class Pending:
    keys: Keys
    units: FrozenList[Unit]
    directory: Path
    run: Launch
    execution: Future[PytestRun] = field(default_factory=Future)

    def prepared(self, root: Path, /) -> Launch:
        request = self.keys.pytest.prepare_audit(
            self.units, root=root, directory=self.directory
        )
        return partial(self.launch, request=request)

    @do
    def launch(
        self,
        invocation: Invocation,
        *,
        request: PytestAudit,
    ) -> Steps[Finished, Never]:
        if Path(invocation.cwd).absolute() != request.root:
            message = (
                "pytest cannot audit a different project from the one prepared"
            )
            raise ValueError(message)
        done = yield from self.run(
            replace(
                invocation,
                argv=invocation.argv + ARGUMENTS,
                env=invocation.env | request.environment,
            )
        )
        self.execution.set_result(
            PytestRun(request=request, status=done.status)
        )
        return done

    def finish(self, library: Opened, *, commit: str) -> AuditResult | None:
        if not self.execution.done():
            return None
        return library.keys.pytest.audit(
            self.execution.result(),
            commit=Commit(commit),
            enforced=library.enforced,
        )


def pending(
    library: Opened | None,
    *,
    scopes: OrderedSequence[Scoped],
    planned: OrderedSequence[Keyed],
    directory: Path,
    run: Launch,
) -> Pending | None:
    if library is None or library.part.path.parts or not library.enforced:
        return None
    if not scopes or FrozenList(each.keyed for each in scopes) != planned:
        return None
    audited = FrozenList(
        unit
        for each in planned
        for unit in each.keys
        if isinstance(unit.subject, TestCase)
        and unit.check.tool.name == "pytest"
    )
    if not audited:
        return None
    return Pending(
        keys=library.keys, units=audited, directory=directory, run=run
    )
