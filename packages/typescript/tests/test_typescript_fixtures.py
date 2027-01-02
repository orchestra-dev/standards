import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from os import defpath, getenv, link, pathsep
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns
from signal import SIGKILL
from tempfile import mkdtemp
from time import monotonic, sleep
from typing import Final, assert_never, final

import checks.runtime.git
import pytest
from checks.base.values import Finding
from checks.runtime import process
from checks.runtime.budget import killed_descendants
from standards_testkit.end_to_end import PartRun, run_part
from standards_testkit.helpers import GIT, STANDARDS, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, record, to
lazy from checks.plan.results import Status
lazy from checks.plan.stream import CheckLine

from tests.web_fixtures import web_fixture

TYPESCRIPT: Final = (
    STANDARDS / "packages/typescript/src/standards_typescript/config"
)
FIXTURES: Final = TYPESCRIPT / "fixtures"
COMPLIANT: Final = "compliant"
COPIED: Final = FrozenList("stryker.config.json", "tsconfig.base.json")
NO_FILES: Final[FrozenOrderedDict[str, str]] = FrozenOrderedDict()

ANSI: Final = re.compile(r"\x1b\[[0-9;]*m")


@final
@record
class Verdict:
    outcome: str
    summary: str
    findings: str
    count: int = 0


@final
@record
class Checked:
    status: int
    checks: FrozenOrderedDict[str, Verdict]

    def failing(self) -> OrderedMapping[str, Verdict]:
        return FrozenOrderedDict.of_pairs(
            (name, verdict)
            for name, verdict in self.checks.items()
            if verdict.outcome not in {"ok", "flaky"}
        )


@final
@record
class Fixtures:
    root: Path
    template: Path
    blocked: Path | None = None

    def check(
        self,
        checks: OrderedSequence[str],
        files: OrderedMapping[str, str] = NO_FILES,
    ) -> Checked:
        return self.run(self.project(COMPLIANT, files), *checks)

    def run(self, project: Path, *checks: str) -> Checked:
        return checked(self.run_part(project, *checks))

    def run_part(
        self,
        project: Path,
        *checks: str,
        mode: str = "run",
    ) -> PartRun:
        return run_part(
            "typescript",
            *checks,
            project=project,
            mode=mode,
            environment=FrozenOrderedDict.of({
                "XDG_CACHE_HOME": str(self.root / "cache"),
                **self.path(),
            }),
        )

    def path(self) -> OrderedMapping[str, str]:
        if self.blocked is None:
            return NO_FILES
        inherited = getenv("PATH", defpath)
        return FrozenOrderedDict.of({
            "PATH": f"{self.blocked}{pathsep}{inherited}",
        })

    def project(self, tree: str, files: OrderedMapping[str, str]) -> Path:
        work = Path(mkdtemp(prefix=f"{tree}.", dir=self.root))
        project = work / "project"
        lay(self.template, work)
        if tree != COMPLIANT:
            lay(FIXTURES / tree, project)
        for path, text in files.items():
            target = project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            baseline = (
                target.read_text() + "\n"
                if path == "exceptions.toml" and target.is_file()
                else ""
            )
            _ = target.write_text(baseline + text, newline="\n")
        if tree != COMPLIANT or files:
            _ = git(project, "add", "-A")
            if git(project, "diff", "--cached", "--name-only"):
                _ = git(project, "commit", "-q", "-m", "overlay")
        _ = copytree(
            self.template / "project" / "node_modules",
            project / "node_modules",
            symlinks=True,
            copy_function=link,
        )
        return project


def lay(source: Path, target: Path) -> None:
    if source.is_dir():
        _ = copytree(
            source,
            target,
            ignore=ignore_patterns("node_modules"),
            dirs_exist_ok=True,
        )
    else:
        _ = copyfile(source, target)


def finding_line(finding: Finding) -> str:
    place = (
        f"{finding.path}:{finding.line}: "
        if finding.line
        else f"{finding.path}: "
        if finding.path
        else ""
    )
    return f"{place}{finding.message} [{finding.rule}]"


