from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pygit2
import pytest
from standards_testkit.helpers import NO_REPOSITORY, PINS, STANDARDS, entry, ok
from standards_testkit.shells import context, faked, log, printed
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Err, Ok
from std.schema import Malformed

from checks.base.git_index import listed, project_ignored
from checks.base.globs import declared_globs
from checks.base.sides import Files
from checks.base.values import Failed, Outcome, Passed, Reason, Skipped, Verdict
from checks.languages.automation import workflow
from checks.languages.judging import accepted, checkers_of, readable_texts
from checks.languages.metrics import duplication, volume
from checks.languages.repository import repository_checks
from checks.languages.rule_cases import cased
from checks.plan.declaration import (
    Command,
    Context,
    Finished,
    Invocation,
    Whole,
)
from checks.plan.parts import UNFIT_SPECS
from checks.plan.units import PART, ProjectedPart
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.git import worktree
from checks.runtime.runner import defer
lazy from checks.plan.declaration import Check

SCRIPT: Final = "#!/usr/bin/env python3\nprint(1)\n"
WORKFLOW: Final = ".github/workflows/ci.yml"
UNQUOTED: Final = (
    '{"message":"shellcheck reported issue in this script: SC2086:info:1:6:'
    ' Double quote to prevent globbing","filepath":".github/workflows/ci.yml",'
    '"line":6,"column":9,"kind":"shellcheck"}\n'
)
GLOSSARY: Final = """\
# Glossary

**Run**: the checks a part runs.
_Avoid_: pipeline
"""
PASSED: Final = "All checks passed\n"
RULES_CONFIG: Final = "ruleDirs:\n  - rules\ntestConfigs:\n  - testDir: tests\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


def test_readable_texts_keeps_relative_path_keys(tmp_path: Path) -> None:
    guide = PurePosixPath("docs") / "guide.md"
    (tmp_path / guide.parent).mkdir()
    _ = (tmp_path / guide).write_bytes(b"hello\r\n")
    result = readable_texts(
        tmp_path, paths=(guide, PurePosixPath("absent.md"), guide)
    )
    assert ok(result) == FrozenOrderedDict.of({guide: "hello\n"})


@defer
def unpoliced(_context: Context) -> Verdict:
    return Verdict(status=Passed())


def repository_check(name: str, given: Context) -> Check:
    return next(
        check
        for check in repository_checks(given, policy=unpoliced, scan=unscanned)
        if check.name == name
    )


@defer
def unscanned(_context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    return Verdict(status=Passed(), passed=FrozenOrderedSet(selected))


def test_the_core_lists_the_repository_checks_after_the_policy(
    tmp_path: Path,
) -> None:
    declared = repository_checks(
        context(tmp_path),
        policy=unpoliced,
        scan=unscanned,
    )
    assert FrozenList(check.name for check in declared) == (
        "exceptions",
        "rules",
        "workflows",
        "doc-links",
        "glossary",
        "markdown",
        "mode",
        "parts",
        "skills",
    )
    first, scan, *_ = declared
    assert first == Check(
        name="exceptions",
        run=Whole(run=unpoliced),
        checkers=checkers_of(unpoliced),
    )
    assert scan.units.tool == "ast-grep"
    assert replace(scan, units=PART) == Check(
        name="rules",
        run=unscanned,
        tools=FrozenList(("AST_GREP",)),
        checkers=checkers_of(unscanned),
    )


def test_the_glob_filter_lists_project_paths_as_a_case_pattern_does(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "part/.github/workflows/ci.yml": "",
            "part/.github/workflows/deep/release.yaml": "",
            "part/.github/workflows/notes.md": "",
            "part/.github/dependabot.yml": "",
            ".github/workflows/outside.yml": "",
        }),
    )
    taken = worktree(root / "part")
    globs = (".github/workflows/*.yml", ".github/workflows/*.yaml")
    assert listed(taken, globs=globs) == (
        PurePosixPath(".github/workflows/ci.yml"),
        PurePosixPath(".github/workflows/deep/release.yaml"),
    )
    assert listed(taken, globs=()) == ()
    assert listed(NO_REPOSITORY, globs=globs) == ()


