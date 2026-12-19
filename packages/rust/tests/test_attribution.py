from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.values import Failed, Finding, Passed, Verdict
from checks.runtime.markup import decode_xml
from standards_testkit.helpers import ok
from std.collections import FrozenList, FrozenOrderedDict

from standards_rust.rules.attribution import Evidence, analysis_findings, passed
from tests.texts import cargo_known, read_metadata

ROOT: Final = "/work"


def member(
    name: str,
    *dependencies: str,
    source: str = "",
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "name": name,
        "manifest_path": f"{ROOT}/crates/{name}/Cargo.toml",
        "targets": FrozenList((
            FrozenOrderedDict.of({
                "src_path": f"{ROOT}/{source}",
                "kind": FrozenList(("bin",)),
            }),
        ))
        if source
        else FrozenList(),
        "dependencies": FrozenList((
            FrozenOrderedDict.of({"name": "serde", "path": None}),
            *(
                FrozenOrderedDict.of({
                    "name": dependency,
                    "path": f"{ROOT}/crates/{dependency}",
                })
                for dependency in dependencies
            ),
        )),
    })


METADATA: Final = dumps(
    FrozenOrderedDict.of({
        "workspace_root": ROOT,
        "packages": FrozenList((
            member("proto"),
            member("client", "proto"),
            member("home"),
            member("app", "client", source="web/rust-target.inc"),
        )),
    }),
    default=dict,
)
SELECTED: Final = ("proto", "client", "home", "app")
STALE: Final = Finding(
    rule="stale-exception",
    message="(x, box) matches no finding",
    path=PurePosixPath("exceptions.toml"),
)


def artifact(name: str) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": f"{ROOT}/crates/{name}/Cargo.toml",
            "target": FrozenOrderedDict.of({
                "kind": FrozenList(("lib",)),
                "name": name,
            }),
            "fresh": True,
        }),
        default=dict,
    )


def message(source: str, level: str = "error") -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-message",
            "target": FrozenOrderedDict.of({"src_path": source}),
            "message": FrozenOrderedDict.of({
                "message": "x",
                "level": level,
                "spans": FrozenList(),
            }),
        }),
        default=dict,
    )


def failed(name: str) -> str:
    return message(f"{ROOT}/crates/{name}/src/lib.rs")


def built(*names: str, messages: Iterable[str] = ()) -> str:
    finished = dumps(
        FrozenOrderedDict.of({"reason": "build-finished", "success": False}),
        default=dict,
    )
    return "".join(
        f"{line}\n" for line in (*map(artifact, names), *messages, finished)
    )


EVERY: Final = built(*SELECTED)


def evidence(
    records: str = "",
    findings: Iterable[Finding] | None = None,
    tests: str | None = None,
    undocumented: Iterable[str] = (),
) -> Evidence:
    return Evidence(
        built=records,
        records=cargo_known(records),
        findings=FrozenList(findings) if findings is not None else None,
        tests=ok(decode_xml(tests)) if tests is not None else None,
        undocumented=FrozenList(undocumented),
    )


def attributed(
    check: str,
    status: str,
    given: Evidence,
    selected: Iterable[str] = SELECTED,
    metadata: str = METADATA,
) -> FrozenList[str]:
    return FrozenList(
        ok(
            passed(
                check,
                status=status,
                evidence=given,
                selected=FrozenList(selected),
                metadata=read_metadata(metadata),
            ),
        )
    )


def case(name: str, *outcomes: str) -> str:
    inner = "".join(f'<{outcome} message="no"/>' for outcome in outcomes)
    return f'<testcase name="{name}">{inner}</testcase>'


def junit(**suites: str) -> str:
    rows = "".join(
        f'<testsuite name="{name.replace("__", "::")}">{cases}</testsuite>'
        for name, cases in suites.items()
    )
    return f'<testsuites name="nextest-run">{rows}</testsuites>'


NEXTEST: Final = junit(
    proto=case("tests::round_trip"),
    client__wire=case("tests::encodes", "failure"),
    home=case("tests::waits", "error"),
    app=case("tests::flaky", "flakyFailure"),
)


def test_a_passing_run_passes_every_selected_package() -> None:
    for check in ("lint", "core", "api", "test", "other"):
        assert attributed(check, "0", evidence()) == SELECTED


def test_a_package_that_does_not_compile_fails_with_its_dependents() -> None:
    records = built("home", messages=(failed("proto"),))
    assert attributed("lint", "1", evidence(records)) == ("home",)
    every = built(*SELECTED, messages=(failed("proto"),))
    assert attributed("lint", "1", evidence(every)) == ("home",)


