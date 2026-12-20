import sys
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable, Iterator

import pytest
from checks.base import ast_grep
from checks.base.git_index import File, matching
from checks.base.modules import module_name
from checks.base.sides import language_of
from checks.base.values import Outcome
from checks.languages.automation import STEP_FILES
from checks.languages.judging import readable
from checks.languages.policies import policy_judged
from checks.languages.tracked_files import declared_coverage
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Finished
from checks.rules.repository import markdown, policy, script_mode, workflows
from checks.rules.repository.script_mode import Modes
from checks.runtime import schemas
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
from standards_testkit.recorded import overlaid
from standards_testkit.worktrees import tracked_project
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Ok
from std.runtime import run
lazy from checks.plan.declaration import Invocation
lazy from standards_testkit.catalogued import Case
lazy from std.collections import OrderedMapping

from standards_python.languages import python, unused
from standards_python.languages.payloads import decode_pyproject
from standards_python.languages.sourced import PYPROJECT, indexed
from standards_python.languages.tool_reports import ruff_violations
from standards_python.rules import (
    banned,
    cli_main,
    immutability,
    purity,
    structure,
    vendor_calls,
)
from standards_python.rules.catalog import FAILURE_OVERLAP, PYTHON_CODE
from standards_python.rules.pyproject import Pyproject, load_pyproject
from standards_python.rules.tool_output import lint_outcome, ruff_finding
from standards_python.rules.vulture import pairs_tests
from tests.cases import CASES, EXAMPLE, SCANS

type Project = OrderedMapping[str, str]
type Judge = Callable[[Case, Project], Outcome]

ROOT: Final = "/project"
STD_CORE: Final = FrozenList(
    map(module_name, ("std.collections", "std.record", "std.schema")),
)


def python_files(project: Project, *sides: str) -> Iterator[PurePosixPath]:
    return (
        path
        for entry in project
        if PYTHON_CODE.side(path := PurePosixPath(entry)) in sides
    )


def files(project: Project) -> OrderedSequence[PurePosixPath]:
    return FrozenList(python_files(project, "sources", "tests"))


def among(
    project: Project,
    paths: OrderedSequence[PurePosixPath],
) -> OrderedMapping[PurePosixPath, str]:
    return FrozenOrderedDict(
        (path, text)
        for path in paths
        if (text := project.get(path.as_posix())) is not None
    )


def declared(project: Project) -> Pyproject:
    text = project.get(PYPROJECT.as_posix())
    return ok(
        load_pyproject(decode_pyproject(text) if text is not None else None),
    )


def immutable(_: Case, project: Project) -> Outcome:
    return immutability.run(
        among(project, files(project)),
        exceptions=excepted(project),
        index=partial(indexed, root=Path(ROOT)),
    )


def pure(_: Case, project: Project) -> Outcome:
    found = among(project, files(project))
    return purity.run(
        declared(project),
        sources=found,
        exceptions=excepted(project),
        trusted=STD_CORE,
    )


def launched(_: Case, project: Project) -> Outcome:
    return cli_main.run(
        declared(project),
        sources=among(project, files(project)),
        exceptions=excepted(project),
    )


def guarded(_: Case, project: Project) -> Outcome:
    return vendor_calls.run(
        declared(project),
        sources=among(project, files(project)),
        exceptions=excepted(project),
        standard=python.STANDARD_MODULES,
    )


def structured(_: Case, project: Project) -> Outcome:
    return structure.run(
        among(project, files(project)),
        exceptions=excepted(project),
    )


def scanned(case: Case, project: Project) -> Outcome:
    report = "".join(
        found.text
        for name in SCANS
        if (found := case.recorded.get(name)) is not None
    )
    named = ast_grep.named(
        report,
        items="",
        records=schemas.known(python.DECODERS, wanted=ast_grep.wanted(report)),
    )
    return banned.run(
        ok(named),
        sources=among(project, files(project)),
        exceptions=excepted(project),
        standard=python.STANDARD_MODULES,
    )


def swept(_: Case, project: Project) -> Outcome:
    paths = files(project)
    found = excepted(project)
    paired = pairs_tests("sources", entries=found.entries, paths=paths)
    reach = unused.Reach(
        callers=FrozenList(),
        tests=FrozenList(python_files(project, "sources")) if paired else None,
        loaded=unused.loaded_names(
            declared(project),
            paths=paths,
            sources=FrozenOrderedDict(
                (PurePosixPath(path), text) for path, text in project.items()
            ),
        ),
    )
    return unused.swept(
        "sources",
        paths=paths,
        reach=reach,
        sources=FrozenOrderedDict(
            (PurePosixPath(path), text) for path, text in project.items()
        ),
        excepted=found,
    )


