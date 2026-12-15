import os
import runpy
import sys
from dataclasses import replace
from pathlib import Path

from checks import cli
from checks.runtime import runner, units
from librarian.shell.application import Librarian
from librarian.shell.interfaces.library import Keys
from std.collections import FrozenList


def candidate(changed):
    files_of = units.files_of
    snapshot = None

    def files(grain, *, checking, growing):
        found = files_of(grain, checking=checking, growing=growing)
        if isinstance(grain, units.PerRule) and checking.check.endswith(" rules"):
            return FrozenList(file for file in found if str(file.path) == changed)
        return found

    def warm(root):
        nonlocal snapshot
        snapshot = Keys.at(root)
        if not isinstance(snapshot, Keys):
            raise RuntimeError("no verified snapshot for the edited tree")

    def opened(project, *, root):
        part = units.part_at(project, root=root)
        app = Librarian.at(project, environment=os.environ)
        if app is None or not isinstance(part, units.Part):
            raise RuntimeError("cannot reopen this part")
        return units.Opened(keys=replace(snapshot, librarian=app), part=part)

    units.files_of = files
    cli.warmed = warm
    runner.opened = opened
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "verify.py"), run_name="__main__")


if __name__ == "__main__":
    candidate(sys.argv[1])
