import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from os import defpath, getenv, link, pathsep
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns
from signal import SIGKILL
from tempfile import mkdtemp
from time import monotonic, sleep
from typing import Final, assert_never, final
lazy from collections.abc import Mapping, Sequence

import checks.runtime.git
import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Finding
from checks.runtime import process
from checks.runtime.budget import family, killed
from standards_testkit.end_to_end import PartRun, run_part
from standards_testkit.helpers import GIT, STANDARDS, entry
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from checks.plan.results import Status
lazy from checks.runtime.stream import CheckLine

TYPESCRIPT: Final = STANDARDS / "packages/typescript/config"
FIXTURES: Final = TYPESCRIPT / "fixtures"
COMPLIANT: Final = "compliant"
COPIED: Final = FrozenList(("stryker.config.json", "tsconfig.base.json"))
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

    def failing(self) -> FrozenOrderedDict[str, Verdict]:
        return FrozenOrderedDict(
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
        self, checks: Sequence[str], files: Mapping[str, str] = NO_FILES
    ) -> Checked:
        return self.run(self.project(COMPLIANT, files), *checks)

    def run(self, project: Path, *checks: str) -> Checked:
        return checked(self.run_part(project, *checks))

    def run_part(
        self, project: Path, *checks: str, mode: str = "run"
    ) -> PartRun:
        return run_part(
            "typescript",
            *checks,
            project=project,
            mode=mode,
            environment=FrozenOrderedDict({
                "XDG_CACHE_HOME": str(self.root / "cache"),
                **self.path(),
            }),
        )

    def path(self) -> Mapping[str, str]:
        if self.blocked is None:
            return EMPTY_MAPPING
        inherited = getenv("PATH", defpath)
        return FrozenOrderedDict({
            "PATH": f"{self.blocked}{pathsep}{inherited}"
        })

    def project(self, tree: str, files: Mapping[str, str]) -> Path:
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
        "passed (recorded)"
        if result.status == "recorded"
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
    (line,) = (
        line
        for line in verdict.findings.splitlines()
        if line.strip().startswith("Tests ")
    )
    return line


