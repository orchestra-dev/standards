from pathlib import Path
from typing import NamedTuple

import pytest
from standards_testkit.shells import shell

from checks.cli import commanded
from tests.part_data import DECLARED


class Invoked(NamedTuple):
    status: int
    out: str
    err: str


def invoke(
    folder: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
    *arguments: str,
) -> Invoked:
    status = commanded(shell(folder), given=arguments)
    captured = capsysbinary.readouterr()
    return Invoked(status, captured.out.decode(), captured.err.decode())


def test_run_and_verify_refuse_a_declaration_with_problems(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    _ = (tmp_path / "checks.toml").write_text(
        '[[part]]\nlanguage = "go"\npath = "x"',
        encoding="utf-8",
    )
    for arguments in (("run",), ("verify",)):
        status, out, err = invoke(tmp_path, capsysbinary, *arguments)
        assert (status, out) == (2, "")
        assert "no known language" in err


def test_run_names_a_part_that_is_not_declared(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    _ = (tmp_path / "checks.toml").write_text(DECLARED, encoding="utf-8")
    status, out, err = invoke(tmp_path, capsysbinary, "run", "gone")
    assert (status, out) == (2, "")
    assert err == (
        "checks run: gone is no part of checks.toml; fix: name one of checks, .\n"
    )