def outcome_of(status: Status) -> str:
    match status:
        case "passed" | "recorded":
            return "ok"
        case "flaky":
            return "flaky"
        case "skipped":
            return "skip"
        case "failed" | "unproven":
            return "FAIL"
        case _:
            assert_never(status)


def verdict_of(result: CheckLine) -> Verdict:
    log = (
        Path(result.logged.log).read_text(encoding="utf-8", errors="replace")
        if result.logged
        else ""
    )
    plain = ANSI.sub("", log)
    *_, last = ("", *plain.splitlines())
    summary = (
        result.status
        if result.status in {"passed", "recorded"}
        else "no recorded pass"
        if result.status == "unproven"
        else result.reason.text
        if result.reason
        else last
    )
    lines = "".join(
        f"{finding_line(found)}\n"
        for found in result.findings
        if found.message not in plain
    )
    return Verdict(
        outcome=outcome_of(result.status),
        summary=summary,
        findings=plain + lines,
        count=len(result.findings),
    )


def tally(verdict: Verdict) -> str:
    [line] = (
        line
        for line in verdict.findings.splitlines()
        if line.strip().startswith("Tests ")
    )
    return line


def checked(run: PartRun) -> Checked:
    verdicts = FrozenList.of(
        (result.check, verdict_of(result)) for result in run.checks
    )
    return Checked(
        status=run.status,
        checks=FrozenOrderedDict.of_pairs(
            (
                check,
                next(
                    (
                        failed
                        for name, failed in verdicts
                        if name == check and failed.outcome == "FAIL"
                    ),
                    verdict,
                ),
            )
            for check, verdict in verdicts
        ),
    )


def git(directory: Path, *arguments: str) -> str:
    done = checks.runtime.git.git(GIT, *arguments, directory=str(directory))
    assert done.returncode == 0, done.stderr
    return done.stdout


def npm(project: Path, *arguments: str) -> None:
    done = process.run("npm", *arguments, cwd=str(project))
    assert done.returncode == 0, done.stderr


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory: pytest.TempPathFactory) -> Fixtures:
    root = tmp_path_factory.mktemp("typescript")
    template = root / "template"
    project = template / "project"
    lay(FIXTURES / COMPLIANT, project)
    for name in COPIED:
        lay(TYPESCRIPT / name, project / name)
    _ = git(template, "init", "-q", "--bare", "origin.git")
    _ = git(project, "init", "-q")
    _ = git(project, "config", "user.name", "fixture")
    _ = git(project, "config", "user.email", "fixture@example.com")
    _ = git(project, "remote", "add", "origin", "../origin.git")
    _ = git(project, "add", "-A")
    _ = git(project, "commit", "-q", "-m", "baseline")
    npm(project, "ci", "--no-audit", "--no-fund", "--loglevel=error")
    return Fixtures(root=root, template=template)


def test_fixture_projects_share_a_baseline_and_isolate_changes(
    fixtures: Fixtures,
) -> None:
    path = "packages/core/src/extra.ts"
    baseline = fixtures.project(COMPLIANT, NO_FILES)
    overlaid = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict.of({
            path: web_fixture(
                "test_typescript_fixtures/fixture-projects-share-a-baseline-and-isolate-changes-overlaid.ts"
            )
        }),
    )
    assert git(overlaid, "rev-parse", "HEAD^") == git(
        baseline,
        "rev-parse",
        "HEAD",
    )
    assert (
        git(
            overlaid,
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "-r",
            "HEAD",
        ).strip()
        == path
    )
    assert not (baseline / path).exists()
    assert git(baseline, "remote", "get-url", "origin") == git(
        overlaid,
        "remote",
        "get-url",
        "origin",
    )
    _ = git(overlaid, "push", "origin", "HEAD:refs/heads/overlay")
    assert not git(baseline, "ls-remote", "origin", "refs/heads/overlay")