def test_the_ignored_files_of_a_project_are_named_from_its_folder(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "part/kept.log": "",
            "other/kept.log": "",
            "top.log": "",
        }),
    )
    tracked(root)
    write(root, files=FrozenOrderedDict.of({".gitignore": "*.log\n"}))
    whole = ok(worktree(root))
    part = ok(worktree(root / "part"))
    assert FrozenList(project_ignored(whole)) == (
        "other/kept.log",
        "part/kept.log",
        "top.log",
    )
    assert FrozenList(project_ignored(part)) == ("kept.log",)


def test_a_project_without_workflows_skips_the_workflows_check(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({".github/dependabot.yml": ""}))
    check = workflow(context(root))
    assert check.run == Verdict(
        status=Skipped(reason=Reason(text="no workflows in .github/workflows")),
    )
    assert (check.name, check.tools) == (
        "workflows",
        ("ACTIONLINT", "SHELLCHECK"),
    )


@pytest.fixture
def uvx(root: Path) -> Path:
    write(root, files=FrozenOrderedDict.of({WORKFLOW: "on: push\n"}))
    return root


def uvx_run(
    errors: str,
    lint: int,
    fetch: int,
    invocation: Invocation,
) -> Finished:
    _, *arguments, last = invocation.argv
    told = f"{' '.join((*arguments, last))}\n".encode()
    if last == "--version":
        return Finished(status=fetch, stderr=told)
    return Finished(status=lint, stdout=errors.encode(), stderr=told)


def linting(
    root: Path,
    errors: str = "",
    lint: int = 0,
    fetch: int = 0,
) -> Context:
    return context(root, tools=faked(partial(uvx_run, errors, lint, fetch)))


def test_workflows_runs_the_pinned_actionlint_over_the_workflows(
    uvx: Path,
) -> None:
    given = linting(uvx)
    assert ran(workflow(given), given=given) == Verdict(status=Passed())
    actionlint = PINS.ACTIONLINT
    shellcheck = PINS.SHELLCHECK
    config = given.logs / "actionlint.yaml"
    assert not config.read_bytes()
    linted = (
        f"-q --from actionlint-py=={actionlint} --with"
        f" shellcheck-py=={shellcheck} actionlint -config-file"
        f" {config.as_posix()} -shellcheck=shellcheck -pyflakes= -format"
        " {{range $err := .}}{{json $err}}\\n{{end}}"
        f" {WORKFLOW}"
    )
    assert log(given, check="workflows").splitlines() == [
        f"-q --from actionlint-py=={actionlint} actionlint --version",
        f"-q --from shellcheck-py=={shellcheck} shellcheck --version",
        linted,
        "All checks passed",
    ]


def test_workflows_reports_what_actionlint_found(uvx: Path) -> None:
    given = linting(uvx, UNQUOTED, 1)
    assert isinstance(ran(workflow(given), given=given).status, Failed)
    *_, finding, summary = log(given, check="workflows").splitlines()
    assert finding.startswith(f"{WORKFLOW}:6:9: ")
    assert "[workflows/shellcheck/SC2086]" in finding
    assert summary == "Found 1 issues"


def test_workflows_passes_a_finding_the_project_excepts(uvx: Path) -> None:
    write(
        uvx,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry(
                WORKFLOW,
                rule="workflows/shellcheck/SC2086",
            ),
        }),
    )
    tracked(uvx)
    given = linting(uvx, UNQUOTED, 1)
    assert ran(workflow(given), given=given) == Verdict(status=Passed())


@pytest.mark.parametrize(
    ("status", "errors"),
    FrozenList(((1, ""), (2, ""), (2, UNQUOTED))),
)
def test_workflows_fails_when_actionlint_fails_without_findings(
    uvx: Path,
    status: int,
    errors: str,
) -> None:
    given = linting(uvx, errors, status)
    assert ran(workflow(given), given=given) == Verdict(status=Failed())
    assert "All checks passed" not in log(given, check="workflows")
    assert "Found" not in log(given, check="workflows")