def test_failing_tests_fail_only_their_package() -> None:
    assert attributed("test", "1", evidence(tests=NEXTEST)) == ("proto", "app")


def test_a_test_run_without_a_report_records_nothing() -> None:
    assert attributed("test", "1", evidence()) == ()


def test_a_failed_test_outside_the_workspace_records_nothing() -> None:
    report = junit(proto=case("a"), libc=case("b", "failure"))
    assert attributed("test", "1", evidence(tests=report)) == ()


def test_an_error_outside_every_package_fails_them_all() -> None:
    registry = message("/home/u/.cargo/registry/src/serde-1.0.0/src/lib.rs")
    records = built("home", messages=(failed("proto"), registry))
    assert attributed("lint", "1", evidence(records)) == ()


def test_a_warning_fails_no_package() -> None:
    warned = message(f"{ROOT}/crates/home/src/lib.rs", "warning")
    records = built(*SELECTED, messages=(warned, failed("client")))
    assert attributed("lint", "1", evidence(records)) == ("proto", "home")


def test_an_unexplained_failure_with_every_package_built_fails_them_all() -> (
    None
):
    assert attributed("lint", "1", evidence(EVERY)) == ()
    assert attributed("lint", "1", evidence()) == ()


def test_a_package_cargo_never_reached_is_not_credited() -> None:
    records = built("proto", "client")
    assert attributed("lint", "1", evidence(records)) == ("proto", "client")
    reached = built("proto", "home")
    assert attributed("lint", "1", evidence(reached)) == ("proto", "home")


def test_only_selected_packages_pass() -> None:
    records = built("home", messages=(failed("proto"),))
    assert attributed("lint", "1", evidence(records), ("home", "app")) == (
        "home",
    )
    assert attributed("lint", "1", evidence(records), ("app",)) == ()


def test_a_finding_of_an_analysis_that_finished_fails_its_package() -> None:
    found = (
        Finding(
            rule="box",
            message="uses Box",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=12,
        ),
    )
    rest = ("proto", "client", "app")
    assert attributed("core", "1", evidence(EVERY, found)) == rest
    absolute = (
        Finding(
            rule="api",
            message="x",
            path=PurePosixPath(f"{ROOT}/crates/home/src/lib.rs"),
            line=1,
        ),
    )
    assert attributed("api", "1", evidence(findings=absolute)) == rest


def test_an_analysis_that_did_not_finish_records_nothing() -> None:
    for check in ("core", "api"):
        assert attributed(check, "1", evidence(EVERY)) == ()


def test_a_stale_exception_records_nothing() -> None:
    found = (
        Finding(
            rule="box",
            message="x",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=1,
        ),
        STALE,
    )
    assert attributed("api", "1", evidence(findings=found)) == ()


def test_the_core_credits_only_the_libraries_it_built() -> None:
    found = (
        Finding(
            rule="box",
            message="x",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=12,
        ),
    )
    records = built("proto", "home")
    assert attributed("core", "1", evidence(records, found)) == ("proto",)


def test_a_library_the_core_did_not_build_fails() -> None:
    records = built("proto", "client", "app", messages=(failed("home"),))
    assert attributed(
        "core",
        "1",
        evidence(records, ()),
        ("proto", "home"),
    ) == ("proto",)


def test_a_finding_outside_every_package_fails_them_all() -> None:
    found = (
        Finding(
            rule="box",
            message="x",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=12,
        ),
        Finding(rule="box", message="y", path=PurePosixPath("Cargo.toml")),
    )
    assert attributed("core", "1", evidence(EVERY, found)) == ()


def test_a_package_that_cannot_be_documented_fails_with_its_dependents() -> (
    None
):
    given = evidence(findings=(), undocumented=("client",))
    assert attributed("api", "1", given) == ("proto", "home")


def test_a_check_without_evidence_records_nothing_when_it_fails() -> None:
    records = built(*SELECTED, messages=(failed("home"),))
    assert attributed("other", "1", evidence(records)) == ()


