import sys
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable

import pytest
from checks.base import ast_grep
from checks.base.git_index import File, matching
from checks.base.sides import language_of
from checks.base.values import Outcome
from checks.languages.automation import STEP_FILES
from checks.languages.judging import readable
from checks.languages.policies import policy_judged
from checks.languages.tracked_files import declared_coverage
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import NO_TOOLS, Finished, Tools
from checks.rules.repository import markdown, policy, script_mode, workflows
from checks.rules.repository.script_mode import Modes
from checks.runtime import schemas
from checks.runtime.adapters import completed
from checks.runtime.git import headed
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.cases import ran
from standards_testkit.helpers import (
    LANGUAGES,
    STANDARDS,
    excepted,
    ok,
    posix_paths,
)
from standards_testkit.recorded import PROJECT, overlaid, portable
from standards_testkit.worktrees import tracked_project, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.effect import Effect, settled
from std.result import Ok
from std.runtime import run
lazy from checks.plan.declaration import Context, Invocation
lazy from standards_testkit.catalogued import Case
lazy from std.collections import OrderedMapping

from standards_python.languages import python
from standards_python.rules import banned
from standards_python.rules.catalog import FAILURE_OVERLAP, PYTHON_CODE
from tests.cases import CASES, EXAMPLE, PYPROJECT, SCANS

type Project = OrderedMapping[str, str]
type Judge = Callable[[Case, Project], Outcome]

TRUSTED: Final = """
[tool.standards]
pure = ["std.collections", "std.record", "std.schema"]
"""


def files(project: Project) -> OrderedSequence[PurePosixPath]:
    return FrozenList.of(
        path for path in posix_paths(project) if PYTHON_CODE.holds(path)
    )


