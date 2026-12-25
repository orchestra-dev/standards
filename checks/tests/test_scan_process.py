from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.core.verification import LocalCheck
from librarian.shell.isolation import LAUNCHER
from librarian.shell.process_inputs import process_store
from standards_testkit.fakes import Spy
from standards_testkit.helpers import PINS, entry, ok
from standards_testkit.shells import context, faked, log
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, Ok
lazy from librarian.core.verification import LocalBinding
lazy from std.collections import OrderedSequence, OrderedSet
lazy from std.result import Result

from checks.base import ast_grep
from checks.base.values import Failed
from checks.languages.scanning import (
    ItemMatching,
    Scan,
    scan_report,
    scanned,
    validate_scans,
)
from checks.plan.declaration import SEPARATE_STREAMS, Finished
from checks.plan.verdicts import FAILED, NOT_STARTED
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context, Invocation

CONFIG: Final = "ruleDirs: [rules]\n"
TARGET: Final = PurePosixPath("src/main.ts")
SOURCE: Final = "answer\n"
SHIPPED: Final = FrozenOrderedSet[str](("one", "item"))
LOADED: Final = (
    b"sg: entity|rule|one: finalSeverity=Error\n"
    b"sg: summary|rule: effectiveRuleCount=1,skippedRuleCount=1\n"
)
VISITED: Final = (
    b"sg: entity|file|src/main.ts: language=TypeScript,appliedRuleCount=1\n"
    b"sg: summary|file: scannedFileCount=1,skippedFileCount=0\n"
)
TRACE: Final = VISITED + LOADED
HOST: Final = FrozenOrderedDict[str, str]((("LOCAL_SETTING", "caller"),))
PROFILE: Final = ProcessProfile(isolation=Isolation.NAMESPACES)
VERSION: Final = Finished(
    status=0, stdout=f"ast-grep {PINS.AST_GREP}\n".encode()
)
LINKED: Final = Finished(
    status=0,
    stdout=(
        b"\tlinux-vdso.so.1 (0xabc)\n"
        b"\tlibc.so.6 => /lib/example/libc.so.6 (0xdef)\n"
        b"\t/lib64/ld-linux-x86-64.so.2 => /usr/bin/ld.so (0x123)\n"
    ),
)


@pytest.fixture
def given(tmp_path: Path) -> Context:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            str(TARGET): SOURCE,
            "outside.ts": "other\n",
            "empty.ts": "",
        }),
    )
    tracked(root)
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "system/lib/example/libc.so.6": "library",
            "system/usr/bin/ld.so": "loader",
            "sgconfig.yml": CONFIG,
            "rules/one.yml": "id: one\n",
            "rules/item.yml": "id: item\n",
        }),
    )
    return replace(context(root, environment=HOST), process=PROFILE)


def result(
    given: Context,
    *,
    shipped: OrderedSet[str] | None = SHIPPED,
    path: PurePosixPath = TARGET,
) -> Result[str, Verdict]:
    scan = Scan(
        config=given.project.parent / "sgconfig.yml",
        files=FrozenOrderedSet((path,)),
        item_matching=ItemMatching.NAMED,
        shipped=FrozenOrderedSet(shipped) if shipped is not None else None,
    )
    command = scan.command(ast_grep.WITHOUT_ITEMS)
    checked = replace(
        given,
        tools=replace(given.tools, system_root=given.project.parent / "system"),
    )
    output = scan_report(checked, report_suffix="one", scan=command)
    match output > runtime.run:
        case Ok(report):
            return Ok(report.text)
        case failure:
            return Err(failure.error)


def projected(
    arguments: OrderedSequence[str],
    *,
    target: str = "/work",
) -> Path:
    after = iter(arguments)
    for flag in after:
        if flag != "--ro-bind":
            continue
        source = next(after)
        if next(after) == target:
            return Path(source)
    message = "the command needs a private project"
    raise AssertionError(message)