def test_a_dependency_s_artifact_reaches_no_root_package() -> None:
    metadata = dumps(
        FrozenOrderedDict.of({
            "workspace_root": ROOT,
            "packages": FrozenList((
                FrozenOrderedDict.of({
                    "name": "tool",
                    "manifest_path": f"{ROOT}/Cargo.toml",
                }),
                FrozenOrderedDict.of({
                    "name": "lib",
                    "manifest_path": f"{ROOT}/lib/Cargo.toml",
                }),
            )),
        }),
        default=dict,
    )
    registry = dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": "/home/u/.cargo/registry/src/syn-3.0.10/Cargo.toml",
        }),
        default=dict,
    )
    lib = dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": f"{ROOT}/lib/Cargo.toml",
        }),
        default=dict,
    )
    error = message(f"{ROOT}/lib/src/lib.rs")
    given = evidence(f"{registry}\n{lib}\n{error}\n")
    assert attributed("lint", "1", given, ("tool", "lib"), metadata) == ()


def test_the_root_package_s_artifact_reaches_it() -> None:
    metadata = dumps(
        FrozenOrderedDict.of({
            "workspace_root": ROOT,
            "packages": FrozenList((
                FrozenOrderedDict.of({
                    "name": "tool",
                    "manifest_path": f"{ROOT}/Cargo.toml",
                }),
                FrozenOrderedDict.of({
                    "name": "lib",
                    "manifest_path": f"{ROOT}/lib/Cargo.toml",
                }),
            )),
        }),
        default=dict,
    )
    artifacts = "".join(
        dumps(
            FrozenOrderedDict.of({
                "reason": "compiler-artifact",
                "manifest_path": path,
            }),
            default=dict,
        )
        + "\n"
        for path in (f"{ROOT}/Cargo.toml", f"{ROOT}/lib/Cargo.toml")
    )
    given = evidence(f"{artifacts}{message(f'{ROOT}/lib/src/lib.rs')}\n")
    assert attributed("lint", "1", given, ("tool", "lib"), metadata) == (
        "tool",
    )


def test_a_failure_outside_the_selected_packages_records_nothing() -> None:
    records = built(*SELECTED, messages=(failed("home"),))
    assert attributed("lint", "1", evidence(records), ("proto", "client")) == ()


ROOTED: Final = dumps(
    FrozenOrderedDict.of({
        "workspace_root": ROOT,
        "packages": FrozenList((
            FrozenOrderedDict.of({
                "name": "tool",
                "manifest_path": f"{ROOT}/Cargo.toml",
            }),
            FrozenOrderedDict.of({
                "name": "lib",
                "manifest_path": f"{ROOT}/lib/Cargo.toml",
            }),
        )),
    }),
    default=dict,
)


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("/elsewhere/src/lib.rs"),
        PurePosixPath("../elsewhere/src/lib.rs"),
        PurePosixPath("C:/src/lib.rs"),
    )),
)
def test_a_finding_outside_the_workspace_records_nothing(
    path: PurePosixPath,
) -> None:
    given = evidence(
        findings=(Finding(rule="api", message="x", path=path, line=1),),
    )
    assert attributed("api", "1", given, ("tool", "lib"), ROOTED) == ()


def test_a_finding_without_a_path_records_nothing() -> None:
    found = (
        Finding(
            rule="box",
            message="x",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=1,
        ),
        Finding(rule="box", message="y"),
    )
    assert attributed("api", "1", evidence(findings=found)) == ()


def test_a_failed_test_outside_the_workspace_hides_the_others() -> None:
    report = junit(proto=case("a", "failure"), libc=case("b", "failure"))
    assert attributed("test", "1", evidence(tests=report)) == ()


def test_only_a_finished_analysis_has_findings() -> None:
    found = FrozenList((
        Finding(
            rule="box",
            message="x",
            path=PurePosixPath("crates/home/src/lib.rs"),
            line=1,
        ),
    ))
    assert analysis_findings(None) is None
    assert analysis_findings(Verdict(status=Failed())) is None
    assert analysis_findings(Verdict(status=Passed())) == ()
    assert analysis_findings(Verdict(status=Failed(), findings=found)) == found


def test_surviving_mutants_fail_only_the_package_that_owns_them() -> None:
    survivor = Finding(
        rule="cargo-mutants:missed",
        message="x",
        path=PurePosixPath("crates/proto/src/lib.rs"),
    )
    assert attributed("mutation", "1", evidence(findings=(survivor,))) == (
        "client",
        "home",
        "app",
    )
    outside = Finding(
        rule="cargo-mutants:missed",
        message="x",
        path=PurePosixPath("../elsewhere.rs"),
    )
    assert not attributed("mutation", "1", evidence(findings=(outside,)))
    assert not attributed("mutation", "1", evidence(findings=(survivor, STALE)))
    assert not attributed("mutation", "1", evidence())