def checked(run: PartRun) -> Checked:
    verdicts = FrozenList(
        (result.check, verdict_of(result)) for result in run.checks
    )
    return Checked(
        status=run.status,
        checks=FrozenOrderedDict(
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
        COMPLIANT, FrozenOrderedDict({path: "export const extra = 1;\n"})
    )
    assert git(overlaid, "rev-parse", "HEAD^") == git(
        baseline, "rev-parse", "HEAD"
    )
    assert (
        git(
            overlaid, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).strip()
        == path
    )
    assert not (baseline / path).exists()
    assert git(baseline, "remote", "get-url", "origin") == git(
        overlaid, "remote", "get-url", "origin"
    )
    _ = git(overlaid, "push", "origin", "HEAD:refs/heads/overlay")
    assert not git(baseline, "ls-remote", "origin", "refs/heads/overlay")


RUNS: Final = """import { Arbitrary, Effect, Schema } from "effect";
import { expect, it } from "@effect/vitest";

const runs = Effect.map(
  Arbitrary.checkEffect(Arbitrary.schema(Schema.Number), () => true),
  (result) => (result._tag === "Passed" ? result.runs : 0),
);

it.effect("checks {fast} cases", () =>
  Effect.map(runs, (count) => {
    expect(count).toBe({fast});
  }),
);

it.effect(
  "checks {slow} cases when slow",
  () =>
    Effect.map(runs, (count) => {
      expect(count).toBe({slow});
    }),
  { tags: ["slow"] },
);
"""


OWN_VITEST: Final = FrozenOrderedDict(
    (name, (TYPESCRIPT / name).read_text())
    for name in ("vitest.config.ts", "vitest.setup.ts")
)


MUTATED_RUNS: Final = """import { Arbitrary, Effect, Schema } from "effect";
import { expect, it } from "@effect/vitest";
import { greet } from "./index.ts";

const runs = Effect.map(
  Arbitrary.checkEffect(Arbitrary.schema(Schema.String), (name) => greet({ name }).endsWith(name)),
  (result) => (result._tag === "Passed" ? result.runs : 0),
);

it.effect("checks the cases of a mode of the standard", () =>
  Effect.map(runs, (count) => {
    expect([10, 1000]).toContain(count);
  }),
);
"""
FULL_RUNS: Final = FrozenOrderedDict({
    "packages/core/src/runs.test.ts": RUNS.replace("{fast}", "1000").replace(
        "{slow}", "1000"
    )
})


STATIC_CHECKS: Final = FrozenList((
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
))

TESTED_CHECKS: Final = FrozenList((*STATIC_CHECKS, "unused-tests", "test"))
DOCUMENT_CHECKS: Final = FrozenOrderedSet(("doc-links", "glossary", "markdown"))


def reported(checks: Sequence[str]) -> FrozenList[str]:
    return FrozenList(check for check in checks if check not in DOCUMENT_CHECKS)


def assert_workflows_only_skipped(run: Checked) -> None:
    assert run.status == 0, run.failing()
    assert run.failing() == FrozenOrderedDict({
        "workflows": Verdict(
            outcome="skip",
            summary="no workflows in .github/workflows",
            findings="",
        )
    })


def test_the_compliant_tree_passes_the_static_checks_with_workflows_skipped(
    fixtures: Fixtures,
) -> None:
    run = fixtures.check(STATIC_CHECKS)
    assert_workflows_only_skipped(run)
    assert FrozenList(run.checks) == reported(STATIC_CHECKS)


def assert_full(test: Verdict | None) -> None:
    assert test is not None
    assert "checks 1000 cases when slow" in test.findings
    assert "skipped" not in tally(test)
    assert "Coverage report from v8" in test.findings


def assert_one_install(home: Path) -> None:
    lock = TYPESCRIPT / "tools" / "package-lock.json"
    digest = sha256(lock.read_bytes()).hexdigest()[:16]
    (install,) = (home / "cache" / "standards" / "typescript-tools").iterdir()
    assert install.name == digest
    assert FrozenOrderedSet(
        path.name for path in install.iterdir()
    ) == FrozenOrderedSet(("node_modules", "package-lock.json", "package.json"))


def block_npm(home: Path) -> None:
    for command in ("npm", "npx"):
        blocked = home / command
        _ = blocked.write_text("#!/bin/sh\nexit 99\n", newline="\n")
        blocked.chmod(0o755)


def test_concurrent_tool_installs_are_reused_without_npm_or_npx(
    fixtures: Fixtures, tmp_path: Path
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
            assert FrozenList(cold.checks) == reported(TESTED_CHECKS)
            assert_full(cold.checks.get("test"))
    assert_one_install(tmp_path)
    block_npm(tmp_path)
    _ = git(first, "update-ref", "-d", "refs/notes/checks")
    warm = replace(shared, blocked=tmp_path).run(
        first, "format", "types", "unused", "unused-tests"
    )
    assert warm.status == 0, warm.failing()
    assert FrozenList(warm.checks) == (
        "format",
        "types",
        "unused",
        "unused-tests",
    )


def test_the_compliant_tree_passes_the_full_tests_and_mutation(
    fixtures: Fixtures,
) -> None:
    project = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict({
            "packages/core/src/runs.test.ts": RUNS.replace(
                "{fast}", "1000"
            ).replace("{slow}", "1000"),
            "packages/core/src/modes.test.ts": MUTATED_RUNS,
        }),
    )
    _ = git(project, "rm", "-q", "stryker.config.json")
    _ = git(project, "commit", "-q", "-m", "Mutate with the fallback config")
    run = fixtures.run(project, "test", "mutation")
    assert run.status == 0, run.failing()
    assert FrozenList(run.checks) == ("test", "mutation")
    assert_full(run.checks.get("test"))
    mutation = run.checks.get("mutation")
    assert mutation is not None
    assert "vitest test runner" in mutation.findings
    assert "counted mutants killed) passes" in mutation.findings


BROKEN: Final = FrozenOrderedDict({
    "format": "packages/core/src/tabbed.ts",
    "lint": "packages/core/src/masked.ts",
    "types": "packages/core/src/mistyped.ts",
    "unused": "packages/core/src/casing.ts",
    "exceptions": "packages/core/src/suppressed.ts",
})
BREAKS: Final = FrozenOrderedDict({
    "packages/core/src/tabbed.ts": (
        "export const double = (value: number): number => {\n"
        "\treturn value * 2;\n"
        "};\n"
    ),
    "packages/core/src/masked.ts": (
        "export const masked = (left: number, right: number): number =>"
        " left & right;\n"
    ),
    "packages/core/src/mistyped.ts": 'export const count: number = "one";\n',
    "packages/core/src/casing.ts": (
        "export const lower = (text: string): string => text.toLowerCase();\n"
    ),
    "packages/core/src/suppressed.ts": (
        "/* eslint-disable */\nexport const suppressed = 1;\n"
    ),
})


def test_a_tree_breaking_each_static_check_fails_each_naming_its_file(
    fixtures: Fixtures,
) -> None:
    run = fixtures.check(STATIC_CHECKS, BREAKS)
    assert run.status == 1
    for check, path in BROKEN.items():
        verdict = run.checks.get(check)
        assert verdict is not None
        assert verdict.outcome == "FAIL", (check, verdict)
        assert path in verdict.findings, (check, verdict)


FAILING_TEST: Final = """import { describe, expect, it } from "@effect/vitest";
import { greet } from "./index.ts";

describe(greet, () => {
  it("greets Ada", () => {
    expect.hasAssertions();
    expect(greet({ name: "Ada" })).toBe("Hi, Ada");
  });
});
"""
HELPER: Final = "packages/core/test/named.ts"


def test_a_tree_failing_unused_tests_fails_before_its_tests_run(
    fixtures: Fixtures,
) -> None:
    run = fixtures.check(
        ("unused-tests", "test"),
        FrozenOrderedDict({
            **OWN_VITEST,
            **FULL_RUNS,
            "packages/core/src/failing.test.ts": FAILING_TEST,
            HELPER: 'export const named = "Ada";\n',
        }),
    )
    assert run.status == 1
    unused_tests = run.checks.get("unused-tests")
    assert unused_tests is not None
    assert unused_tests.outcome == "FAIL"
    assert HELPER in unused_tests.findings
    assert "test" not in run.checks


def test_an_uncovered_file_and_a_stale_exception_fail_mutation(
    fixtures: Fixtures,
) -> None:
    uncovered = "packages/core/src/uncovered.ts"
    killed = "packages/core/src/index.ts"
    project = fixtures.project(
        COMPLIANT,
        FrozenOrderedDict({
            uncovered: (
                "export const empty = (text: string) => text.length === 0;\n"
            ),
            "exceptions.toml": entry(killed, rule="mutation"),
        }),
    )
    _ = git(project, "rm", "-q", "stryker.config.json")
    _ = git(project, "commit", "-q", "-m", "Mutate with the fallback config")
    run = fixtures.run(project, "mutation")
    assert run.status == 1
    mutation = run.checks.get("mutation")
    assert mutation is not None
    assert mutation.outcome == "FAIL", mutation.findings
    assert f"{uncovered}::empty: kill score 0% (0 of" in mutation.findings
    assert (
        f"exceptions.toml ({killed}, mutation): matches no finding"
        in mutation.findings
    )


def test_an_untracked_file_leaves_the_key_and_fails_once_committed(
    fixtures: Fixtures,
) -> None:
    project = fixtures.project(COMPLIANT, NO_FILES)
    flags = ("format", "lint")
    baseline = fixtures.run(project, *flags)
    assert baseline.status == 0, baseline.failing()

    broken = "packages/core/src/broken.ts"
    _ = (project / broken).write_text(
        "export let broken = (f: (n: number) => number): number =>  f(1)\n",
        newline="\n",
    )
    untracked = fixtures.run(project, *flags)
    assert untracked.status == 0, untracked.failing()
    _ = git(project, "add", "-A")
    _ = git(project, "commit", "-qm", "Commit the broken file")
    committed = fixtures.run(project, *flags)

    assert committed.status == 1
    for check in ("format", "lint"):
        verdict = committed.checks.get(check)
        assert verdict is not None
        assert verdict.outcome == "FAIL"
        assert broken in verdict.findings


INSTRUMENTED: Final = "stryNS_9fa48"
MUTATED_COPIES: Final = FrozenList((
    "packages/*/src/*.ts",
    ".stryker-tmp/*/packages/*/src/*.ts",
))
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
        FrozenOrderedDict({
            "stryker.config.json": config.replace(
                "{", '{\n  "inPlace": true,', 1
            )
        }),
    )
    deadline = monotonic() + MUTATION_START_SECONDS
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(fixtures.run_part, project, "mutation")
        while not (instrumented(project) or running.done()):
            assert monotonic() < deadline, "Stryker never wrote its mutants"
            sleep(POLL_SECONDS)
        killed(family())
        stopped = running.result()
    assert (stopped.status, instrumented(project)) == (-SIGKILL, True)
    assert not git(project, "status", "--porcelain", "--untracked-files=no")