RUNS: Final = web_fixture("test_typescript_fixtures/runs.ts")


MUTATED_RUNS: Final = web_fixture("test_typescript_fixtures/mutated-runs.ts")
PROPERTY_TEST: Final = "packages/core/src/property-profile.test.ts"
PROFILE: Final = web_fixture("test_typescript_fixtures/profile.ts")


FULL_RUNS: Final = FrozenOrderedDict.of({
    PROPERTY_TEST: PROFILE,
    "packages/core/src/runs.test.ts": RUNS.replace("{fast}", "1000").replace(
        "{slow}",
        "1000",
    ),
})


STATIC_CHECKS: Final = FrozenList(
    "exceptions",
    "rules",
    "workflows",
    "doc-links",
    "glossary",
    "markdown",
    "mode",
    "parts",
    "format",
    "lint",
    "types",
    "unused",
)

TESTED_CHECKS: Final = FrozenList(*STATIC_CHECKS, "unused-tests", "test")


def test_only_declared_vitest_setup_files_may_register_hooks(
    fixtures: Fixtures,
) -> None:
    hooks = web_fixture(
        "test_typescript_fixtures/only-declared-vitest-setup-files-may-register-hooks-hooks.ts"
    )
    setup = "packages/core/src/recording.ts"
    config = "vitest.config.ts"
    project = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict.of({
            setup: hooks,
            config: web_fixture(
                "test_typescript_fixtures/only-declared-vitest-setup-files-may-register-hooks-project.ts"
            ),
            "tsconfig.json": '{"extends":"./tsconfig.base.json","include":["packages","vitest.config.ts"]}\n',
        }),
    )
    allowed = fixtures.run_part(project, "rules")
    assert allowed.status == 0, allowed.output
    assert fixtures.run_part(project, "rules", mode="verify").status == 0

    _ = (project / config).write_text(
        web_fixture(
            "test_typescript_fixtures/only-declared-vitest-setup-files-may-register-hooks.ts"
        ),
        encoding="utf-8",
    )
    _ = git(project, "add", config)
    assert fixtures.run_part(project, "rules", mode="verify").status == 1
    rechecked = fixtures.run_part(project, "rules")
    assert rechecked.status == 1, rechecked.output
    assert FrozenList.of(
        (str(finding.path), finding.line)
        for result in rechecked.checks
        for finding in result.findings
        if finding.rule == "setup-from-helpers"
    ) == FrozenList((setup, 2), (setup, 3))


def test_undeclared_hook_files_are_refused_regardless_of_name(
    fixtures: Fixtures,
) -> None:
    hooks = web_fixture(
        "test_typescript_fixtures/undeclared-hook-files-are-refused-regardless-of-name-hooks.ts"
    )
    passing = "packages/core/src/recording.ts"
    refused = "packages/core/src/sub/recording.ts"
    test_file = "packages/core/src/example.test.ts"
    result = fixtures.check(
        FrozenList("rules"),
        FrozenOrderedDict.of({
            passing: hooks,
            refused: hooks,
            test_file: hooks,
            "vitest.config.ts": web_fixture(
                "test_typescript_fixtures/undeclared-hook-files-are-refused-regardless-of-name-vitest-config.ts"
            ),
            "tsconfig.json": '{"extends":"./tsconfig.base.json","include":["packages","vitest.config.ts"]}\n',
        }),
    ).checks.get("rules")
    assert result is not None
    assert result.outcome == "FAIL"
    assert f"{refused}:2:" in result.findings
    assert f"{test_file}:2:" in result.findings
    assert f"{passing}:2:" not in result.findings


def function_limits(*, lines: int, statements: int) -> str:
    template = web_fixture("test_typescript_fixtures/parity-limits.ts")
    entry, call = (
        line
        for line in template.splitlines(keepends=True)
        if line.startswith("  ")
    )
    return template.replace(entry, entry * (lines - 2)).replace(
        call, call * statements
    )