def assert_private(request: Invocation) -> None:
    assert request.env.get("HOME") == "/scratch/home"
    assert request.env.get("PATH") == "/tools"
    assert "LOCAL_SETTING" not in request.env
    assert request.streams == SEPARATE_STREAMS
    assert "--unshare-all" in request.argv
    assert "--bind" not in request.argv
    assert "/lib" not in request.argv
    assert "/lib64" not in request.argv
    assert "/lib/example/libc.so.6" in request.argv
    assert "/lib64/ld-linux-x86-64.so.2" in request.argv
    library = projected(request.argv, target="/lib/example/libc.so.6")
    assert library.read_text() == "library"
    assert (
        projected(
            request.argv, target="/lib64/ld-linux-x86-64.so.2"
        ).read_text()
        == "loader"
    )
    root = projected(request.argv)
    assert (root / TARGET).read_text() == SOURCE
    assert not (root / "outside.ts").exists()
    assert not (root / ".git").exists()
    assert not (root / "resources").exists()


def assert_rules(request: Invocation) -> None:
    rules = projected(request.argv, target="/rules")
    assert (rules / "sgconfig.yml").read_text() == CONFIG
    assert (rules / "rules/one.yml").read_text() == "id: one\n"
    assert not (rules / "rules/other.yml").exists()
    assert not (rules / "utils").exists()
    assert not (rules / "project").exists()


def assert_discovery(request: Invocation) -> None:
    assert request.argv[-4:] == (
        "/usr/bin/ld.so",
        "--inhibit-cache",
        "--list",
        "/tools/program",
    )
    assert request.cwd == "/"
    assert "LOCAL_SETTING" not in request.env
    assert request.output is None
    assert "--unshare-all" in request.argv
    assert "/work" not in request.argv
    assert not any(path.startswith("/rules") for path in request.argv)


def change_inputs(project: Path) -> None:
    _ = (project / TARGET).write_text("editing\n")
    _ = (project.parent / "rules/one.yml").write_text("changed\n")
    _ = (project.parent / "rules/other.yml").write_text("more\n")
    _ = (project.parent / "sgconfig.yml").write_text("changed\n")


def assert_launch(
    discovery: Invocation,
    probe: Invocation,
    started: Invocation,
) -> None:
    assert_discovery(discovery)
    assert discovery.env == probe.env == started.env
    assert str(projected(started.argv)) not in discovery.argv
    assert str(projected(started.argv, target="/rules")) not in discovery.argv
    assert probe.argv[:-2] == started.argv[: len(probe.argv) - 2]
    assert not projected(started.argv).exists()
    assert not projected(started.argv, target="/rules").exists()


def test_only_the_planned_file_reaches_the_child_and_is_removed_after_use(
    given: Context,
) -> None:
    calls = Spy[Invocation]()

    def command(request: Invocation) -> Finished:
        calls.record(request)
        if "--list" in request.argv:
            return LINKED
        assert_private(request)
        assert_rules(request)
        if "--version" in request.argv:
            change_inputs(given.project)
            return VERSION
        assert "--inspect=entity" in request.argv
        assert "/rules/sgconfig.yml" in request.argv
        assert str(TARGET) in request.argv
        return Finished(status=1, stdout=b"finding\n", stderr=TRACE)

    checked = replace(given, tools=faked(command))
    assert result(checked) == Ok("finding\n")
    discovery, probe, started = calls.seen()
    assert_launch(discovery, probe, started)
    assert str(given.project) not in discovery.argv
    assert "process inputs " in log(checked, check="rules")
    assert "native_inputs" not in log(checked, check="rules")
    assert "process namespaces" in log(checked, check="rules")
    assert "clock" in log(checked, check="rules")


@pytest.mark.parametrize(
    "loader",
    FrozenList((
        Finished(status=NOT_STARTED),
        replace(LINKED, status=1),
        replace(LINKED, stderr=b"warning"),
        Finished(status=0, stdout=b"libc.so.6 => not found\n"),
    )),
)
def test_discovery_failure_leaves_one_fresh_host_invocation(
    given: Context,
    loader: Finished,
) -> None:
    calls = Spy[str]()

    def command(request: Invocation) -> Finished:
        program, *_ = request.argv
        calls.record(program)
        if "--list" in request.argv:
            return loader
        return host_scan(request)

    checked = replace(given, tools=faked(command))
    assert result(checked) == Ok("")
    assert calls.seen() == (str(LAUNCHER), "uvx")
    assert "process host" in log(checked, check="rules")