def linted(case: Case, project: Project) -> Outcome:
    ruff = case.recorded.get("ruff.json")
    assert ruff is not None
    violations = ok(ruff_violations(ruff.text, root=Path(ROOT)))
    found = FrozenList(map(ruff_finding, violations))
    assert not excepted(project).entries
    return lint_outcome(found, status=ruff.status, stale=Outcome())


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
    found = FrozenOrderedDict(
        (path.as_posix(), text)
        for path in policy.paths(asked, exceptions=excepted(project))
        if (text := shared_text(project, path)) is not None
    )
    return ok(
        policy_judged(
            asked,
            standard=python.STANDARD_POLICY,
            decoders=python.DECODERS,
            found=found,
        ),
    )


def executable(_: Case, project: Project) -> Outcome:
    index = FrozenList(
        File(path=PurePosixPath(path), blob="100644 blob") for path in project
    )
    shebangs = headed(
        (PurePosixPath(path), text.encode()) for path, text in project.items()
    )
    scripts = FrozenOrderedSet(shebangs)
    modes = Modes(
        index=index,
        scripts=scripts,
        worktree=index,
        worktree_scripts=scripts,
        shebangs=FrozenOrderedDict.of(shebangs),
    )
    return script_mode.checked(modes, exceptions=excepted(project))


def covered(_: Case, project: Project) -> Outcome:
    return declared_coverage(
        FrozenOrderedDict(
            (path, language)
            for path in posix_paths(project)
            if (language := language_of(path, languages=LANGUAGES))
        ),
        declared=project.get(CHECKS_TOML.as_posix()),
        excepted=excepted(project),
        languages=FrozenList(LANGUAGES),
    )


def budgeted(_: Case, project: Project) -> Outcome:
    return markdown.budgeted(
        FrozenOrderedDict(
            (PurePosixPath(path), text) for path, text in project.items()
        ),
        prefix=PurePosixPath(),
        specs=None,
    )


def actionlinted(case: Case, project: Project) -> Outcome:
    recorded = case.recorded.get("actionlint.jsonl")
    assert recorded is not None
    report = recorded.text
    steps = FrozenOrderedDict(
        (path, text)
        for path in matching(posix_paths(project), globs=STEP_FILES)
        if (text := project.get(path.as_posix())) is not None
    )
    return ok(
        workflows.run(
            report,
            files=steps,
            exceptions=excepted(project),
            records=schemas.known(
                schemas.DECODERS,
                wanted=workflows.wanted(report, files=steps),
            ),
        ),
    )


JUDGES: Final = FrozenOrderedDict[str, Judge]((
    ("cli-main", launched),
    ("exceptions", policed),
    ("guarded-vendor-calls", guarded),
    ("immutability", immutable),
    ("lint", linted),
    ("markdown", budgeted),
    ("mode", executable),
    ("parts", covered),
    ("purity", pure),
    ("rules", scanned),
    ("structure", structured),
    ("unused", swept),
    ("workflows", actionlinted),
))


def checker(invocation: Invocation) -> Finished:
    if next(iter(invocation.argv), "") == "uv":
        return Finished(status=0, stdout=sys.executable.encode())
    return SUBPROCESSES.run(invocation)


def judged(case: Case, project: Project, *, root: Path) -> Outcome:
    if case.check == FAILURE_OVERLAP:
        given = shells.real(
            tracked_project(root / "project", files=project),
            tools=shells.faked(checker),
        )
        return ok(
            run(
                python.failure_overlap_judged(given, files=files(project)),
                core_limit=1,
            )
        )
    judge = JUDGES.get(case.check)
    assert judge is not None
    return judge(case, project)


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=FrozenList(case.record or case.name for case in CASES),
)
def test_the_rule_finds_what_the_case_expects(
    case: Case,
    tmp_path: Path,
) -> None:
    found = ran(
        case,
        project=overlaid(EXAMPLE, files=case.sources(), removed=case.removed),
        judge=partial(judged, root=tmp_path),
    )
    assert found == case.expected
