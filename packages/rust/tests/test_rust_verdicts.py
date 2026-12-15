from typing import Final

from checks.base.values import (
    Failed,
    Finding,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from std.collections import FrozenList, FrozenOrderedDict

from standards_rust.rules.evidence import NextestStability
from standards_rust.rules.layering import Layers
from standards_rust.rules.verdicts import (
    LIBRARY_CHECKS,
    NO_LIBRARIES,
    UNDESCRIBED,
    every,
    libraries_of,
    library_verdicts,
    nextest_verdict,
)

MISSING: Final = Verdict(
    status=Skipped(
        reason=Reason(text="cargo not installed", fix="install cargo"),
    ),
)
LIBRARIES: Final = FrozenList(("core", "model"))
RUN: Final = Finding(rule="nextest:failure", message="app t: boom")
LISTED: Final = Finding(rule="stale-exception", message="no test matches")


def test_the_library_checks_and_their_fixed_verdicts() -> None:
    assert FrozenList(("core", "api")) == LIBRARY_CHECKS
    assert (
        Verdict(status=Skipped(reason=Reason(text="no libraries")))
        == NO_LIBRARIES
    )
    assert (
        Verdict(
            status=Skipped(
                reason=Reason(
                    text="no libraries, as the Cargo manifests could not be read",
                    fix="make each Cargo.toml parse",
                ),
            ),
        )
        == UNDESCRIBED
    )
    assert every(MISSING) == FrozenOrderedDict.of({
        "core": MISSING,
        "api": MISSING,
    })


def test_libraries_come_only_from_layers() -> None:
    assert libraries_of(Layers(libraries=LIBRARIES)) == LIBRARIES
    assert libraries_of(Layers(problem="broken")) == FrozenList()
    assert libraries_of(MISSING) == FrozenList()


def test_library_verdicts_settle_the_checks_without_libraries() -> None:
    assert library_verdicts(MISSING) == every(MISSING)
    assert library_verdicts(Layers(problem="broken")) == FrozenOrderedDict.of({
        "core": Verdict(status=Failed(reason=Reason(text="broken"))),
        "api": UNDESCRIBED,
    })
    assert library_verdicts(Layers()) == every(NO_LIBRARIES)
    assert library_verdicts(Layers(libraries=LIBRARIES)) == FrozenOrderedDict()


def test_a_failed_flaky_listing_carries_the_run_findings() -> None:
    stale = Verdict(
        status=Failed(reason=Reason(text="listing failed")),
        findings=FrozenList((LISTED,)),
    )
    assert nextest_verdict(
        (RUN,), stale=stale, stability=NextestStability.FLAKY
    ) == Verdict(
        status=Failed(reason=Reason(text="listing failed")),
        findings=FrozenList((RUN, LISTED)),
    )
    skipped = Verdict(status=Skipped(reason=Reason(text="no exceptions")))
    assert (
        nextest_verdict((), stale=skipped, stability=NextestStability.STABLE)
        == skipped
    )


def test_a_passed_run_is_flaky_only_when_retried() -> None:
    passed = Verdict(status=Passed(), findings=FrozenList((LISTED,)))
    assert nextest_verdict(
        (RUN,), stale=passed, stability=NextestStability.STABLE
    ) == Verdict(
        status=Passed(),
        findings=FrozenList((RUN,)),
    )
    assert nextest_verdict(
        (RUN,), stale=passed, stability=NextestStability.FLAKY
    ) == Verdict(
        status=Flaky(),
        findings=FrozenList((RUN,)),
    )