@pytest.mark.parametrize(
    "refusal",
    FrozenList((
        Finished(status=NOT_STARTED),
        Finished(status=1),
        Finished(status=0, stdout=b"unexpected"),
    )),
)
def test_failed_probe_leaves_one_fresh_host_invocation(
    given: Context,
    refusal: Finished,
) -> None:
    calls = Spy[str]()

    def command(request: Invocation) -> Finished:
        program, *_ = request.argv
        calls.record(program)
        if "--list" in request.argv:
            return LINKED
        if program == str(LAUNCHER):
            assert "--version" in request.argv
            return refusal
        assert request.env == HOST
        return Finished(status=0, stderr=TRACE)

    checked = replace(given, tools=faked(command))
    assert result(checked) == Ok("")
    assert calls.seen() == (str(LAUNCHER), str(LAUNCHER), "uvx")
    message = log(checked, check="rules")
    assert "namespace isolation is unavailable" in message
    assert "environment" in message
    assert "network" in message


@pytest.mark.parametrize(
    "failure",
    FrozenList((
        Finished(status=1, stderr=b"setup failed"),
        Finished(status=0),
        Finished(status=1, stderr=TRACE),
        Finished(status=0, stderr=TRACE.replace(b"main.ts", b"other.ts")),
        Finished(status=0, stderr=TRACE.replace(b"|one:", b"|other:")),
        Finished(status=0, stderr=TRACE.removesuffix(LOADED)),
        Finished(status=-9, stderr=TRACE),
        Finished(status=3, stdout=b"partial", stderr=TRACE),
    )),
)
def test_failed_child_never_runs_again_on_the_host(
    given: Context,
    failure: Finished,
) -> None:
    calls = Spy[str]()

    def command(request: Invocation) -> Finished:
        program, *_ = request.argv
        calls.record(program)
        if "--list" in request.argv:
            return LINKED
        return VERSION if "--version" in request.argv else failure

    checked = replace(given, tools=faked(command))
    assert result(checked) == Err(FAILED)
    assert calls.seen() == (str(LAUNCHER), str(LAUNCHER), str(LAUNCHER))


def host_scan(request: Invocation) -> Finished:
    if "--list" in request.argv:
        assert_discovery(request)
        return LINKED
    program, *_ = request.argv
    assert program == "uvx"
    assert request.env == HOST
    return Finished(status=0, stderr=TRACE)


@pytest.mark.parametrize(
    "missing", FrozenList(("/usr/bin/bwrap", "/usr/bin/ld.so"))
)
def test_missing_launcher_or_loader_needs_no_probe(
    given: Context,
    missing: str,
) -> None:
    checked = replace(given, tools=faked(host_scan, missing))
    assert result(checked) == Ok("")
    assert "process host" in log(checked, check="rules")


@pytest.mark.parametrize(
    "relative",
    FrozenList(("sgconfig.yml", "rules", "rules/one.yml", "utils/helper.yml")),
)
def test_linked_rule_inputs_use_one_fresh_host_scan(
    given: Context,
    relative: str,
) -> None:
    root = given.project.parent
    _ = (root / "sgconfig.yml").write_text(CONFIG + "utilDirs: [utils]\n")
    (root / "utils").mkdir()
    _ = (root / "utils/helper.yml").write_text("id: helper\n")
    original = root / relative
    moved = original.rename(root / "linked")
    original.symlink_to(moved, target_is_directory=moved.is_dir())
    checked = replace(given, tools=faked(host_scan))
    assert result(checked) == Ok("")
    assert log(checked, check="rules").count("process host") == 1


def test_unplanned_rule_file_prevents_projection(given: Context) -> None:
    _ = (given.project.parent / "rules/other.yml").write_text("id: other\n")
    checked = replace(given, tools=faked(host_scan))
    assert result(checked) == Ok("")
    assert "process host" in log(checked, check="rules")


def test_workspace_refuses_linked_sources_even_when_their_bytes_match(
    given: Context,
) -> None:
    source = given.project / TARGET
    real = source.rename(given.project / "renamed.ts")
    source.symlink_to(real)
    checked = replace(given, tools=faked(host_scan))
    assert result(checked) == Ok("")
    assert log(checked, check="rules").count("process host") == 1