def test_workflows_reports_invalid_actionlint_output(uvx: Path) -> None:
    given = linting(uvx, "not json\n")
    result = ran(workflow(given), given=given)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert "Invalid JSON" in result.status.reason.text
    *_, last = log(given, check="workflows").splitlines()
    assert last == f"workflows: {result.status.reason.text}"


def test_workflows_fails_naming_the_tool_it_could_not_fetch(uvx: Path) -> None:
    given = linting(uvx, fetch=1)
    pin = PINS.ACTIONLINT
    source = f"https://pypi.org/project/actionlint-py/{pin}/"
    assert ran(workflow(given), given=given) == Verdict(
        status=Failed(
            reason=Reason(text=f"actionlint {pin} not fetched from {source}"),
        ),
    )
    assert len(log(given, check="workflows").splitlines()) == 1


def test_workflows_is_skipped_on_a_machine_without_uvx(uvx: Path) -> None:
    given = linting(uvx, fetch=NOT_STARTED)
    assert ran(workflow(given), given=given) == Verdict(
        status=Skipped(
            reason=Reason(text="uvx not installed", fix="install uvx"),
        ),
    )


def test_doc_links_reports_a_link_to_no_project_path(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "README.md": (
                "[a](docs/other.md#title) [b](docs/other.md#nope) [c](gone.md)\n"
            ),
            "docs/other.md": "# Title\n",
        }),
    )
    given = context(root)
    check = repository_check("doc-links", given)
    assert (check.name, check.tools) == ("doc-links", ())
    assert ran(check, given=given) == Verdict(status=Failed())
    assert log(given, check="doc-links").splitlines() == [
        "README.md: docs/other.md#nope; fix: use an existing heading anchor",
        "README.md: gone.md; fix: link to an existing project path",
        "Found 2 issues",
    ]


def test_doc_links_checks_the_documents_of_a_project_in_a_subfolder(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "README.md": "[gone](gone.md)\n",
            "part/README.md": "[up](../README.md) [gone](gone.md)\n",
        }),
    )
    given = context(root / "part")
    check = repository_check("doc-links", given)
    assert ran(check, given=given) == Verdict(status=Failed())
    assert log(given, check="doc-links").splitlines() == [
        "README.md: gone.md; fix: link to an existing project path",
        "Found 1 issues",
    ]


def test_the_markdown_check_judges_a_part_by_its_own_paths(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "NOTES.md": "Outside the part.\n",
            "part/README.md": "Part.\n",
            "part/docs/guide.md": "Guide.\n",
        }),
    )
    given = context(root / "part")
    assert isinstance(
        ran(repository_check("markdown", given), given=given).status,
        Failed,
    )
    assert log(given, check="markdown").splitlines() == [
        (
            "docs/guide.md: is Markdown, which only AGENTS.md, CLAUDE.md,"
            " README.md, PRINCIPLES.md, GLOSSARY.md may be, besides a"
            " skill's files in .agents/skills/<name>/ and the specs and fixture folders"
            " `specs` and `fixtures` name in checks.toml; fix: put behaviour in tests, names"
            " or types, and research in a research issue"
        ),
        "Found 1 issues",
    ]


def test_the_markdown_check_passes_the_specs_folder_checks_toml_names(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": 'specs = "docs"\n',
            "docs/behaviours/x.md": "Spec.\n",
            "notes.md": "Notes.\n",
        }),
    )
    tracked(root)
    given = context(root)
    assert isinstance(
        ran(repository_check("markdown", given), given=given).status,
        Failed,
    )
    (found, _) = log(given, check="markdown").splitlines()
    assert found.startswith("notes.md: is Markdown")


def test_markdown_passes_in_declared_fixture_folders(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": (
                'fixtures = ["tests/data", "examples/samples", "stray.md"]\n'
            ),
            "tests/data/nested/spec.md": "Fixture.\n",
            "examples/samples/README.md": "Fixture.\n" * 30,
            "tests/database/spec.md": "Stray.\n",
            "stray.md": "A fixture path must be a folder.\n",
        }),
    )
    tracked(root)
    given = context(root)
    assert isinstance(
        ran(repository_check("markdown", given), given=given).status,
        Failed,
    )
    stray, found, summary = log(given, check="markdown").splitlines()
    assert stray.startswith("stray.md: is Markdown")
    assert found.startswith("tests/database/spec.md: is Markdown")
    assert summary == "Found 2 issues"