def test_the_lint_profile_enforces_typescript_parity(
    fixtures: Fixtures,
) -> None:
    passing = web_fixture(
        "test_typescript_fixtures/the-lint-profile-enforces-typescript-parity-passing.ts"
    )
    refused = (
        passing
        .replace('case "done":', "default:")
        .replace(
            "fourth: number): number =>\n  first + second + third + fourth;",
            "fourth: number, fifth: number): number =>\n  first + second + third + fourth + fifth;",
        )
        .replace(
            web_fixture(
                "test_typescript_fixtures/the-lint-profile-enforces-typescript-parity-refused.ts"
            ),
            web_fixture(
                "test_typescript_fixtures/the-lint-profile-enforces-typescript-parity-refused-3.ts"
            ),
        )
        .replace('typeof value === "string" ? value : ""', "value as string")
        .replace('value[FIRST] ?? ""', "value[FIRST]!")
        .replace(
            web_fixture(
                "test_typescript_fixtures/the-lint-profile-enforces-typescript-parity-refused-5.ts"
            ),
            web_fixture(
                "test_typescript_fixtures/the-lint-profile-enforces-typescript-parity-refused-7.ts"
            ),
        )
    )
    path = "packages/core/src/parity.ts"
    lint = FrozenList("lint")
    limits = "packages/core/src/limits.ts"
    fields = "packages/core/src/fields.ts"
    good = fixtures.check(
        lint,
        FrozenOrderedDict.of({
            path: passing,
            limits: function_limits(lines=40, statements=20),
            fields: web_fixture("test_typescript_fixtures/parity-declared.ts"),
        }),
    )
    assert good.status == 0, good.failing()

    bad = fixtures.check(
        lint,
        FrozenOrderedDict.of({
            path: refused,
            limits: function_limits(lines=41, statements=21),
            fields: web_fixture("test_typescript_fixtures/parity-dynamic.ts"),
        }),
    )
    verdict = bad.checks.get("lint")
    assert verdict is not None
    assert verdict.outcome == "FAIL", verdict
    for rule in (
        "switch-exhaustiveness-check",
        "max-params",
        "no-param-reassign",
        "consistent-type-assertions",
        "no-non-null-assertion",
        "max-depth",
        "max-lines-per-function",
        "max-statements",
        "no-explicit-any",
        "no-else-return",
        "no-shadow",
        "no-eval",
        "dot-notation",
        "Unexpected use of 'Reflect'",
        "Unexpected use of 'Proxy'",
        "no-restricted-properties",
    ):
        assert rule in verdict.findings, verdict.findings


def assert_workflows_only_skipped(run: Checked) -> None:
    assert run.status == 0, run.failing()
    assert run.failing() == FrozenOrderedDict.of({
        "workflows": Verdict(
            outcome="skip",
            summary="no workflows in .github/workflows",
            findings="",
        ),
    })


def assert_full(test: Verdict | None) -> None:
    assert test is not None
    assert "checks 1000 cases when slow" in test.findings
    assert "uses the shared fast-check profile" in test.findings
    assert "skipped" not in tally(test)
    assert "Coverage report from v8" in test.findings


def assert_one_install(home: Path) -> None:
    lock = TYPESCRIPT / "tools" / "package-lock.json"
    digest = sha256(lock.read_bytes()).hexdigest()[:16]
    [install] = (home / "cache" / "standards" / "typescript-tools").iterdir()
    assert install.name == digest
    assert FrozenOrderedSet.of(
        path.name for path in install.iterdir()
    ) == FrozenOrderedSet("node_modules", "package-lock.json", "package.json")


def block_npm(home: Path) -> None:
    for command in ("npm", "npx"):
        blocked = home / command
        _ = blocked.write_text("#!/bin/sh\nexit 99\n", newline="\n")
        blocked.chmod(0o755)


