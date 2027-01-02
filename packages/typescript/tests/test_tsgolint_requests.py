from io import BytesIO
from pathlib import Path

import pytest
from standards_testkit.helpers import ok
from std import blocking, runtime
from std.collections import FrozenList
from std.files import STDIN
from std.result import Err
from std.schema import Malformed

from standards_typescript.languages.tsgolint import read, requested


def test_read_skips_missing_paths_and_directories(tmp_path: Path) -> None:
    _ = (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    (tmp_path / "folder").mkdir()
    a, absent, folder = (tmp_path / name for name in ("a.txt", "b", "folder"))
    assert ok(read(a) > runtime.run) == "a\n"
    assert ok(read(absent) > runtime.run) is None
    assert ok(read(folder) > runtime.run) is None


def test_read_normalizes_windows_line_endings(tmp_path: Path) -> None:
    _ = (tmp_path / "a.txt").write_bytes(b"one\r\ntwo\n")
    a = tmp_path / "a.txt"
    assert ok(read(a) > runtime.run) == "one\ntwo\n"


def test_the_request_reads_the_settings_only_when_run(tmp_path: Path) -> None:
    given = FrozenList("launcher", "headless")
    payload = BytesIO(b"{}")
    pending = requested(given, stdin=blocking.call(payload.read), cwd=tmp_path)
    _ = (tmp_path / "launcher.json").write_bytes(b"\xff")
    assert payload.tell() == 0
    match pending > runtime.run:
        case Err(Malformed(message=message)):
            assert "UTF-8" in message
        case _:
            pytest.fail("expected the new settings to be read")
    assert payload.tell() == 0


def test_unreadable_launcher_keeps_the_operating_system_error(
    tmp_path: Path,
) -> None:
    settings = tmp_path / "launcher.json"
    settings.symlink_to(settings.name)
    pending = requested(FrozenList("launcher"), stdin=STDIN, cwd=tmp_path)
    match pending > runtime.run:
        case Err(OSError(filename=str() as filename)):
            assert filename == str(settings)
        case _:
            pytest.fail("expected the launcher file error")