def test_glossary_reports_a_term_the_glossary_avoids(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "GLOSSARY.md": GLOSSARY,
            "README.md": "Start the pipeline.\n",
        }),
    )
    given = context(root)
    check = repository_check("glossary", given)
    assert check.name == "glossary"
    assert ran(check, given=given) == Verdict(status=Failed())
    assert log(given, check="glossary").splitlines() == [
        'README.md:1: "pipeline"; fix: use "Run"',
        "Found 1 issues",
    ]
    assert ran(repository_check("doc-links", given), given=given) == Verdict(
        status=Passed(),
    )
    assert log(given, check="doc-links") == PASSED


def test_unreadable_document_has_no_digest_and_fails_the_check(
    root: Path,
) -> None:
    _ = (root / "README.md").write_bytes(b"# \xff\n")
    tracked(root)
    given = context(root)
    check = repository_check("doc-links", given)
    grain = check.units.grain
    assert isinstance(grain, ProjectedPart)
    assert runtime.run(grain.digest()) == Ok(None)
    result = ran(check, given=given)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert result.status.reason.text.startswith("README.md is not UTF-8: ")
    assert log(given, check="doc-links") == (
        f"doc-links: {result.status.reason.text}\n"
    )


def test_the_document_and_mode_checks_name_why_they_need_a_git_worktree(
    tmp_path: Path,
) -> None:
    work = tmp_path / "work"
    write(work, files=FrozenOrderedDict.of({"README.md": "[gone](gone.md)\n"}))
    given = replace(context(work), snapshot=NO_REPOSITORY)
    skipped = Verdict(
        status=Skipped(reason=Reason(text=NO_REPOSITORY.error.message)),
    )
    for check in (
        repository_check("doc-links", given),
        repository_check("glossary", given),
        repository_check("mode", given),
    ):
        assert check.run == skipped
    for scanned in (
        repository_check("doc-links", given),
        repository_check("mode", given),
    ):
        assert ran(scanned, given=given) == skipped


def test_mode_reports_a_script_that_is_not_executable(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "run.py": SCRIPT,
            "notes.txt": "#! not a script\n",
        }),
    )
    tracked(root)
    given = context(root)
    check = repository_check("mode", given)
    assert (check.name, check.tools) == ("mode", ())
    assert isinstance(ran(check, given=given).status, Failed)
    finding, summary = log(given, check="mode").splitlines()
    assert finding.startswith("run.py: starts with `#!/`")
    assert "`chmod +x -- run.py` and" in finding
    assert "`git update-index --chmod=+x -- run.py`" in finding
    assert summary == "Found 1 issues"


def test_mode_passes_rust_inner_attributes_and_executable_scripts(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/lib.rs": "#![no_std]\n",
            "run.py": SCRIPT,
        }),
    )
    (root / "run.py").chmod(0o755)
    tracked(root)
    given = context(root)
    assert ran(repository_check("mode", given), given=given) == Verdict(
        status=Passed(),
    )
    assert log(given, check="mode") == PASSED


def test_mode_tells_the_index_from_the_worktree(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"run.py": SCRIPT, "part/app.py": ""})
    )
    tracked(root)
    (root / "run.py").chmod(0o755)
    given = context(root / "part")
    check = repository_check("mode", given)
    assert isinstance(ran(check, given=given).status, Failed)
    finding, _ = log(given, check="mode").splitlines()
    assert "chmod +x" not in finding
    assert "`git update-index --chmod=+x -- run.py`" in finding


def test_mode_reports_a_shebang_only_the_worktree_holds(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({"run.py": "echo hello\n", "new.py": ""}),
    )
    tracked(root)
    write(
        root,
        files=FrozenOrderedDict.of({"run.py": SCRIPT, "untracked.py": SCRIPT}),
    )
    given = context(root)
    assert isinstance(
        ran(repository_check("mode", given), given=given).status,
        Failed,
    )
    finding, summary = log(given, check="mode").splitlines()
    assert finding.startswith("run.py: starts with `#!/`")
    assert "fix: run `chmod +x -- run.py` from" in finding
    assert summary == "Found 1 issues"


