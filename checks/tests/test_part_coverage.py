from pathlib import PurePosixPath
from typing import Final

from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from checks.base.exceptions import EXCEPTIONS
from checks.base.values import Finding, Outcome
from checks.rules.repository.part_coverage import Covering, checked, covers

ADVICE: Final = (
    "is python source that no `[[part]]` in checks.toml covers; fix: declare a"
    " part of that language whose `path` holds it, or move it into one"
)
STALE: Final = "matches no finding; fix: remove the entry"
ISSUE: Final = "Found 1 issues"


def test_the_root_part_covers_its_language_everywhere() -> None:
    root = Covering(language="python", path=PurePosixPath())
    assert covers(root, path=PurePosixPath("tools/run.py"), language="python")
    assert not covers(
        root, path=PurePosixPath("crates/web/index.ts"), language="typescript"
    )
    assert not covers(
        Covering(language="python", path=PurePosixPath("app")),
        path=PurePosixPath("tools/run.py"),
        language="python",
    )


def test_an_uncovered_source_is_a_parts_finding_at_its_path() -> None:
    found = checked(
        FrozenOrderedDict.of({
            PurePosixPath("tools/run.py"): "python",
            PurePosixPath("app/a.py"): "python",
        }),
        parts=iter((Covering(language="python", path=PurePosixPath("app")),)),
        exceptions=load(None),
    )
    assert found == Outcome(
        lines=FrozenList((f"tools/run.py: {ADVICE}", "Found 1 issues")),
        status=1,
        findings=FrozenList((
            Finding(
                rule="parts",
                message=ADVICE,
                path=PurePosixPath("tools/run.py"),
            ),
        )),
    )


def test_an_excepted_source_is_no_finding_and_an_unmatched_entry_is_stale() -> (
    None
):
    excepted = load(
        entry("tools/run.py", rule="parts") + entry("app/a.py", rule="parts"),
    )
    found = checked(
        FrozenOrderedDict.of({
            PurePosixPath("tools/run.py"): "python",
            PurePosixPath("app/a.py"): "python",
        }),
        parts=(Covering(language="python", path=PurePosixPath("app")),),
        exceptions=excepted,
    )
    assert found == Outcome(
        lines=FrozenList((
            f"exceptions.toml (app/a.py, parts): {STALE}",
            ISSUE,
        )),
        status=1,
        findings=FrozenList((
            Finding(
                rule="stale-exception",
                message=f"(app/a.py, parts) {STALE}",
                path=PurePosixPath(EXCEPTIONS),
            ),
        )),
    )