def among(
    project: Project,
    paths: OrderedSequence[PurePosixPath],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict.of_pairs(
        (path, text)
        for path in paths
        if (text := project.get(path.as_posix())) is not None
    )


def scanned(case: Case, project: Project) -> Outcome:
    report = "".join(
        found.text
        for name in SCANS
        if (found := case.recorded.get(name)) is not None
    )
    records = schemas.known(python.DECODERS, wanted=ast_grep.wanted(report))
    named = ast_grep.named(
        report,
        items="",
        records=records,
    )
    sources = among(project, files(project))
    return banned.run(
        ok(named),
        sources=sources,
        exceptions=excepted(project),
        standard=python.STANDARD_MODULES,
    )


def linted(
    case: Case,
    *,
    given: Context,
    paths: OrderedSequence[PurePosixPath],
) -> Outcome:
    ruff = case.recorded.get("ruff.json")
    assert ruff is not None
    report = portable(
        ruff.text,
        places=FrozenOrderedDict.of({PROJECT: given.project.as_posix()}),
    )
    write(given.logs, files=FrozenOrderedDict.of({"ruff.json": report}))
    configs = ok(python.lint_configs(given, sources=paths))
    inspecting = python.lint_judged(
        given,
        configs=configs,
        sources=paths,
        status=ruff.status,
    )
    judged = completed(inspecting)
    assert isinstance(judged, Outcome)
    return judged


def shared_text(project: Project, path: PurePosixPath) -> str | None:
    if path.is_absolute():
        match readable(Path("/"), path=path):
            case Ok(text):
                return text
            case failure:
                pytest.fail(failure.error.message)
    return project.get(path.as_posix())


def policed(_: Case, project: Project) -> Outcome:
    asked = policy.Policy(
        configuration=python.STANDARD_POLICY.configuration,
        standards=STANDARDS.as_posix(),
        files=posix_paths(project),
    )
    found = FrozenOrderedDict.of_pairs(
        (path.as_posix(), text)
        for path in policy.paths(asked, exceptions=excepted(project))
        if (text := shared_text(project, path)) is not None
    )
    return ok(
        policy_judged(
            asked,
            standard=python.STANDARD_POLICY,
            found=found,
        ),
    )


def executable(_: Case, project: Project) -> Outcome:
    index = FrozenList.of(
        File(path=PurePosixPath(path), blob="100644 blob") for path in project
    )
    shebangs = headed(
        (PurePosixPath(path), text.encode()) for path, text in project.items()
    )
    scripts = FrozenOrderedSet.of(shebangs)
    modes = Modes(
        index=index,
        scripts=scripts,
        worktree=index,
        worktree_scripts=scripts,
        shebangs=FrozenOrderedDict.of(shebangs),
    )
    return script_mode.checked(modes, exceptions=excepted(project))


def covered(_: Case, project: Project) -> Outcome:
    declared = project.get(CHECKS_TOML.as_posix())
    return declared_coverage(
        FrozenOrderedDict.of_pairs(
            (path, language)
            for path in posix_paths(project)
            if (language := language_of(path, languages=LANGUAGES))
        ),
        declared=declared,
        excepted=excepted(project),
        languages=FrozenList.of(LANGUAGES),
    )


def budgeted(_: Case, project: Project) -> Outcome:
    return markdown.budgeted(
        FrozenOrderedDict.of_pairs(
            (PurePosixPath(path), text) for path, text in project.items()
        ),
        prefix=PurePosixPath(),
        specs=None,
    )


def actionlinted(case: Case, project: Project) -> Outcome:
    recorded = case.recorded.get("actionlint.jsonl")
    assert recorded is not None
    report = recorded.text
    steps = FrozenOrderedDict.of_pairs(
        (path, text)
        for path in matching(posix_paths(project), globs=STEP_FILES)
        if (text := project.get(path.as_posix())) is not None
    )
    records = schemas.known(
        schemas.DECODERS,
        wanted=workflows.wanted(report, files=steps),
    )
    exceptions = excepted(project)
    return ok(
        workflows.run(
            report,
            files=steps,
            exceptions=exceptions,
            records=records,
        ),
    )


JUDGES: Final = FrozenOrderedDict[str, Judge](
    ("exceptions", policed),
    ("markdown", budgeted),
    ("mode", executable),
    ("parts", covered),
    ("rules", scanned),
    ("workflows", actionlinted),
)


def checker(invocation: Invocation) -> Effect[Finished]:
    if next(iter(invocation.argv), "") == "uv":
        path = sys.executable.encode()
        return settled(Ok(Finished(status=0, stdout=path)))
    return SUBPROCESSES.run(invocation)


def judged(case: Case, project: Project, *, root: Path) -> Outcome:
    if judge := JUDGES.get(case.check):
        return judge(case, project)
    if case.check == "purity":
        write(root / "std", files=FrozenOrderedDict.of({PYPROJECT: TRUSTED}))
        source = '\n[tool.uv.sources]\nstd = { path = "../std" }\n'
        configured = FrozenOrderedDict.of(project) | FrozenOrderedDict.of({
            PYPROJECT: project.get(PYPROJECT, "") + source,
        })
    else:
        configured = project
    folder = tracked_project(root / "project", files=configured)
    given = shells.real(
        folder,
        tools=Tools(run=checker, locate=shells.located())
        if case.check == FAILURE_OVERLAP
        else NO_TOOLS,
    )
    paths = files(project)
    if case.check == "lint":
        return linted(case, given=given, paths=paths)
    rule = python.rules(given).get(case.check)
    assert rule is not None
    decision = rule.judge(given, files=paths)
    return ok(decision > run(core_limit=1))


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=FrozenList.of(case.record or case.name for case in CASES),
)
def test_the_rule_finds_what_the_case_expects(
    case: Case,
    tmp_path: Path,
) -> None:
    project = overlaid(EXAMPLE, files=case.sources(), removed=case.removed)
    found = ran(
        case,
        project=project,
        judge=partial(judged, root=tmp_path),
    )
    assert found == case.expected