def test_mode_reads_no_worktree_mode_where_git_does_not_track_it(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "run.py": SCRIPT,
            "later.py": "echo hello\n",
        }),
    )
    (root / "run.py").chmod(0o755)
    tracked(root)
    (root / "run.py").chmod(0o644)
    write(root, files=FrozenOrderedDict.of({"later.py": SCRIPT}))
    given = context(root)
    check = repository_check("mode", given)
    assert isinstance(ran(check, given=given).status, Failed)
    pygit2.Repository(str(root)).config.set_multivar(
        "core.filemode",
        "^",
        "false",
    )
    untracking = context(root)
    assert ran(check, given=untracking) == Verdict(status=Passed())


def test_mode_passes_a_script_the_repository_excepts(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"run.py": SCRIPT, "part/app.py": ""})
    )
    tracked(root)
    given = context(root / "part")
    check = repository_check("mode", given)
    write(
        root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("run.py", rule="mode"),
        }),
    )
    tracked(root)
    excepted = context(root / "part")
    assert ran(check, given=excepted) == Verdict(status=Passed())
    assert log(excepted, check="mode") == PASSED
    write(
        root, files=FrozenOrderedDict.of({"exceptions.toml": "[[exception]]\n"})
    )
    assert isinstance(ran(check, given=context(root / "part")).status, Failed)
    *_, finding, summary = log(given, check="mode").splitlines()
    assert finding.startswith("run.py: starts with `#!/`")
    assert summary == "Found 1 issues"


def test_mode_reports_exceptions_that_are_not_utf8(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"run.py": SCRIPT, "part/app.py": ""})
    )
    _ = (root / "exceptions.toml").write_bytes(b"# \xe9\n")
    tracked(root)
    given = context(root / "part")
    result = ran(repository_check("mode", given), given=given)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert result.status.reason.text.startswith(
        "exceptions.toml is not UTF-8: "
    )
    assert log(given, check="mode") == f"mode: {result.status.reason.text}\n"


def test_duplication_runs_over_the_whole_project(root: Path) -> None:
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


def test_accepted_passes_a_clean_outcome_and_tells_a_failed_one(
    tmp_path: Path,
) -> None:
    given = Context(
        project=tmp_path,
        standards=STANDARDS,
        pins=PINS,
        snapshot=NO_REPOSITORY,
        logs=tmp_path,
    )
    clean = Outcome(
        lines=FrozenList(("ok",)),
        writes=FrozenOrderedDict.of({"o.txt": "x"}),
    )

    def clean_outcome() -> Ok[Outcome]:
        return Ok(clean)

    def failed_outcome() -> Ok[Outcome]:
        return Ok(Outcome(lines=FrozenList(("bad",)), status=1))

    assert accepted(given, check="lint", judge=clean_outcome) == clean
    assert (tmp_path / "o.txt").read_text(encoding="utf-8") == "x"
    assert accepted(
        given,
        check="lint",
        judge=failed_outcome,
    ) == Verdict(status=Failed())
    assert log(given, check="lint") == "bad\n"


def test_a_malformed_record_fails_the_check_with_its_message(
    tmp_path: Path,
) -> None:
    given = Context(
        project=tmp_path,
        standards=STANDARDS,
        pins=PINS,
        snapshot=NO_REPOSITORY,
        logs=tmp_path,
    )

    def malformed() -> Err[Malformed]:
        return Err(Malformed(message="a.json: bad"))

    assert accepted(
        given,
        check="lint",
        judge=malformed,
    ) == Verdict(status=Failed(reason=Reason(text="a.json: bad")))
    assert log(given, check="lint") == "lint: a.json: bad\n"


