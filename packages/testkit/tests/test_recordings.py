from pathlib import Path
from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.plan.declaration import Finished, Invocation, ProgramLookup, Tools
from standards_testkit.catalogued import Case, Recorded, fixture_files
from standards_testkit.fakes import Spy
from standards_testkit.helpers import PINS, ok
from standards_testkit.recorded import Recording, encoded, named
from standards_testkit.recordings import (
    CheckRun,
    Recorder,
    RuleReports,
    Watch,
    ast_grep,
    check_run,
    decoded,
    isolated,
    record,
    recorded,
    stale,
    statuses_of,
)
from standards_testkit.shells import AT_PINS, faked
from standards_testkit.worktrees import repository, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
from std.result import value

SOURCES: Final = FrozenOrderedDict.of({"src/a.py": "import os\n"})
CASE: Final = Case(
    rule="F401",
    check="lint",
    files=FrozenOrderedDict(fixture_files(SOURCES)),
    record="unused-import",
)


def recording(version: str) -> str:
    record = Recording(
        tools=FrozenOrderedDict.of({"OXLINT": version}),
        outputs=FrozenOrderedDict(),
    )
    return ok(
        encoded(
            record,
        )
    )


def test_a_recording_gives_each_output_with_its_status(tmp_path: Path) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "bitwise.json": (
                '{"tools": {"OXLINT": "1.0.0"}, "outputs":'
                ' {"oxlint.json": {"status": 1, "text": "{}"}}}'
            ),
        }),
    )

    assert recorded(tmp_path, name="bitwise") == FrozenOrderedDict.of({
        "oxlint.json": Recorded(text="{}", status=1),
    })
    assert recorded(tmp_path, name="missing") == EMPTY_MAPPING


def test_a_recording_of_tool_output_requires_a_tool_version(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "bitwise.json": (
                '{"tools": {}, "outputs":'
                ' {"oxlint.json": {"status": 1, "text": "{}"}}}'
            ),
        }),
    )

    with pytest.raises(
        ValueError, match="recorded tool output has no tool version"
    ):
        _ = recorded(tmp_path, name="bitwise")


def test_only_a_recording_made_with_another_version_is_stale(
    tmp_path: Path,
) -> None:
    pinned = PINS.OXLINT
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "old.json": recording("0.1"),
            "new.json": recording(pinned),
        }),
    )

    message = f"Standards pins OXLINT={pinned}; fix: run rec"

    assert FrozenList(stale(tmp_path, versions=PINS, command="rec")) == (
        f"old.json: recorded with OXLINT=0.1, but {message}",
    )


def ruffed(invocation: Invocation) -> Finished:
    *_, path, check = invocation.argv
    return Finished(status=1, stdout=f"{path} {check}".encode())


def test_watching_keeps_each_run_under_the_files_its_argv_names() -> None:
    watch = Watch(faked(ruffed))
    watched = watch.tools()
    argv = FrozenList(("ruff", "--output-format=json", "/l/ruff.json", "x"))
    done = value(
        watched.run(Invocation(argv=argv, cwd="/", env=FrozenOrderedDict()))
        > runtime.run
    )
    assert watch.seen == ((FrozenList(named(argv)), done),)
    assert (
        watched.locate(
            ProgramLookup(program="ruff", environment=FrozenOrderedDict()),
        )
        == "ruff"
    )
    texts = FrozenOrderedDict.of({
        "out.json": b"/l/ruff.json x",
        "none.json": b"",
    })
    assert statuses_of(watch.seen, texts=texts.items()) == FrozenOrderedDict.of({
        "out.json": 1,
        "ruff": 1,
        "json": 1,
        "ruff.json": 1,
        "x": 1,
    })


def test_watching_keeps_each_run_under_the_output_it_writes() -> None:
    watch = Watch(faked(ruffed))
    argv = FrozenList(("ast-grep", "scan", "x"))
    invocation = Invocation(
        argv=argv,
        cwd="/",
        env=FrozenOrderedDict(),
        output="/l/ast-grep-0.jsonl",
    )
    done = value(watch.tools().run(invocation) > runtime.run)
    texts = FrozenOrderedDict.of({"ast-grep-0.jsonl": b""})
    found = statuses_of(watch.seen, texts=texts.items())
    assert found.get("ast-grep-0.jsonl") == done.status


def test_the_language_runs_the_check_in_process_through_its_tools(
    tmp_path: Path,
) -> None:
    work = repository(tmp_path)
    write(work, files=FrozenOrderedDict.of({"pyproject.toml": "[project]\n"}))
    watch = Watch(AT_PINS)
    logs = check_run("python")(work, check="lint", tools=watch.tools())
    assert Path(logs).is_dir()
    assert any(names == ("uv", "--version") for names, _ in watch.seen)


