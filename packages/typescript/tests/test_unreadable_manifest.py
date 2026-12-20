from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

from checks.base.values import Failed, Reason, Verdict
from checks.cli import host, started_run, unready
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.runtime.package import languages
from checks.runtime.runner import prepared
from standards_testkit import shells
from standards_testkit.helpers import PINS, ok
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenOrderedDict
from std.result import Err
from std.schema import Malformed

from standards_typescript.languages.typescript import (
    format_check,
    tools,
    workspace_packages,
)

NOT_UTF8: Final = b'{"name": "caf\xe9"}\n'
UNREADABLE: Final = (
    "package.json is not UTF-8: invalid continuation byte at byte 13"
)
MEMBER: Final = (
    "app/package.json is not UTF-8: invalid continuation byte at byte 13"
)


def unreadable_project(root: Path) -> Path:
    project = tracked_project(
        root,
        files=FrozenOrderedDict.of({"package.json": "{}\n", "app.ts": ""}),
    )
    _ = (project / "package.json").write_bytes(NOT_UTF8)
    return project


def test_the_pin_check_names_a_package_json_not_in_utf8(tmp_path: Path) -> None:
    project = unreadable_project(tmp_path)
    assert tools("/s", project=str(project)) == Err(
        Malformed(message=UNREADABLE),
    )
    loaded = languages().get("typescript")
    assert loaded is not None
    given = shells.shell(project)
    profile = ok(loaded())
    started = started_run(
        profile,
        part=Part(language="typescript", path=PurePosixPath()),
        selection=Selection(mode="run"),
        shell=given,
        pins=PINS,
    )
    ready = prepared(started, host=host(given, pins=PINS))
    assert unready(ready, shell=given) == UNREADABLE


def test_the_format_check_names_a_package_json_not_in_utf8(
    tmp_path: Path,
) -> None:
    given = shells.context(unreadable_project(tmp_path / "work"))
    assert format_check(given).run == Verdict(
        status=Failed(reason=Reason(text=UNREADABLE)),
    )
    assert not workspace_packages(given)


def test_the_format_check_names_a_member_package_json_not_in_utf8(
    tmp_path: Path,
) -> None:
    project = tracked_project(
        tmp_path / "work",
        files=FrozenOrderedDict.of({
            "package.json": '{"workspaces": ["app"]}\n',
            "app/package.json": "{}\n",
            "app/main.ts": "",
        }),
    )
    _ = (project / "app/package.json").write_bytes(NOT_UTF8)
    given = shells.context(project)
    assert format_check(given).run == Verdict(
        status=Failed(reason=Reason(text=MEMBER)),
    )