def test_mode_reports_a_shell_script_by_its_suffix_or_its_shebang(
    root: Path,
) -> None:
    shells = FrozenOrderedDict.of({
        "tools/build.sh": "echo built\n",
        "tools/run": "#!/usr/bin/env -S bash -eu\necho ran\n",
        "tools/old": "#!/bin/sh\n",
    })
    write(
        root,
        files=FrozenOrderedDict.of({
            **shells,
            "tools/app": SCRIPT,
            "notes.txt": "see build.sh\n",
        }),
    )
    for name in ("run", "old", "app"):
        (root / "tools" / name).chmod(0o755)
    tracked(root)
    given = context(root)
    assert isinstance(
        ran(repository_check("mode", given), given=given).status,
        Failed,
    )
    *findings, summary = log(given, check="mode").splitlines()
    fix = (
        "is a shell script; fix: rewrite it in Python, or, if it can't apply,"
        " a `shell-script` exception with its reason"
    )
    assert findings == [f"{path}: {fix}" for path in sorted(shells)]
    assert summary == "Found 3 issues"


def test_mode_passes_a_shell_script_the_repository_excepts(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"tools/build.sh": "echo built\n"}))
    write(
        root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("tools/build.sh", rule="shell-script"),
        }),
    )
    tracked(root)
    given = context(root)
    assert ran(repository_check("mode", given), given=given) == Verdict(
        status=Passed(),
    )
    (root / "tools/build.sh").unlink()
    tracked(root)
    stale = context(root)
    assert isinstance(
        ran(repository_check("mode", stale), given=stale).status,
        Failed,
    )
    assert "matches no finding" in log(stale, check="mode")


def test_mode_reports_yaml_outside_the_places_its_tool_reads_only_yaml(
    root: Path,
) -> None:
    allowed = FrozenOrderedDict.of({
        ".github/workflows/checks.yml": "on: push\n",
        ".github/actions/build/action.yaml": "runs: {}\n",
        "lint/sgconfig.yml": "ruleDirs: [rules]\n",
        "lint/rules/rule.yml": "id: rule\n",
        "lint/tests/rule-test.yml": "id: rule\n",
    })
    found = FrozenOrderedDict.of({
        "config.yml": "a: 1\n",
        "deploy/compose.yaml": "b: 2\n",
    })
    write(root, files=FrozenOrderedDict.of({**allowed, **found}))
    tracked(root)
    given = context(root)
    assert isinstance(
        ran(repository_check("mode", given), given=given).status,
        Failed,
    )
    *findings, summary = log(given, check="mode").splitlines()
    fix = (
        "is YAML; fix: rewrite it as TOML, or, if its tool reads only YAML,"
        " a `yaml-config` exception with its reason"
    )
    assert findings == [f"{path}: {fix}" for path in found]
    assert summary == "Found 2 issues"


def test_mode_passes_yaml_the_repository_excepts(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"compose.yaml": "services: {}\n"}))
    write(
        root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("compose.yaml", rule="yaml-config"),
        }),
    )
    tracked(root)
    given = context(root)
    assert ran(repository_check("mode", given), given=given) == Verdict(
        status=Passed(),
    )
    (root / "compose.yaml").unlink()
    tracked(root)
    stale = context(root)
    assert isinstance(
        ran(repository_check("mode", stale), given=stale).status,
        Failed,
    )
    assert "matches no finding" in log(stale, check="mode")


ACTION: Final = ".github/actions/build/action.yml"
SCRIPTED: Final = """\
runs:
  using: composite
  steps:
    - shell: bash
      run: |
        for part in a b; do
          make "$part"
        done
    - shell: python
      run: print(1)
"""


def test_workflows_checks_the_steps_of_an_action_without_actionlint(
    uvx: Path,
) -> None:
    (uvx / WORKFLOW).unlink()
    write(uvx, files=FrozenOrderedDict.of({ACTION: SCRIPTED}))
    given = linting(uvx)
    assert isinstance(ran(workflow(given), given=given).status, Failed)
    first, second, summary = log(given, check="workflows").splitlines()
    assert first.startswith(f"{ACTION}: step 1 uses `for`, `;` [workflows/run]")
    assert second.startswith(f"{ACTION}: step 2 uses `shell: python`")
    assert summary == "Found 2 issues"
    write(
        uvx,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry(ACTION, rule="workflows/run"),
        }),
    )
    tracked(uvx)
    excepted = linting(uvx)
    assert ran(workflow(excepted), given=excepted) == Verdict(status=Passed())