def logging(tmp_path: Path, edit: str = "") -> CheckRun:
    def run_check(project: Path, check: str, tools: Tools) -> str:
        logs = tmp_path / "logs"
        logs.mkdir(exist_ok=True)
        argv = FrozenList(("ruff", f"{project}/src/a.py", check))
        done = value(
            tools.run(
                Invocation(
                    argv=argv, cwd=str(project), env=FrozenOrderedDict()
                ),
            )
            > runtime.run
        )
        _ = (logs / "ruff.json").write_bytes(done.stdout)
        write(
            project,
            files=FrozenOrderedDict.of({edit: "changed\n"})
            if edit
            else FrozenOrderedDict[str, str](),
        )
        return str(logs)

    return run_check


def test_recording_a_case_keeps_its_outputs_with_the_pinned_versions(
    tmp_path: Path,
) -> None:
    work = repository(tmp_path)
    prepared = Spy[Path]()

    def lay(case: Case) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict.of({
            "pyproject.toml": "[project]\n",
            **case.sources(),
        })

    recorder = Recorder(
        laid=lay,
        folder=work,
        outputs=FrozenOrderedDict((
            ("ruff.json", FrozenList(("RUFF",))),
            ("absent.json", FrozenList(("OXLINT",))),
        )),
        prepare=prepared.record,
        tools=faked(ruffed),
        projections=FrozenOrderedDict(),
    )

    names = record(
        recorder,
        cases=(
            amend(CASE, to(Case, rule="lint")),
            Case(rule="F401", check="lint"),
        ),
        scratch=tmp_path / "s",
        run_check=logging(tmp_path),
    )

    assert names == ("unused-import",)
    assert prepared.seen() == (tmp_path / "s/unused-import/project",)
    assert decoded((work / "unused-import.json").read_text()) == Recording(
        tools=FrozenOrderedDict.of({"RUFF": PINS.RUFF}),
        outputs=FrozenOrderedDict.of({
            "ruff.json": Recorded(status=1, text="/project/src/a.py lint"),
        }),
    )


def test_a_run_that_changes_a_tracked_file_fails_the_recording(
    tmp_path: Path,
) -> None:
    work = repository(tmp_path)

    recorder = Recorder(
        laid=Case.sources,
        folder=work,
        outputs=FrozenOrderedDict(),
        tools=faked(ruffed),
        projections=FrozenOrderedDict(),
    )

    with pytest.raises(RuntimeError, match=r"src/a\.py"):
        _ = record(
            recorder,
            cases=(CASE,),
            scratch=tmp_path / "s",
            run_check=logging(tmp_path, "src/a.py"),
        )


def test_ast_grep_projection_keeps_foreign_fields_inside_a_span() -> None:
    line = (
        '{"file":"example.py","message":"example","range":{'
        '"byteOffset":{"end":8,"start":2},"end":{"column":8,"line":1},'
        '"start":{"column":2,"line":1,"vendor":42}},'
        '"ruleId":"clock-read","severity":"error"}\n'
    )
    report = Recorded(text=line, status=1)
    assert ast_grep((report,), "clock-read") == report
    assert ast_grep((report,), "other") == Recorded(text="", status=0)


def test_a_missing_stream_does_not_prove_a_clean_rule() -> None:
    recording = Recording(
        tools=FrozenOrderedDict(), outputs=FrozenOrderedDict()
    )
    projection = RuleReports(
        names=FrozenList(("match.jsonl",)), select=ast_grep
    )
    with pytest.raises(ValueError, match=r"no match\.jsonl report"):
        _ = isolated(recording, case=CASE, projection=projection)


def test_an_unknown_rule_report_cannot_be_treated_as_a_whole_check() -> None:
    recording = Recording(
        tools=FrozenOrderedDict.of({"RUFF": PINS.RUFF}),
        outputs=FrozenOrderedDict.of({
            "ruff.json": Recorded(text="error", status=2)
        }),
    )
    with pytest.raises(ValueError, match="no report selection"):
        _ = isolated(recording, case=CASE, projection=None)
    assert (
        isolated(
            recording, case=amend(CASE, to(Case, rule="lint")), projection=None
        )
        == recording
    )


def test_a_missing_exit_status_cannot_turn_into_a_pass() -> None:
    text = '{"tools":{"RUFF":"1.0"},"outputs":{"ruff.json":{"text":"[]"}}}'
    with pytest.raises(AssertionError, match="status"):
        _ = decoded(text)
