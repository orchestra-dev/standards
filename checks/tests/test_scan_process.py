from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from librarian.core.digests import blob_id
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.shell.isolation import LAUNCHER
from standards_testkit.fakes import Spy
from standards_testkit.helpers import PINS
from standards_testkit.shells import context, faked, log
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, Ok
lazy from std.collections import OrderedSequence, OrderedSet
lazy from std.result import Result

from checks.base import ast_grep
from checks.languages.scanning import (
    ItemMatching,
    Scan,
    scan_report,
)
from checks.plan.declaration import SEPARATE_STREAMS, Finished
from checks.plan.verdicts import FAILED, NOT_STARTED
from checks.runtime.isolation import project_sources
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
    return (
        scan_report(
            given,
            report_suffix="one",
            scan=scan,
            selected=ast_grep.WITHOUT_ITEMS,
        )
        > runtime.run
    )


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


def test_workspace_copies_only_verified_files_under_real_directories(
    given: Context,
) -> None:
    inside = PurePosixPath("src/nested/empty.ts")
    outside = PurePosixPath("outside.ts")
    source = given.project / inside
    source.parent.mkdir()
    _ = source.write_bytes(b"")
    expected = FrozenOrderedDict[PurePosixPath, str]((
        (TARGET, blob_id(SOURCE.encode())),
        (inside, blob_id(b"")),
        (outside, blob_id(b"other\n")),
    ))
    folder = given.project.parent / "private"

    def project() -> Result[bool, OSError]:
        return (
            project_sources(given.project, folder=folder, expected=expected)
            > runtime.run
        )

    assert project() == Ok(True)
    assert (folder / TARGET).read_text() == SOURCE
    assert (folder / inside).read_bytes() == b""
    assert (folder / outside).read_text() == "other\n"
    assert not (folder / "empty.ts").exists()
    assert not (folder / ".git").exists()
    _ = (folder / TARGET).write_text("owned\n")
    assert isinstance(project(), Err)
    assert (folder / TARGET).read_text() == "owned\n"


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("../outside.ts"),
        PurePosixPath("/outside.ts"),
        PurePosixPath(),
    )),
)
def test_workspace_rejects_paths_outside_the_project(
    given: Context,
    path: PurePosixPath,
) -> None:
    folder = given.project.parent / "private"
    requested = FrozenOrderedDict[PurePosixPath, str]((
        (path, blob_id(b"other\n")),
    ))
    result = (
        project_sources(
            given.project,
            folder=folder,
            expected=requested,
        )
        > runtime.run
    )
    assert result == Ok(False)
    assert not folder.exists()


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