PARTS: Final = """\
[[part]]
language = "python"
path = "app"

[[part]]
language = "rust"
path = "crates/core"

[[part]]
language = "python"
path = "."
checks = ["mode"]
"""
SOURCES: Final = FrozenOrderedDict.of({
    "app/main.py": "",
    "crates/core/src/lib.rs": "",
    "crates/core/Cargo.toml": "",
    "tools/run.py": "",
    "crates/web/index.ts": "",
    "README.md": "",
})


def parts_context(root: Path, *, logs: Path | None = None) -> Context:
    return replace(
        context(root, logs=logs),
        languages=FrozenOrderedDict.of({
            "python": Files(
                files=declared_globs(("**/*.py",)), tests=FrozenList()
            ),
            "rust": Files(
                files=declared_globs(("**/*.rs",)), tests=FrozenList()
            ),
            "typescript": Files(
                files=declared_globs(("**/*.ts",)), tests=FrozenList()
            ),
        }),
    )


def test_parts_counts_a_part_with_explicit_checks_for_its_language(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({**SOURCES, "checks.toml": PARTS}))
    tracked(root)
    given = parts_context(root)
    check = repository_check("parts", given)
    assert check.name == "parts"
    result = ran(check, given=given)
    lines = log(given, check="parts").splitlines()
    indexed = FrozenList(entry.path for entry in ok(given.snapshot).index)
    assert isinstance(result.status, Failed), (lines, indexed)
    assert len(lines) == 2, (lines, indexed)
    web, summary = lines
    assert web.startswith("crates/web/index.ts: is typescript source that no")
    assert "fix: declare a part of that language" in web
    assert summary == "Found 1 issues"


def test_parts_passes_source_the_repository_excepts_and_flags_stale_entries(
    root: Path,
) -> None:
    excepted = entry("crates/web/*", rule="parts")
    write(
        root,
        files=FrozenOrderedDict.of({
            **SOURCES,
            "checks.toml": PARTS,
            "exceptions.toml": excepted,
        }),
    )
    tracked(root)
    given = parts_context(root)
    result = ran(repository_check("parts", given), given=given)
    indexed = FrozenList(entry.path for entry in ok(given.snapshot).index)
    assert result == Verdict(status=Passed()), (
        log(given, check="parts"),
        indexed,
    )
    assert log(given, check="parts") == PASSED
    write(
        root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": excepted + entry("app/main.py", rule="parts"),
        }),
    )
    (root.parent / "stale").mkdir()
    stale = parts_context(root, logs=root.parent / "stale")
    assert isinstance(
        ran(repository_check("parts", stale), given=stale).status,
        Failed,
    )
    finding, _ = log(stale, check="parts").splitlines()
    assert finding.startswith(
        "exceptions.toml (app/main.py, parts): matches no",
    )


def test_parts_passes_a_project_that_declares_no_parts(root: Path) -> None:
    write(root, files=SOURCES)
    tracked(root)
    given = parts_context(root)
    assert ran(repository_check("parts", given), given=given) == Verdict(
        status=Passed(),
    )
    assert log(given, check="parts") == "No parts declared\n"


def test_parts_fails_on_a_part_it_cannot_read(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "cobol"\npath = "."\n',
        }),
    )
    tracked(root)
    given = parts_context(root)
    assert ran(repository_check("parts", given), given=given) == Verdict(
        status=Failed(),
    )
    problem, _ = log(given, check="parts").splitlines()
    assert "has no known language" in problem
    write(root, files=FrozenOrderedDict.of({"checks.toml": 'specs = "."\n'}))
    tracked(root)
    (root.parent / "unfit").mkdir()
    unfit = parts_context(root, logs=root.parent / "unfit")
    _ = ran(repository_check("parts", unfit), given=unfit)
    (first, *_) = log(unfit, check="parts").splitlines()
    assert first == UNFIT_SPECS


def test_parts_reports_exceptions_that_are_not_utf8(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"checks.toml": PARTS}))
    _ = (root / "exceptions.toml").write_bytes(b"\xff")
    tracked(root)
    broken = parts_context(root)
    result = ran(repository_check("parts", broken), given=broken)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert result.status.reason.text.startswith(
        "exceptions.toml is not UTF-8: "
    )
    assert log(broken, check="parts") == f"parts: {result.status.reason.text}\n"


