from signal import ITIMER_REAL, SIGALRM, getitimer, getsignal, raise_signal
from typing import final

import pytest
from psutil import AccessDenied, NoSuchProcess
from standards_testkit.fakes import Spy
from std.collections import FrozenList
from std.record import stateful

from checks.plan.budget import CheckTimeoutError
from checks.runtime.budget import bounded


@final
@stateful
class Descendant:
    pid: int
    stopped: Spy[int]
    failure: NoSuchProcess | AccessDenied | None = None

    def kill(self) -> None:
        self.stopped.record(self.pid)
        if self.failure is not None:
            raise self.failure


def test_explicit_exploration_limit_stops_its_processes() -> None:
    stopped = Spy[int]()
    children = FrozenList((
        Descendant(pid=1, stopped=stopped),
        Descendant(pid=2, stopped=stopped, failure=NoSuchProcess(2)),
        Descendant(pid=3, stopped=stopped, failure=AccessDenied(3)),
        Descendant(pid=4, stopped=stopped),
    ))

    def find() -> FrozenList[Descendant]:
        return children

    previous = getsignal(SIGALRM)
    with (
        pytest.raises(CheckTimeoutError) as over,
        bounded(30, find=find),
    ):
        raise_signal(SIGALRM)
    assert stopped.seen() == (4, 3, 2, 1)
    assert over.value.ended == (1, 2, 3, 4)
    assert getsignal(SIGALRM) == previous
    assert getitimer(ITIMER_REAL) == (0, 0)
    with bounded(30, find=find):
        remaining, _ = getitimer(ITIMER_REAL)
        assert remaining > 0
    assert stopped.seen() == (4, 3, 2, 1)
    assert getsignal(SIGALRM) == previous
    assert getitimer(ITIMER_REAL) == (0, 0)


def test_an_unreadable_process_tree_keeps_the_budget_failure() -> None:
    def inaccessible() -> FrozenList[Descendant]:
        raise PermissionError

    with (
        pytest.raises(CheckTimeoutError) as over,
        bounded(30, find=inaccessible),
    ):
        raise_signal(SIGALRM)
    assert over.value.ended == ()
    assert str(over.value) == "timed out; ended 0 processes"
