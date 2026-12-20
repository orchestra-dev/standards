from pathlib import Path

from standards_testkit.helpers import PINS, STANDARDS
from standards_testkit.shells import context
from standards_testkit.worktrees import repository
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
)

from checks.languages.metrics import duplication, volume
from checks.plan.declaration import (
    Command,
)


def test_duplication_runs_over_the_whole_project(tmp_path: Path) -> None:
    root = repository(tmp_path)
    given = context(root)
    pin = PINS.JSCPD
    whole = duplication(given, formats="python")
    assert (whole.name, whole.tools) == ("duplication", ("JSCPD",))
    assert whole.run == Command(
        argv=FrozenList((
            "npx",
            "-y",
            f"jscpd@{pin}",
            "--config",
            (STANDARDS / "checks/src/checks/jscpd.json").as_posix(),
            "--format",
            "python",
            "--silent",
            ".",
        )),
    )


def test_volume_counts_the_sources() -> None:
    check = volume("py,pyw")
    assert check.name == "volume"
    assert check.tools == ("SCC",)
    assert check.run == Command(
        argv=FrozenList((
            "scc",
            "--exclude-dir",
            ".git,mutants,mutants.out,mutants.out.old,.stryker-tmp",
            "--include-ext",
            "py,pyw",
            "--no-cocomo",
            ".",
        )),
        env=FrozenOrderedDict(),
    )
