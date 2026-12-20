from pathlib import Path
from sys import executable

from checks.runtime.process import run


def test_module_exits_with_the_status(tmp_path: Path) -> None:
    _ = (tmp_path / "checks.toml").write_text("[[part]]\n", encoding="utf-8")
    done = run(executable, "-m", "checks", "verify", cwd=str(tmp_path))
    assert done.returncode == 2
    assert done.stderr.startswith("checks.toml: part 1")