def test_concurrent_tool_installs_are_reused_without_npm_or_npx(
    fixtures: Fixtures,
    tmp_path: Path,
) -> None:
    shared = Fixtures(root=tmp_path, template=fixtures.template)
    first = shared.project(COMPLIANT, FULL_RUNS)
    second = shared.project(COMPLIANT, FULL_RUNS)
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = (
            pool.submit(shared.run, first, *TESTED_CHECKS),
            pool.submit(shared.run, second, *TESTED_CHECKS),
        )
        for run in runs:
            cold = run.result()
            assert_workflows_only_skipped(cold)
            assert FrozenList.of(cold.checks) == TESTED_CHECKS
            assert_full(cold.checks.get("test"))
    assert_one_install(tmp_path)
    block_npm(tmp_path)
    _ = git(first, "update-ref", "-d", "refs/notes/checks")
    warm = amend(shared, to(Fixtures, blocked=tmp_path)).run(
        first,
        "format",
        "types",
        "unused",
        "unused-tests",
    )
    assert warm.status == 0, warm.failing()
    assert FrozenList.of(warm.checks) == (
        "format",
        "types",
        "unused",
        "unused-tests",
    )

    assert_passes_until_committed(shared, second)


def assert_passes_until_committed(fixtures: Fixtures, project: Path) -> None:
    flags = ("format", "lint")
    broken = "packages/core/src/broken.ts"
    _ = (project / broken).write_text(
        web_fixture(
            "test_typescript_fixtures/assert-passes-until-committed.ts"
        ),
        newline="\n",
    )
    untracked = fixtures.run(project, *flags)
    assert untracked.status == 0, untracked.failing()
    for check in flags:
        verdict = untracked.checks.get(check)
        assert verdict is not None
        assert verdict.summary == "passed"
    _ = git(project, "add", broken)
    _ = git(project, "commit", "-qm", "Commit the broken file")
    committed = fixtures.run(project, *flags)

    assert committed.status == 1
    for failed_check in flags:
        failure = committed.checks.get(failed_check)
        assert failure is not None
        assert failure.outcome == "FAIL"
        assert broken in failure.findings


UNCOVERED: Final = "packages/core/src/uncovered.ts"
UNCOVERED_TEXT: Final = web_fixture(
    "test_typescript_fixtures/uncovered-text.ts"
)
HELPER: Final = "packages/core/test/named.ts"


def test_standalone_mutation_uses_the_fallback_config(
    fixtures: Fixtures,
) -> None:
    shell_manifest = "packages/shell/package.json"
    shell = (FIXTURES / COMPLIANT / shell_manifest).read_text(encoding="utf-8")
    project = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict.of({
            "packages/core/src/modes.test.ts": MUTATED_RUNS,
            "packages/shell/src/property-profile.test.ts": PROFILE.replace(
                "1000", "10"
            ),
            shell_manifest: shell.replace(
                '  "engines": {',
                '  "devDependencies": {"fast-check": "4.11.0"},\n  "engines": {',
            ),
            UNCOVERED: UNCOVERED_TEXT,
        }),
    )
    installed = project / "node_modules/fast-check"
    core = project / "packages/core/node_modules/fast-check"
    shell_install = project / "packages/shell/node_modules/fast-check"
    _ = copytree(installed, shell_install)
    core.parent.mkdir()
    _ = installed.rename(core)
    _ = git(project, "rm", "-q", "stryker.config.json")
    _ = git(project, "commit", "-q", "-m", "Mutate with the fallback config")
    measured = checked(fixtures.run_part(project, "mutation", mode="mutate"))
    assert measured.status == 0, measured.failing()
    assert FrozenList.of(measured.checks) == ("mutation",)
    mutation = measured.checks.get("mutation")
    assert mutation is not None
    assert "vitest test runner" in mutation.findings
    assert "1 killed, 0 survived, 0 untested" in mutation.findings
    assert f"{UNCOVERED}::empty: 0 killed, 0 survived, " in mutation.findings


