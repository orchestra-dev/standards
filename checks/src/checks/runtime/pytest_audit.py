from concurrent.futures import Future
from functools import partial
from pathlib import Path
from typing import Final, Never

from librarian.core.execution import audit_units
from librarian.shell.pytest_audit import PytestRun
from std.collections import FrozenList
from std.effect import Steps, do
from std.record import amend, field, stateful, to
lazy from librarian.core.units import Unit
lazy from librarian.core.verification import Planned
lazy from librarian.shell.interfaces.library import Keys
lazy from librarian.shell.pytest_audit import PytestAudit
lazy from std.collections import OrderedSequence
lazy from std.schema import Malformed

lazy from checks.plan.declaration import Finished, Invocation, Launch
lazy from checks.runtime.units import Opened

PLUGIN: Final = "librarian.shell.interfaces.pytest_reads"
ARGUMENTS: Final = FrozenList("-p", PLUGIN)


@stateful
class Pending:
    keys: Keys
    units: FrozenList[Unit]
    directory: Path
    run: Launch
    execution: Future[PytestRun] = field(default_factory=Future)

    @do
    def prepared(
        self,
        root: Path,
        /,
    ) -> Steps[Launch, OSError | Malformed]:
        request = yield from self.keys.pytest.prepare_audit(
            self.units, root=root, directory=self.directory, repository=root
        )
        return partial(self.launch, request=request)

    @do
    def launch(
        self,
        invocation: Invocation,
        *,
        request: PytestAudit,
    ) -> Steps[Finished, Never]:
        if not Path(invocation.cwd).absolute().is_relative_to(request.root):
            message = (
                "pytest cannot audit a different project from the one prepared"
            )
            raise ValueError(message)
        done = yield from self.run(
            amend(
                invocation,
                to(
                    Invocation,
                    argv=invocation.argv + ARGUMENTS,
                    env=invocation.env | request.environment,
                ),
            )
        )
        self.execution.set_result(
            PytestRun(request=request, status=done.status)
        )
        return done

    def result(self) -> PytestRun | None:
        return self.execution.result() if self.execution.done() else None


def pending(
    library: Opened | None,
    *,
    planned: OrderedSequence[Planned],
    directory: Path,
    run: Launch,
) -> Pending | None:
    if library is None:
        return None
    audited = FrozenList.of(audit_units(planned))
    if not audited:
        return None
    return Pending(
        keys=library.keys, units=audited, directory=directory, run=run
    )