def test_source_drift_and_symlinked_parents_are_never_projected(
    given: Context,
) -> None:
    checked = replace(given, tools=faked(host_scan))
    source = checked.project / TARGET
    _ = source.write_text("other\n")
    assert result(checked) == Ok("")
    _ = source.write_text(SOURCE)
    directory = source.parent
    moved = directory.rename(checked.project.parent / "linked")
    directory.symlink_to(moved, target_is_directory=True)
    assert result(checked) == Ok("")
    assert log(checked, check="rules").count("process host") == 2


@pytest.mark.parametrize(
    "mode", FrozenList((Isolation.HOST, Isolation.TRACKED_TREE))
)
def test_an_unisolated_scan_never_probes_the_installed_runtime(
    given: Context,
    mode: Isolation,
) -> None:
    def command(request: Invocation) -> Finished:
        assert "--list" not in request.argv
        assert "--version" not in request.argv
        assert "--inspect=entity" not in request.argv
        return host_scan(request)

    profile = ProcessProfile(isolation=mode)
    checked = replace(given, tools=faked(command), process=profile)
    assert result(checked) == Ok("")


def test_a_project_rule_and_an_external_run_keep_the_original_invocation(
    given: Context,
) -> None:
    def command(request: Invocation) -> Finished:
        assert "--inspect=entity" not in request.argv
        return host_scan(request)

    checked = replace(given, tools=faked(command))
    assert result(checked, shipped=None) == Ok("")
    assert result(replace(checked, process=None)) == Ok("")
    assert "process " not in log(checked, check="rules")


def test_unknown_rule_config_and_other_tool_versions_execute_fresh(
    given: Context,
) -> None:
    checked = replace(given, tools=faked(host_scan))
    unknown = replace(
        checked, pins=replace(checked.pins, AST_GREP="unavailable")
    )
    assert result(unknown) == Ok("")
    config = checked.project.parent / "sgconfig.yml"
    for text in (
        "ruleDirs: [../other]\n",
        CONFIG + "customLanguages: {}\n",
        "[",
    ):
        _ = config.write_text(text)
        assert result(checked) == Ok("")
    assert log(checked, check="rules").count("process host") == 4


def test_empty_tracked_file_can_be_reported_as_empty(given: Context) -> None:
    def command(request: Invocation) -> Finished:
        if "--list" in request.argv:
            return LINKED
        if "--version" in request.argv:
            return VERSION
        return Finished(
            status=0,
            stderr=b"sg: summary|file: scannedFileCount=1,skippedFileCount=1\n"
            + LOADED,
        )

    checked = replace(given, tools=faked(command))
    assert result(checked, path=PurePosixPath("empty.ts")) == Ok("")
    assert result(checked) == Err(FAILED)


def declared(given: Context) -> FrozenList[Scan]:
    return FrozenList((
        Scan(
            config=given.project.parent / "sgconfig.yml",
            files=FrozenOrderedSet((TARGET,)),
            item_matching=ItemMatching.NAMED,
        ),
    ))


def local_context(given: Context) -> Context:
    def command(request: Invocation) -> Finished:
        if "--list" in request.argv:
            return LINKED
        if "--version" in request.argv:
            return VERSION
        if "--filter" in request.argv:
            return Finished(status=0, stderr=TRACE.replace(b"|one:", b"|item:"))
        return Finished(status=0, stderr=TRACE)

    root = given.project.parent / "system"
    tools = replace(faked(command), system_root=root)
    return replace(
        given,
        local=LocalCheck("typescript rules"),
        tools=tools,
    )


def validated(given: Context) -> LocalBinding | None:
    def discover(request: Invocation) -> Finished:
        assert_discovery(request)
        return LINKED

    tools = replace(faked(discover), system_root=given.tools.system_root)
    verify = replace(given, process=None, tools=tools)
    work = validate_scans(verify, scans=declared, selected=FrozenList())
    return ok(work > runtime.run)


def test_verification_rechecks_tool_resources_without_running_the_scan(
    given: Context,
) -> None:
    root = given.project.parent
    write(
        root,
        files=FrozenOrderedDict.of({
            "sgconfig.yml": CONFIG + "utilDirs: [utils]\n",
            "utils/helper.yml": "id: helper\n",
        }),
    )
    local = local_context(given)
    work = scanned(local, scans=declared, selected=FrozenList())
    verdict = ok(work > runtime.run)
    assert verdict.local is not None
    assert validated(local) == verdict.local
    _ = (root / "unrelated.ts").write_text("change")
    assert validated(local) == verdict.local
    for name in (
        "system/lib/example/libc.so.6",
        "system/usr/bin/ld.so",
        "rules/one.yml",
        "utils/helper.yml",
    ):
        path = root / name
        original = path.read_bytes()
        _ = path.write_bytes(b"x" * len(original))
        assert validated(local) is None
        _ = path.write_bytes(original)
        assert validated(local) == verdict.local
    _ = (root / "utils/new.yml").write_text("id: new\n")
    assert validated(local) is None
    (root / "utils/new.yml").unlink()
    assert validated(local) == verdict.local