def test_parts_names_why_it_needs_a_git_worktree(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({**SOURCES, "checks.toml": PARTS}))
    tracked(root)
    check = repository_check("parts", parts_context(root))
    bare = replace(parts_context(root), snapshot=NO_REPOSITORY)
    skipped = Verdict(
        status=Skipped(reason=Reason(text=NO_REPOSITORY.error.message)),
    )
    assert repository_check("parts", bare).run == skipped
    assert ran(check, given=bare) == skipped


def rule_tested(invocation: Invocation) -> Finished:
    _, *arguments = invocation.argv
    told = f"{' '.join(arguments)}\n".encode()
    return Finished(status=int("b/sgconfig.yml" in arguments), stdout=told)


def test_rule_cases_test_the_selected_rules_of_each_config(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a/sgconfig.yml": RULES_CONFIG,
            "a/rules/x.y.yml": "",
            "a/rules/w.yml": "",
            "b/sgconfig.yml": RULES_CONFIG,
            "b/rules/z.yml": "",
        }),
    )
    tracked(root)
    given = context(root, tools=faked(rule_tested))
    check = repository_check("rule-cases", given)
    assert check.tools == ("AST_GREP",)
    assert ran(check, given=given) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet(("a/rules/w.yml", "a/rules/x.y.yml")),
    )
    _ = (given.logs / "rule-cases.log").unlink()
    chosen = ("a/rules/x.y.yml", "a/rules/w.yml", "b/rules/z.yml", "gone.yml")
    assert cased(given, selected=FrozenList(chosen)) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet(chosen[:2]),
    )
    pinned = f"-q --from ast-grep-cli=={PINS.AST_GREP} ast-grep test"
    tested = f"{pinned} --config {{}}/sgconfig.yml --skip-snapshot-tests"
    assert log(given, check="rule-cases").splitlines() == [
        f"{tested.format('a')} --filter ^(?:x\\.y|w)$",
        f"{tested.format('b')} --filter ^(?:z)$",
    ]
    assert cased(given, selected=FrozenList(chosen[:2])) == Verdict(
        status=Passed()
    )
    missing = context(root, tools=faked(printed(status=NOT_STARTED)))
    assert cased(missing, selected=FrozenList(chosen)) == Verdict(
        status=Skipped(
            reason=Reason(text="uvx not installed", fix="install uvx"),
        ),
    )


def guided_rule(name: str, *, guidance: str) -> str:
    return f"id: {name}\nlanguage: python\n{guidance}rule:\n  pattern: x\n"


def test_rule_cases_fail_each_rule_without_a_note_or_a_known_topic(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a/sgconfig.yml": RULES_CONFIG,
            "a/rules/kept.yml": guided_rule(
                "kept",
                guidance="note: n\nmetadata:\n  topic: naming\n",
            ),
            "a/rules/bare.yml": guided_rule("bare", guidance=""),
            "a/rules/odd.yml": guided_rule(
                "odd",
                guidance="note: n\nmetadata:\n  topic: style\n",
            ),
            "a/rules/quiet.yml": guided_rule(
                "quiet",
                guidance="severity: hint\n",
            ),
        }),
    )
    tracked(root)
    given = context(root, tools=faked(printed()))
    selected = (
        "a/rules/kept.yml",
        "a/rules/bare.yml",
        "a/rules/odd.yml",
        "a/rules/quiet.yml",
    )
    assert cased(given, selected=FrozenList(selected)) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet(("a/rules/kept.yml", "a/rules/quiet.yml")),
    )
    assert log(given, check="rule-cases").splitlines()[-2:] == [
        (
            "a/rules/bare.yml: bare has no note and no topic; fix: give it a"
            " note and a topic"
        ),
        (
            "a/rules/odd.yml: odd has the topic style, which is not a topic;"
            " fix: give it one of the topics naming, immutability,"
            " control-flow, functions, types, errors, imports, layers,"
            " collections, text, tests, comments, modules"
        ),
    ]
