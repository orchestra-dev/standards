from gzip import compress
from pathlib import Path

from standards_testkit.helpers import ok
from std.result import Err

from checks.runtime.wasm_assets import AST_GREP, HOME, loaded, unpacked


def test_version_and_program_must_match_the_release(tmp_path: Path) -> None:
    archive = (HOME / "syntax.wasm.gz").read_bytes()
    assert unpacked(archive) is not None
    assert unpacked(compress(b"other", mtime=0)) is None
    assert ok(loaded("other", archive=archive, adapters=())) is None
    assert isinstance(loaded(AST_GREP, archive=b"bad", adapters=()), Err)
    missing = tmp_path / "unknown.py"
    assert isinstance(
        loaded(AST_GREP, archive=archive, adapters=(missing,)), Err
    )


def test_runtime_identity_changes_with_adapter_bytes(tmp_path: Path) -> None:
    archive = (HOME / "syntax.wasm.gz").read_bytes()
    host = tmp_path / "host.py"
    _ = host.write_bytes(b"a")
    original = ok(loaded(AST_GREP, archive=archive, adapters=(host,)))
    _ = host.write_bytes(b"b")
    changed = ok(loaded(AST_GREP, archive=archive, adapters=(host,)))
    assert original is not None
    assert changed is not None
    assert original.identity != changed.identity