BROKEN: Final = FrozenOrderedDict.of({
    "format": "packages/core/src/tabbed.ts",
    "lint": "packages/core/src/masked.ts",
    "types": "packages/core/src/mistyped.ts",
    "unused": "packages/core/src/casing.ts",
    "exceptions": "packages/core/src/suppressed.ts",
    "unused-tests": HELPER,
})
REFUSED: Final = web_fixture("test_typescript_fixtures/refused.ts")
BREAKS: Final = FrozenOrderedDict.of({
    "packages/core/src/tabbed.ts": (
        web_fixture("test_typescript_fixtures/breaks-tabbed.ts")
    ),
    "packages/core/src/masked.ts": (
        web_fixture("test_typescript_fixtures/breaks-masked.ts")
    ),
    "packages/core/src/mistyped.ts": web_fixture(
        "test_typescript_fixtures/breaks-mistyped.ts"
    ),
    "packages/core/src/casing.ts": (
        web_fixture("test_typescript_fixtures/breaks-casing.ts")
    ),
    "packages/core/src/suppressed.ts": (
        web_fixture("test_typescript_fixtures/breaks-suppressed.ts")
    ),
    HELPER: web_fixture("test_typescript_fixtures/breaks.ts"),
    PROPERTY_TEST: REFUSED,
})


def test_a_tree_breaking_each_static_check_fails_each_naming_its_file(
    fixtures: Fixtures,
) -> None:
    project = fixtures.project(COMPLIANT, BREAKS)
    result = fixtures.run_part(project, *STATIC_CHECKS, "unused-tests")
    assert result.status == 1, result.output
    run = checked(result)
    for check, path in BROKEN.items():
        verdict = run.checks.get(check)
        assert verdict is not None
        assert verdict.outcome == "FAIL", (check, verdict)
        assert path in verdict.findings, (check, verdict)
    lint = run.checks.get("lint")
    assert lint is not None
    assert (
        lint.findings.count("[Error/standards-test(nondeterministic-input)]")
        == 2
    )
    assert "Unexpected use of 'Date'" in lint.findings
    assert lint.findings.count("[Error/standards-test(property-profile)]") == 4
    assert (
        "configureGlobal replaces the shared fast-check profile"
        in lint.findings
    )
    assert (
        "resetConfigureGlobal replaces the shared fast-check profile"
        in lint.findings
    )
    assert "profile owns seed" in lint.findings
    assert "profile owns numRuns" in lint.findings


INSTRUMENTED: Final = "stryNS_9fa48"
MUTATED_COPIES: Final = FrozenList(
    "packages/*/src/*.ts", ".stryker-tmp/*/packages/*/src/*.ts"
)
MUTATION_START_SECONDS: Final = 120
POLL_SECONDS: Final = 0.1


def instrumented(project: Path) -> bool:
    return any(
        INSTRUMENTED in path.read_text(encoding="utf-8")
        for pattern in MUTATED_COPIES
        for path in project.glob(pattern)
    )


def test_a_mutation_run_killed_partway_leaves_the_sources_unchanged(
    fixtures: Fixtures,
) -> None:
    config = (TYPESCRIPT / "stryker.config.json").read_text(encoding="utf-8")
    project = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict.of({
            "stryker.config.json": config.replace(
                "{",
                '{\n  "inPlace": true,',
                1,
            ),
        }),
    )
    deadline = monotonic() + MUTATION_START_SECONDS
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(
            fixtures.run_part, project, "mutation", mode="mutate"
        )
        while not (instrumented(project) or running.done()):
            assert monotonic() < deadline, "Stryker never wrote its mutants"
            sleep(POLL_SECONDS)
        killed = ok(killed_descendants())
        assert FrozenList.of(killed)
        stopped = running.result()
    assert (stopped.status, instrumented(project)) == (-SIGKILL, True)
    assert not git(project, "status", "--porcelain", "--untracked-files=no")
