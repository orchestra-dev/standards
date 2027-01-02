from pathlib import Path
from typing import Final

import pygit2
import pytest
from standards_testkit.helpers import NO_REPOSITORY, entry, ok
from standards_testkit.shells import context, log
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.effect import settled
from std.record import amend, to
from std.result import Ok

from checks.base.globs import declared_globs
from checks.base.modules import module_name
from checks.base.sides import Files
from checks.base.values import Failed, Passed, Reason, Skipped, Verdict
from checks.languages.repository import repository_checks
from checks.plan.declaration import (
    Checker,
    CheckWork,
    Context,
    Launches,
    Whole,
)
from checks.plan.parts import UNFIT_SPECS
from checks.plan.units import PART, ProjectedPart
lazy from checks.plan.declaration import Check

SCRIPT: Final = "#!/usr/bin/env python3\nprint(1)\n"
GLOSSARY: Final = """\
# Glossary

**Run**: the checks a part runs.
_Avoid_: pipeline
"""
PASSED: Final = "All checks passed\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


def unpoliced(_context: Context) -> CheckWork:
    return settled(Ok(Verdict(status=Passed())))


def repository_check(name: str, given: Context) -> Check:
    return next(
        check
        for check in repository_checks(given, policy=unpoliced, scan=unscanned)
        if check.name == name
    )


def repository_verdict(name: str, *, given: Context) -> Verdict:
    return ran(repository_check(name, given), given=given)


def unscanned(
    _context: Context,
    *,
    selected: OrderedSequence[str],
) -> CheckWork:
    passed = FrozenOrderedSet.of(selected)
    return settled(Ok(Verdict(status=Passed(), passed=passed)))


def test_the_core_lists_the_repository_checks_after_the_policy(
    tmp_path: Path,
) -> None:
    declared = repository_checks(
        context(tmp_path),
        policy=unpoliced,
        scan=unscanned,
    )
    assert FrozenList.of(check.name for check in declared) == (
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
        checkers=FrozenList(
            Checker(module=module_name(__name__), qualname="unpoliced")
        ),
        launches=Launches.NONE,
    )
    assert scan.units.tool == "ast-grep"
    assert amend(scan, to(Check, units=PART)) == Check(
        name="rules",
        run=unscanned,
        tools=FrozenList("AST_GREP"),
        checkers=FrozenList(
            Checker(module=module_name(__name__), qualname="unscanned")
        ),
        launches=Launches.PINNED,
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
        repository_verdict("markdown", given=given).status,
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
        repository_verdict("markdown", given=given).status,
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
        repository_verdict("markdown", given=given).status,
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
    assert repository_verdict("doc-links", given=given) == Verdict(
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
    assert (grain.digest() > runtime.run) == Ok(None)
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
    given = amend(context(work), to(Context, snapshot=NO_REPOSITORY))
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
    assert repository_verdict("mode", given=given) == Verdict(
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
        repository_verdict("mode", given=given).status,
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
    part = context(root / "part")
    assert isinstance(ran(check, given=part).status, Failed)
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
    result = repository_verdict("mode", given=given)
    assert isinstance(result.status, Failed)
    assert result.status.reason is not None
    assert result.status.reason.text.startswith(
        "exceptions.toml is not UTF-8: "
    )
    assert log(given, check="mode") == f"mode: {result.status.reason.text}\n"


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
        repository_verdict("mode", given=given).status,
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
    assert repository_verdict("mode", given=given) == Verdict(
        status=Passed(),
    )
    (root / "tools/build.sh").unlink()
    tracked(root)
    stale = context(root)
    assert isinstance(
        repository_verdict("mode", given=stale).status,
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
        repository_verdict("mode", given=given).status,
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
    assert repository_verdict("mode", given=given) == Verdict(
        status=Passed(),
    )
    (root / "compose.yaml").unlink()
    tracked(root)
    stale = context(root)
    assert isinstance(
        repository_verdict("mode", given=stale).status,
        Failed,
    )
    assert "matches no finding" in log(stale, check="mode")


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
    return amend(
        context(root, logs=logs),
        to(
            Context,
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
        ),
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
    indexed = FrozenList.of(entry.path for entry in ok(given.snapshot).index)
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
    result = repository_verdict("parts", given=given)
    indexed = FrozenList.of(entry.path for entry in ok(given.snapshot).index)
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
        repository_verdict("parts", given=stale).status,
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
    assert repository_verdict("parts", given=given) == Verdict(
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
    assert repository_verdict("parts", given=given) == Verdict(
        status=Failed(),
    )
    problem, _ = log(given, check="parts").splitlines()
    assert "has no known language" in problem
    write(root, files=FrozenOrderedDict.of({"checks.toml": 'specs = "."\n'}))
    tracked(root)
    (root.parent / "unfit").mkdir()
    unfit = parts_context(root, logs=root.parent / "unfit")
    _ = repository_verdict("parts", given=unfit)
    (first, *_) = log(unfit, check="parts").splitlines()
    assert first == UNFIT_SPECS


def test_parts_reports_exceptions_that_are_not_utf8(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"checks.toml": PARTS}))
    _ = (root / "exceptions.toml").write_bytes(b"\xff")
    tracked(root)
    broken = parts_context(root)
    result = repository_verdict("parts", given=broken)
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
    bare = amend(parts_context(root), to(Context, snapshot=NO_REPOSITORY))
    skipped = Verdict(
        status=Skipped(reason=Reason(text=NO_REPOSITORY.error.message)),
    )
    assert repository_check("parts", bare).run == skipped
    assert ran(check, given=bare) == skipped


def test_the_rule_scan_declares_configuration_and_utilities_but_no_test_cases(
    root: Path,
) -> None:
    for base in (root.parent / "packaged", root / "project"):
        write(
            base,
            files=FrozenOrderedDict.of({
                "rules/check.yml": "id: check\nlanguage: python\n",
                "tests/check-test.yml": "valid: []\n",
                "utils/helper.yml": "id: helper\n",
                "sgconfig.yml": "ruleDirs: [rules]\nutilDirs: [utils]\n",
            }),
        )
    tracked(root)
    checks = repository_checks(
        context(root),
        policy=unpoliced,
        scan=unscanned,
        shipped=((root.parent / "packaged/rules").as_posix(),),
    )
    _, scan, *_ = checks
    assert FrozenOrderedSet.of(
        Path(path).relative_to(root.parent).as_posix() for path in scan.shipped
    ) == FrozenOrderedSet(
        "packaged/sgconfig.yml",
        "packaged/sgconfig.yaml",
        "packaged/utils",
        "work/project/sgconfig.yml",
        "work/project/sgconfig.yaml",
        "work/project/utils",
    )
