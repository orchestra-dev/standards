from functools import reduce
from json import dumps
from pathlib import PurePath, PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable

from checks.base.items import UNNAMED
from checks.base.sides import DATA_FOLDERS, tests_of
from checks.base.stale import Finding
from checks.base.values import Outcome
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, do
from std.schema import Malformed
lazy from checks.base.exceptions import ExceptionEntry, Exceptions
lazy from std.result import Steps

from standards_python.rules.catalog import PYTHON_CODE, PYTHON_RULES
from standards_python.rules.pyproject import (
    Basedpyright,
    Ignores,
    Pyproject,
    load_pyproject,
)
from standards_python.rules.source import concluded, stale_found
from standards_python.rules.tool_output import RuffViolation

TEST_IGNORES: Final = FrozenList(
    "assert", "implicit-namespace-package", "magic-value-comparison"
)
EFFECTS: Final = FrozenList("S404", "S603")
ALL_FILES: Final = "**"
EVERY_RULE_APPLIES: Final = FrozenOrderedSet[str]()
RUFF_EXCLUDED: Final = f"extend-exclude = {dumps(DATA_FOLDERS)}"


def with_ignore(rules: Ignores, entry: ExceptionEntry) -> Ignores:
    known = rules.get(str(entry.path), FrozenList())
    return rules | FrozenOrderedDict.of({
        str(entry.path): FrozenList(*known, entry.rule),
    })


def ruff_config(
    entries: Iterable[ExceptionEntry],
    *,
    shell: Iterable[PurePosixPath] = (),
    skipped: OrderedSet[str] = EVERY_RULE_APPLIES,
) -> str:
    companion = FrozenList.of(
        rule for rule in skipped if PYTHON_RULES.kind(rule) == "ruff"
    )
    ignored: Ignores = FrozenOrderedDict(
        *((glob, TEST_IGNORES) for glob in tests_of(PYTHON_CODE)),
        *((path.as_posix(), EFFECTS) for path in shell),
        *(((ALL_FILES, companion),) if companion else ()),
    )
    rules = reduce(
        with_ignore,
        (entry for entry in entries if PYTHON_RULES.kind(entry.rule) == "ruff"),
        ignored,
    )
    pairs = ", ".join(
        f"{dumps(path)} = {dumps(FrozenList.of(names))}"
        for path, names in rules.items()
    )
    return f"lint.extend-per-file-ignores = {{{pairs}}}"


@final
@record
class RuffRun:
    scanned: FrozenList[PurePosixPath]
    report: Result[FrozenList[RuffViolation], Malformed]


def selects(rule: str, *, name: str | None, code: str) -> bool:
    return rule in {"ALL", name} or code.startswith(rule)


@do
def ruff_stale(
    ran: RuffRun,
    *,
    tracked: Iterable[PurePosixPath],
    exceptions: Exceptions,
) -> Steps[Outcome, Malformed]:
    found = yield from ran.report
    scanned = FrozenOrderedSet.of(ran.scanned)
    invalid = FrozenOrderedSet.of(
        item.path for item in found if item.code in {None, "invalid-syntax"}
    )
    checked = FrozenList.of(path for path in scanned if path not in invalid)
    unchecked = FrozenList.of(
        path for path in (*tracked, *invalid) if path not in checked
    )
    selectors = FrozenOrderedSet.of(
        entry.rule
        for entry in exceptions.entries
        if PYTHON_RULES.kind(entry.rule) == "ruff"
    )
    evidence = FrozenList.of(
        Finding(path=item.path, rule=rule, item=UNNAMED)
        for item in found
        if (code := item.code)
        for rule in selectors
        if selects(rule, name=item.name, code=code)
    )
    stale = stale_found(
        "ruff",
        paths=checked,
        exceptions=exceptions,
        found=evidence,
        unchecked=unchecked,
    )
    return (
        concluded("ruff", found=FrozenList(), stale=stale)
        if stale
        else Outcome()
    )


def basedpyright_config(
    path: PurePath,
    *,
    pyproject: Result[Pyproject, Malformed],
    extra_paths: Iterable[PurePath],
) -> Result[str, Malformed]:
    match load_pyproject(pyproject, path=path):
        case Ok(project):
            pass
        case failure:
            return Err(failure.error)
    match project.tools.basedpyright:
        case Basedpyright(settings=settings):
            return Ok(
                dumps(
                    settings
                    | FrozenOrderedDict.of({
                        "extraPaths": FrozenList.of(
                            path.as_posix() for path in extra_paths
                        ),
                    }),
                    default=dict,
                ),
            )
        case None:
            return Err(Malformed(message=f"{path}: missing tool.basedpyright"))
