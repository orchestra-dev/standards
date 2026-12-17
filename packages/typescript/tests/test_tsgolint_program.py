from io import StringIO
from json import dumps
from pathlib import Path
from sys import executable
from typing import TypedDict

import pytest
from checks.runtime.process import run
from standards_testkit.helpers import decode_json
from std.codec import json
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_typescript.languages.tsgolint import launched, read


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return tmp_path


def test_read_skips_missing_paths_and_directories(tmp_path: Path) -> None:
    _ = (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    (tmp_path / "folder").mkdir()
    a, absent, folder = (tmp_path / name for name in ("a.txt", "b", "folder"))
    assert read(a) == "a\n"
    assert read(absent) is None
    assert read(folder) is None


def test_read_normalizes_windows_line_endings(tmp_path: Path) -> None:
    _ = (tmp_path / "a.txt").write_bytes(b"one\r\ntwo\n")
    a = tmp_path / "a.txt"
    assert read(a) == "one\ntwo\n"


class Sent(TypedDict, extra_items=json.Value):
    source_overrides: FrozenOrderedDict[str, str]


class Extending(TypedDict, extra_items=json.Value):
    extends: FrozenList[str]


def fake_tsgolint(project: Path) -> Path:
    binary = project / "tsgolint"
    received = project / "received.json"
    _ = binary.write_text(
        f'#!/bin/sh\ncat >"{received}"\necho "$*" >"{project}/arguments"\n',
    )
    binary.chmod(0o755)
    return binary


def launcher_of(project: Path, source: str) -> Path:
    root = project.as_posix()
    merged = project / "merged.json"
    _ = merged.write_text(
        dumps(
            FrozenOrderedDict.of({
                "extends": FrozenList((
                    f"{root}/tsconfig.json",
                    "/standard/tsconfig.base.json",
                )),
                "compilerOptions": FrozenOrderedDict.of({
                    "typeRoots": FrozenList((f"{root}/node_modules/@types",)),
                }),
            }),
            default=dict,
        ),
    )
    _ = (project / "tsconfig.json").write_text('{"include": ["src"]}\n')
    included = project / "included.txt"
    _ = included.write_text(f"{source}\n")
    resolved = project / "resolved.json"
    _ = resolved.write_text('{"files": []}')
    _ = (project / "launcher.json").write_text(
        dumps(
            FrozenOrderedDict.of({
                "binary": str(fake_tsgolint(project)),
                "merged": str(merged),
                "included": str(included),
                "resolved": str(resolved),
            }),
            default=dict,
        ),
    )
    return project / "launcher"


@pytest.mark.parametrize(
    "program",
    FrozenList((
        (str(Path(executable).with_name("checks-tsgolint")),),
        (executable, "-m", "standards_typescript"),
    )),
)
@pytest.mark.parametrize("child_status", FrozenList((0, 3)))
def test_checks_tsgolint_runs_tsgolint_over_the_merged_compiler_config(
    project: Path,
    program: OrderedSequence[str],
    child_status: int,
) -> None:
    root = project.as_posix()
    source = f"{root}/src/a.ts"
    launcher = launcher_of(project, source)
    with (project / "tsgolint").open("a") as child:
        _ = child.write(f"exit {child_status}\n")
    payload: json.Value = FrozenOrderedDict.of({
        "version": 2,
        "configs": FrozenList((
            FrozenOrderedDict.of({
                "file_paths": FrozenList((source,)),
                "rules": FrozenList(),
            }),
        )),
        "source_overrides": None,
        "report_syntactic": True,
        "report_semantic": True,
    })
    result = run(
        *program,
        str(launcher),
        "headless",
        stdin=dumps(payload, default=dict),
        cwd=root,
    )
    assert result.returncode == child_status
    assert not result.stdout
    assert (project / "arguments").read_text() == "headless\n"
    received = (project / "received.json").read_text()
    overrides = decode_json(received, schema=Sent).get("source_overrides")
    original = f"{root}/tsconfig.standards-original.json"
    assert overrides.get(original) == '{"include": ["src"]}\n'
    redirected = decode_json(
        overrides.get(f"{root}/tsconfig.json", ""),
        schema=Extending,
    )
    assert redirected.get("extends") == (
        original,
        "/standard/tsconfig.base.json",
    )


def test_checks_tsgolint_outside_a_run_names_what_it_needs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        launched(FrozenList(("headless",)), stdin=StringIO(), cwd=tmp_path) == 2
    )
    assert "the file of its settings" in capsys.readouterr().err


def test_both_cli_entry_forms_preserve_the_launcher_status(
    project: Path,
) -> None:
    console = Path(executable).with_name("checks-tsgolint")
    expected = (
        "checks-tsgolint: run it through the TypeScript lint, which gives"
        " it the file of its settings\n"
    )
    installed = run(str(console), cwd=str(project))
    module = run(executable, "-m", "standards_typescript", cwd=str(project))
    usage_error = 2
    assert installed.returncode == usage_error
    assert module.returncode == installed.returncode
    assert installed.stderr == expected
    assert module.stderr == installed.stderr
    assert not installed.stdout
    assert not module.stdout
