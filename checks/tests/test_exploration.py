from pathlib import Path

import pytest
from standards_testkit.shells import faked, shell
from standards_testkit.worktrees import repository, write
from std.collections import FrozenOrderedDict

from checks.cli import commanded
from checks.plan.declaration import Finished, Invocation


def test_explore_runs_selected_properties_and_returns_the_test_status(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "."\n'
        }),
    )

    def explore(run: Invocation) -> Finished:
        assert run.cwd == str(root)
        assert "--standards-hypothesis-profile=explore" in run.argv
        assert run.argv[-2:] == ("--", "tests/test_core.py::test_round_trip")
        assert Path(
            run.env.get("HYPOTHESIS_STORAGE_DIRECTORY", "")
        ).is_relative_to(tmp_path)
        return Finished(status=1, stdout=b"Falsifying example: value=128\n")

    given = shell(root, tools=faked(explore))
    assert (
        commanded(
            given,
            given=(
                "explore",
                "--seconds",
                "5",
                ".",
                "tests/test_core.py::test_round_trip",
            ),
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "Falsifying example: value=128" in captured.out
    assert "commit any shrunk counterexample" in captured.out
    assert not captured.err