def test_damaged_evidence_invalidates_an_unchanged_scan(given: Context) -> None:
    local = local_context(given)
    work = scanned(local, scans=declared, selected=FrozenList())
    verdict = ok(work > runtime.run)
    assert verdict.local is not None
    assert validated(local) == verdict.local
    store = process_store(given.project, check=local.local)
    assert store is not None
    _ = store.location.path.write_bytes(b"broken")
    assert validated(local) is None


def with_named_exception(given: Context) -> Context:
    path = given.project / "exceptions.toml"
    text = entry(str(TARGET), rule="one") + "names = ['apply']\n"
    _ = path.write_text(text)
    tracked(given.project)
    return local_context(given)


def test_named_exception_requires_both_scans_and_no_host_fallback(
    given: Context,
) -> None:
    local = with_named_exception(given)
    path = local.project / "exceptions.toml"
    text = path.read_text()
    work = scanned(local, scans=declared, selected=FrozenList())
    verdict = ok(work > runtime.run)
    assert verdict.local is not None
    assert log(local, check="rules").count("process inputs ") == 2
    assert validated(local) == verdict.local
    _ = path.write_text("")
    assert validated(local) is None
    _ = path.write_text(text)
    assert validated(local) == verdict.local
    fresh = replace(local, tools=faked(host_scan), process=None)
    unbound = scanned(fresh, scans=declared, selected=FrozenList())
    assert ok(unbound > runtime.run).local is None
    assert validated(local) is None


def test_a_change_to_the_private_copy_invalidates_the_scan_without_retry(
    given: Context,
) -> None:
    calls = Spy[str]()

    def command(request: Invocation) -> Finished:
        if "--list" in request.argv:
            return LINKED
        if "--version" in request.argv:
            return VERSION
        program, *_ = request.argv
        calls.record(program)
        _ = (projected(request.argv) / "late.ts").write_text("injected")
        return Finished(status=0, stderr=TRACE)

    checked = replace(given, tools=faked(command))
    assert result(checked) == Err(FAILED)
    assert calls.seen() == (str(LAUNCHER),)
    assert "private process inputs changed" in log(checked, check="rules")


def test_a_sealed_scan_cannot_pass_with_an_unwritable_proof(
    given: Context,
) -> None:
    local = local_context(given)
    store = process_store(local.project, check=local.local)
    assert store is not None
    store.location.path.mkdir(parents=True)
    work = scanned(local, scans=declared, selected=FrozenList())
    verdict = ok(work > runtime.run)
    assert isinstance(verdict.status, Failed)
    assert verdict.local is None
    assert "could not save the local rule process inputs" in log(
        local, check="rules"
    )


def test_two_scans_share_the_runtime_and_validate_it_after_the_last_scan(
    given: Context,
) -> None:
    calls = Spy[Path]()
    discoveries = Spy[Invocation]()

    def command(request: Invocation) -> Finished:
        if "--list" in request.argv:
            discoveries.record(request)
            return LINKED
        if "--version" in request.argv:
            return VERSION
        source = projected(request.argv, target="/tools/ast-grep")
        calls.record(source)
        if "--filter" in request.argv:
            source.unlink()
            return Finished(status=0, stderr=TRACE.replace(b"|one:", b"|item:"))
        return Finished(status=0, stderr=TRACE)

    local = with_named_exception(given)
    tools = replace(faked(command), system_root=local.tools.system_root)
    work = scanned(
        replace(local, tools=tools), scans=declared, selected=FrozenList()
    )
    verdict = ok(work > runtime.run)
    assert isinstance(verdict.status, Failed)
    assert verdict.local is None
    assert len(discoveries.seen()) == 1
    standard, named = calls.seen()
    assert standard == named
    assert "private process inputs changed" in log(local, check="rules")
