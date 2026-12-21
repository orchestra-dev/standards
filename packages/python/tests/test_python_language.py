from contextlib import contextmanager, nullcontext
from dataclasses import field, replace
from functools import partial
from json import dumps
from pathlib import Path, PurePosixPath
from shutil import copytree
from typing import Final, final
lazy from collections.abc import Generator, Iterable

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Reason,
    ScopeName,
    Verdict,
)
from checks.languages.tools import NO_UVX
from checks.plan.declaration import (
    Command,
    Context,
    Definition,
    Finished,
    Invocation,
)
from checks.plan.units import Matching, PerMutant, PerRule, nearest
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.adapters import completed
from checks.runtime.git import worktree
from checks.runtime.package import languages
from checks.runtime.process import SUBPROCESSES
from librarian.core.hermetic import (
    TRACKED_PYTEST,
    EnvironmentFailed,
    Isolation,
    PreparationFailure,
    TreeRun,
    pytest_limitation,
)
from standards_testkit import shells, verdicts
from standards_testkit.helpers import PINS, STANDARDS, decode_json, entry, ok
from standards_testkit.shells import Faked, committed, context, log
from standards_testkit.worktrees import repository, track, write
from std import runtime
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Ok
lazy from checks.plan.declaration import Check
lazy from std.collections import OrderedMapping

from standards_python.languages import python
from standards_python.languages.python import (
    HOME,
    LANGUAGE,
    NO_FORK,
    NO_LOCK,
    NO_UV,
    NOTHING_MATCHES,
    RECORDER,
    USAGE_ERROR,
    checks,
    formatted_text,
    locked,
    mutated,
    rules_rewritten,
)
from standards_python.rules.drift import PYTHON_STANDARD
from standards_python.rules.tool_config import RUFF_EXCLUDED

MISSING_TREE_PYTHON: Final = Verdict(
    status=Failed(
        reason=Reason(text="could not start Python in librarian's test tree")
    )
)
JUNIT_AT: Final = "--junitxml="
CONTRACT: Final = (
    '[[tool.importlinter.contracts]]\ntype = "layers"\n'
    'containers = ["{}"]\nlayers = ["shell", "core"]\n'
)
LOCKED: Final = (
    '[[package]]\nname = "lib"\n'
    'source = {{ git = "https://lib.invalid?rev={0}#{0}" }}\n'
)
MISSING: Final = FrozenList(("uv", "uvx"))
JUNIT: Final = """\
<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_a" name="test_passes" file="tests/test_a.py" line="0"/>
<testcase classname="tests.test_a" name="test_fails" file="tests/test_a.py" line="4">
<failure message="assert 1 == 2">trace</failure></testcase>
<testcase classname="" name="tests.test_b"><error message="collection failure"/></testcase>
</testsuite></testsuites>
"""
FAILED: Final = Verdict(
    status=Failed(),
    findings=FrozenList((
        Finding(
            rule="pytest:failure",
            message="tests.test_a::test_fails: assert 1 == 2",
            path=PurePosixPath("tests/test_a.py"),
            line=5,
        ),
        Finding(
            rule="pytest:error",
            message="tests.test_b: collection failure",
        ),
    )),
)
STATIC: Final = (
    "exceptions",
    "rules",
    "workflows",
    "doc-links",
    "glossary",
    "markdown",
    "mode",
    "parts",
    "skills",
    "format",
    "lint",
    "types",
    "test",
    "immutability",
    "symbol-rules",
    "failure-overlap",
    "bool-rules",
    "purity",
    "structure",
    "guarded-vendor-calls",
    "cli-main",
    "unused",
    "unused-tests",
    "imports",
    "mutation",
    "duplication",
    "volume",
)


@final
@record
class Fake:
    status: int = 0
    probed: str = ""
    probe_status: int | None = None
    shown: str = ""
    found: str = ""
    report: str | None = "<testsuites/>"
    test_status: int = 0
    recorder_status: int = 1
    fork_status: int = 0
    mutmut_status: int = 0
    says: str = ""
    mutants: Path | None = None
    meta: tuple[str, str] | None = None
    workspace: str = ""
    listed: str = ""
    unfound: str = ""
    missing: FrozenList[str] = field(default_factory=FrozenList)

    def run(self, project: Path, invocation: Invocation) -> Finished:
        program, *arguments = invocation.argv
        if program in self.missing:
            return Finished(status=NOT_STARTED)
        with (project.parent / shells.CALLS).open(
            "a",
            encoding="utf-8",
        ) as seen:
            _ = seen.write(f"{dumps(invocation.argv, default=dict)}\n")
        given = " ".join(arguments)
        reports = (found for found in arguments if found.startswith(JUNIT_AT))
        if (path := next(reports, None)) and self.report is not None:
            _ = Path(path.removeprefix(JUNIT_AT)).write_text(
                self.report,
                encoding="utf-8",
            )
        if program == "uvx":
            return self.uvx(given)
        if "--collect-only" in given:
            return Finished(status=0, stdout=self.listed.encode())
        artifacts = invocation.env.get("CHECKS_MUTMUT_WORKSPACE")
        cwd = (
            Path(artifacts).parent
            if artifacts is not None
            else Path(invocation.cwd)
        )
        return self.uv(cwd, given)

    def uvx(self, given: str) -> Finished:
        match given:
            case _ if "--show-files" in given:
                return Finished(
                    status=self.status,
                    stdout=f"{self.shown}\n".encode(),
                )
            case _ if "E501" in given:
                return Finished(status=self.status, stdout=self.found.encode())
            case _ if self.probe_status is not None:
                return Finished(
                    status=self.probe_status,
                    stdout=self.probed.encode(),
                )
            case _:
                return Finished(status=self.status, stdout=self.probed.encode())

    def uv(self, cwd: Path, given: str) -> Finished:
        match given:
            case _ if "sys.executable" in given:
                return Finished(status=0, stdout=b"/usr/bin/python3\n")
            case _ if "os.fork" in given:
                return Finished(status=self.fork_status)
            case _ if "mutmut_runner.py" in given:
                return self.mutated(cwd)
            case _ if "find_spec(" in given:
                return Finished(status=self.recorder_status)
            case _ if given.startswith("workspace"):
                return Finished(status=0, stdout=self.workspace.encode())
            case _:
                return self.tested(given)

    def tested(self, given: str) -> Finished:
        unfound = bool(self.unfound) and self.unfound in given
        return Finished(status=USAGE_ERROR if unfound else self.test_status)

    def mutated(self, cwd: Path) -> Finished:
        if self.mutants is not None:
            _ = copytree(self.mutants, cwd / "mutants", dirs_exist_ok=True)
        if self.meta is not None:
            path, text = self.meta
            write(
                cwd / "mutants",
                files=FrozenOrderedDict.of({f"{path}.meta": text}),
            )
        says = f": {self.says}" if self.says else ""
        return Finished(
            status=self.mutmut_status,
            stdout=f"mutmut ran{says}\n".encode(),
        )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


def faked(project: Path, fake: Fake) -> Context:
    tools = shells.faked(partial(fake.run, project))
    return with_tree(context(project, tools=tools))


def with_tree(given: Context) -> Context:
    tree = TreeRun(
        root=PurePosixPath(given.project),
        command=FrozenList((
            "tree-python",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
        )),
        environment=given.environment,
        requested=TRACKED_PYTEST,
        isolation=Isolation.TRACKED_TREE,
        limitation=pytest_limitation(
            TRACKED_PYTEST, isolation=Isolation.TRACKED_TREE
        ),
    )
    return replace(given, open_tree=partial(nullcontext, tree))


def calls(project: Path, program: str = "uvx") -> OrderedSequence[str]:
    seen = shells.recorded(project, name=shells.CALLS)
    argvs = (decode_json(line, schema=tuple[str, ...]) for line in seen)
    return FrozenList(
        " ".join(args) for name, *args in argvs if name == program
    )


def named(given: Context, name: str) -> Check:
    return next(
        found for found in completed(checks(given)) if found.name == name
    )


def ran(given: Context, check: str, *, selected: Iterable[str] = ()) -> Verdict:
    found = named(given, check)
    return verdicts.ran(found, given=given, selected=selected)


def test_the_python_language_is_declared() -> None:
    loaded = languages().get("python")
    assert loaded is not None
    assert ok(loaded()) is LANGUAGE
    assert LANGUAGE.language == "python"
    assert LANGUAGE.unready("home", pins=PINS) is None


def test_the_language_declares_its_checks_in_order(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/a.py": "",
            "tests/test_a.py": "",
            "uv.lock": "",
            "pyproject.toml": "[tool.importlinter]\n",
        }),
    )
    given = context(root)
    declared = completed(checks(given))
    assert FrozenList(found.name for found in declared) == STATIC
    sides = FrozenOrderedDict.of({
        found.name: found.side for found in declared if found.side
    })
    assert sides == FrozenOrderedDict.of({
        "unused": "sources",
        "unused-tests": "tests",
    })
    tools = FrozenOrderedDict.of({
        found.name: found.tools for found in declared if found.tools
    })
    assert tools == FrozenOrderedDict.of({
        "workflows": ("ACTIONLINT", "SHELLCHECK"),
        "format": ("RUFF",),
        "lint": ("RUFF",),
        "types": ("BASEDPYRIGHT",),
        "failure-overlap": ("BASEDPYRIGHT",),
        "rules": ("AST_GREP",),
        "test": ("UV",),
        "mutation": ("UV",),
        "unused": ("VULTURE",),
        "unused-tests": ("VULTURE",),
        "imports": ("IMPORT_LINTER",),
        "duplication": ("JSCPD",),
        "volume": ("SCC",),
    })
    imports = named(context(root), "imports").run
    assert isinstance(imports, Command)
    assert imports.argv[:3] == ("uv", "run", "--frozen")


def test_test_and_mutation_key_only_the_declared_fixture_tools(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/a.py": "",
            "tests/test_a.py": "",
            "uv.lock": "",
            "pyproject.toml": '[tool.standards]\ntest_tools = ["NODE", "RUST", "UV", "NODE"]\n',
        }),
    )
    given = context(root)
    for name in ("test", "mutation"):
        check = named(given, name)
        assert check.tools == ("UV", "NODE", "RUST")
        assert (
            nearest("pyproject.toml", "tool", "standards", "test_tools")
            in check.units.config
        )


def test_a_project_without_a_lock_tests_or_contracts_declares_less(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"a.py": "", ".importlinter": ""}))
    given = context(root)
    names = FrozenList(found.name for found in completed(checks(given)))
    assert "unused" in names
    assert "unused-tests" not in names
    assert named(given, "types").run == NO_LOCK
    assert named(given, "test").run == NO_LOCK
    assert named(given, "mutation").run == NO_LOCK
    imports = named(given, "imports").run
    assert isinstance(imports, Command)
    pin = PINS.IMPORT_LINTER
    assert imports.argv == (
        "uvx",
        "-q",
        "--from",
        f"import-linter=={pin}",
        "lint-imports",
    )
    (root / ".importlinter").unlink()
    assert "imports" not in FrozenList(
        found.name for found in completed(checks(given))
    )


def test_a_project_with_only_tests_declares_only_unused_tests(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"tests/test_a.py": ""}))
    given = context(root)
    names = FrozenList(found.name for found in completed(checks(given)))
    assert "unused" not in names
    assert "unused-tests" in names


def test_the_toolchain_is_the_uv_and_python_pins_whatever_is_installed(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[project]\nname = "a"\nversion = "0"\n',
        }),
    )
    chain = LANGUAGE.toolchain(context(root))
    assert LANGUAGE.toolchain(faked(root, Fake(missing=MISSING))) == chain
    assert chain == (f"UV={PINS.UV} PYTHON={PINS.PYTHON}")
    given = context(root)
    assert FrozenList(LANGUAGE.packages(given)) == ()


def test_discovery_runs_once_when_the_declaration_is_requested(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/app.py": "",
            "pyproject.toml": "[tool.importlinter]\n",
        }),
    )
    given = faked(root, Fake(workspace=f"{root}\n"))
    planned = checks(given)
    write(root, files=FrozenOrderedDict.of({"uv.lock": "version = 1\n"}))
    declared = completed(planned)
    assert all(check.run != NO_LOCK for check in declared)
    (root / "uv.lock").unlink()
    _ = completed(checks(given))
    assert calls(root, program="uv") == ("workspace dir",)


def test_a_workspace_member_is_locked_by_the_workspace_lock(root: Path) -> None:
    member = '[project]\nname = "a"\nversion = "0"\n'
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.uv.workspace]\nmembers = ["a"]\n',
            "uv.lock": "version = 1\n",
            "a/pyproject.toml": member,
        }),
    )
    given = faked(root / "a", Fake(workspace=f"{root}\n"))
    assert completed(locked(given))


def test_a_project_outside_any_workspace_needs_its_own_lock(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[project]\nname = "a"\nversion = "0"\n',
        }),
    )
    unlocked = context(root)
    assert not completed(locked(unlocked))
    write(root, files=FrozenOrderedDict.of({"uv.lock": "version = 1\n"}))
    saved = context(root)
    assert completed(locked(saved))


def test_format_checks_with_the_standard_config_and_the_exceptions(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"a.py": ""}))
    fake = Fake()
    assert ran(faked(root, fake), "format") == Verdict(status=Passed())
    (call,) = calls(root)
    standard = f"{HOME}/{PYTHON_STANDARD}"
    ruff = f"-q ruff@{PINS.RUFF}"
    excepted = "lint.extend-per-file-ignores"
    configs = f"--config {standard} --config {RUFF_EXCLUDED}"
    assert call.startswith(f"{ruff} format {configs} --config {excepted}")
    assert call.endswith(" --check .")
    assert ran(faked(root, Fake(status=1)), "format") == Verdict(
        status=Failed(),
    )
    assert ran(faked(root, Fake(missing=MISSING)), "format") == NO_UVX


def fixed(given: Context, check: str) -> Verdict:
    found = named(given, check)
    return verdicts.ran(replace(found, run=found.fix), given=given)


@pytest.mark.parametrize("config", FrozenList(("ruff.toml", ".ruff.toml")))
@pytest.mark.parametrize("check", FrozenList(("format", "lint")))
def test_ruff_uses_a_standalone_project_config(
    root: Path,
    config: str,
    check: str,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            config: "line-length = 88\n",
        }),
    )
    given = faked(root, Fake(probed="[]"))
    assert not named(given, check).shipped
    assert ran(given, check) == Verdict(status=Passed())
    seen = calls(root)
    assert seen
    assert all(f"{HOME}/{PYTHON_STANDARD}" not in call for call in seen)


@pytest.mark.parametrize(
    ("check", "checking", "fixing"),
    FrozenList((
        ("format", " --check", ""),
        ("lint", " --output-format=json", " --fix --output-format=json"),
    )),
)
def test_a_fix_runs_ruff_as_its_check_does_with_the_fix_flag(
    root: Path,
    check: str,
    checking: str,
    fixing: str,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "exceptions.toml": entry("a.py", rule="E501"),
        }),
    )
    track(root / "exceptions.toml")
    given = faked(root, Fake(found="[]", shown=str(root / "a.py")))
    _ = ran(given, check)
    checked, *_ = calls(root)
    assert fixed(given, check) == Verdict(status=Passed())
    *_, written = calls(root)
    assert written == checked.replace(f"{checking} .", f"{fixing} .")
    assert "lint.extend-per-file-ignores" in written
    assert fixed(faked(root, Fake(status=2)), check) == Verdict(status=Failed())
    assert fixed(faked(root, Fake(missing=MISSING)), check) == NO_UVX


def ruff(path: Path, code: str | None, row: int) -> str:
    return dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": code,
                "name": "line-too-long",
                "message": "Line too long",
                "filename": str(path),
                "location": FrozenOrderedDict.of({"row": row, "column": 1}),
            }),
        )),
        default=dict,
    )


def test_lint_reports_the_findings_of_ruff(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "pyproject.toml": "[tool.ruff]\n",
            "exceptions.toml": "",
        }),
    )
    track(root / "exceptions.toml")
    fake = Fake(status=1, probed=ruff(root / "a.py", "E501", 3))
    given = faked(root, fake)
    assert ran(given, "lint") == Verdict(
        status=Failed(),
        findings=FrozenList((
            Finding(
                rule="E501",
                message="Line too long",
                path=PurePosixPath("a.py"),
                line=3,
            ),
        )),
    )
    (call,) = calls(root)
    assert (
        f" check --config {RUFF_EXCLUDED} --config lint.extend-per-file-ignores"
        in call
    )
    assert call.endswith(" --output-format=json .")
    assert "a.py:3: E501 Line too long" in log(given, check="lint")


def test_lint_and_fix_distinguish_allowed_boolean_findings_from_no_report(
    root: Path,
) -> None:
    path = root / "a.py"
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": (
                "from std.result import Ok\n"
                "def step(held: bool):\n    return Ok(held)\n"
                "Ok(True) >> step\n"
            ),
            "pyproject.toml": "[tool.ruff]\n",
        }),
    )
    report = dumps(
        FrozenList(
            FrozenOrderedDict.of({
                "code": code,
                "name": None,
                "message": "boolean positional input",
                "filename": str(path),
                "location": FrozenOrderedDict.of({
                    "row": row,
                    "column": column,
                }),
            })
            for code, row, column in (("FBT001", 2, 10), ("FBT003", 4, 4))
        ),
        default=dict,
    )
    allowed = faked(root, Fake(status=1, probed=report))
    empty = faked(root, Fake(status=1, probed="[]"))

    assert ran(allowed, "lint").status == Passed()
    assert fixed(allowed, "lint").status == Passed()
    assert ran(empty, "lint").status == Failed()
    assert fixed(empty, "lint").status == Failed()


@pytest.mark.parametrize(
    ("importer", "statement", "target", "status"),
    FrozenList((
        (
            "tests/test_placement.py",
            "from std import _placement as place",
            "std._placement",
            Passed,
        ),
        (
            "tests/test_placement.py",
            "from std._placement import place",
            "std._placement",
            Passed,
        ),
        (
            "tests/test_placement.py",
            "from std.public import _attribute",
            "std.public._attribute",
            Failed,
        ),
        (
            "packages/other/tests/test_placement.py",
            "from other import _placement",
            "other._placement",
            Passed,
        ),
        (
            "packages/other/tests/test_placement.py",
            "from std import _placement",
            "std._placement",
            Failed,
        ),
        (
            "packages/other/src/other/model.py",
            "from std import _placement",
            "std._placement",
            Failed,
        ),
    )),
)
def test_lint_waives_only_private_modules_of_the_tests_own_package(
    root: Path,
    importer: str,
    statement: str,
    target: str,
    *,
    status: type[Passed | Failed],
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[project]\nname = "std"\n',
            "src/std/__init__.py": "",
            "src/std/_placement.py": "",
            "src/std/public.py": "_attribute = object()\n",
            "packages/other/pyproject.toml": '[project]\nname = "other"\n',
            "packages/other/src/other/__init__.py": "",
            "packages/other/src/other/_placement.py": "",
            importer: f"{statement}\n",
        }),
    )
    module, _, name = target.rpartition(".")
    message = f"Private name import `{name}` from external module `{module}`"
    report = dumps(
        FrozenList((
            FrozenOrderedDict.of({
                "code": "PLC2701",
                "name": "import-private-name",
                "message": message,
                "filename": str(root / importer),
                "location": FrozenOrderedDict.of({"row": 1}),
            }),
        )),
        default=dict,
    )
    given = faked(root, Fake(status=1, probed=report))
    actual = ran(given, "lint")
    if status is Passed:
        assert actual == Verdict(status=Passed())
        assert fixed(given, "lint") == Verdict(status=Passed())
    else:
        assert actual == Verdict(
            status=Failed(),
            findings=FrozenList((
                Finding(
                    rule="PLC2701",
                    message=message,
                    path=PurePosixPath(importer),
                    line=1,
                ),
            )),
        )


def test_lint_checks_foreign_private_modules_ruff_does_not_report(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": (
                "[tool.ruff]\npreview = true\n"
                '[tool.ruff.lint]\nselect = ["PLC2701"]\n'
            ),
            "packages/sample/pyproject.toml": "",
            "packages/sample/src/namespace/sample/_placement.py": "",
            "packages/sample/tests/test_owner.py": (
                "import namespace.sample._placement as owned\n"
            ),
            "packages/other/pyproject.toml": "",
            "packages/other/tests/test_foreign.py": (
                "import namespace.sample._placement\n"
            ),
            "packages/other/src/namespace/other/tests/test_relative.py": (
                "from ...sample import _placement\n"
            ),
        }),
    )
    given = shells.real(root, tools=SUBPROCESSES)
    verdict = ran(given, "lint")
    assert verdict.status == Failed()
    assert all(
        finding.message.startswith("Private module ")
        for finding in verdict.findings
    )
    assert sorted(str(finding.path) for finding in verdict.findings) == [
        "packages/other/src/namespace/other/tests/test_relative.py",
        "packages/other/tests/test_foreign.py",
    ]


def test_lint_keeps_both_foreign_modules_imported_on_one_line(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": (
                "[tool.ruff]\npreview = true\n"
                '[tool.ruff.lint]\nselect = ["PLC2701"]\n'
            ),
            "src/std/_placement.py": "",
            "src/other/_inside.py": "",
            "src/sibling/consumer.py": (
                "from other import _inside; import std._placement\n"
            ),
        }),
    )
    verdict = ran(shells.real(root, tools=SUBPROCESSES), "lint")
    assert verdict.status == Failed()
    assert FrozenList(finding.message for finding in verdict.findings) == (
        "Private name import `_inside` from external module `other`",
        "Private module `std._placement` belongs to another package",
    )


def test_lint_reports_an_exception_no_ruff_finding_needs(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "exceptions.toml": entry("a.py", rule="E501"),
        }),
    )
    track(root / "exceptions.toml")
    fake = Fake(found="[]", shown=str(root / "a.py"), probed="[]")
    verdict = ran(faked(root, fake), "lint")
    assert isinstance(verdict.status, Failed)
    (stale,) = verdict.findings
    assert (stale.rule, str(stale.path)) == ("ruff", "exceptions.toml")
    assert "matches no finding" in stale.message
    assert len(calls(root)) == 3
    found = replace(fake, probed=ruff(root / "a.py", "E501", 1))
    assert ran(faked(root, found), "lint") == Verdict(status=Passed())


def test_lint_fails_when_the_stale_exception_probe_cannot_run(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "exceptions.toml": entry("a.py", rule="E501"),
        }),
    )
    track(root / "exceptions.toml")
    fake = Fake(
        found="[]",
        shown=str(root / "a.py"),
        probed=ruff(root / "a.py", "E501", 1),
        probe_status=2,
    )
    assert ran(faked(root, fake), "lint") == Verdict(status=Failed())


def test_lint_fails_when_ruff_cannot_run(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"a.py": ""}))
    assert ran(faked(root, Fake(status=2)), "lint") == Verdict(status=Failed())
    given = faked(root, Fake(probed="not json"))
    malformed = ran(given, "lint")
    assert isinstance(malformed.status, Failed)
    assert malformed.status.reason is not None
    assert "Invalid JSON" in malformed.status.reason.text
    assert log(given, check="lint").startswith("lint: Invalid JSON")
    assert ran(faked(root, Fake(missing=MISSING)), "lint") == NO_UVX


def test_types_reports_the_errors_basedpyright_found(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"src/a.py": "", "uv.lock": ""}))
    diagnostics = FrozenList(
        FrozenOrderedDict.of({
            "file": str(root / "src/a.py"),
            "severity": severity,
            "message": "wrong",
            "rule": "reportArgumentType",
            "range": FrozenOrderedDict.of({
                "start": FrozenOrderedDict.of({"line": 4, "character": 0}),
            }),
        })
        for severity in ("error", "information")
    )
    report = FrozenOrderedDict.of({
        "version": "1",
        "generalDiagnostics": diagnostics,
    })
    fake = Fake(status=1, probed=dumps(report, default=dict))
    given = faked(root, fake)
    assert ran(given, "types") == Verdict(
        status=Failed(),
        findings=FrozenList((
            Finding(
                rule="reportArgumentType",
                message="wrong",
                path=PurePosixPath("src/a.py"),
                line=5,
            ),
        )),
    )
    (call,) = calls(root)
    assert call == (
        f"-q basedpyright@{PINS.BASEDPYRIGHT} --project"
        f" {given.logs.as_posix()} --pythonpath /usr/bin/python3"
        " --outputjson src/a.py"
    )
    config = decode_json(
        (given.logs / "pyrightconfig.json").read_text(encoding="utf-8"),
        schema=FrozenOrderedDict[str, JsonValue],
    )
    assert config.get("extraPaths") == [
        f"{root.as_posix()}/src",
        root.as_posix(),
    ]


def test_types_reads_a_config_the_project_keeps(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "uv.lock": "",
            "pyproject.toml": "[tool.basedpyright]\n",
        }),
    )
    fake = Fake(probed='{"generalDiagnostics": []}')
    assert ran(faked(root, fake), "types") == Verdict(status=Passed())
    (call,) = calls(root)
    assert " --project pyproject.toml " in call


def test_types_passes_files_in_path_text_order(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a/inner.py": "",
            "a.py": "",
            "uv.lock": "",
        }),
    )
    fake = Fake(probed='{"generalDiagnostics": []}')
    assert ran(faked(root, fake), "types") == Verdict(status=Passed())
    (call,) = calls(root)
    assert call.endswith(" --outputjson a.py a/inner.py")


def test_types_skips_without_uv_and_fails_when_its_environment_does(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"a.py": "", "uv.lock": ""}))
    tools = shells.faked(shells.printed(status=1))
    failing = context(root, tools=tools)
    assert ran(failing, "types") == Verdict(status=Failed())
    fake = Fake(missing=FrozenList(("uv",)))
    assert ran(faked(root, fake), "types") == NO_UV
    assert not calls(root)


def test_the_python_rules_run_in_process_and_report_findings(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"src/a.py": "x = {1}\n"}))
    given = context(root)
    verdict = ran(given, "immutability")
    assert isinstance(verdict.status, Failed)
    (found,) = verdict.findings
    assert (found.rule, str(found.path), found.line) == (
        "IMM004",
        "src/a.py",
        1,
    )
    assert found.message in log(given, check="immutability")
    assert ran(given, "purity") == Verdict(status=Passed())
    assert ran(given, "structure") == Verdict(status=Passed())


@pytest.mark.parametrize(
    "path",
    FrozenList((PurePosixPath("src/a.py"), PurePosixPath("exceptions.toml"))),
)
def test_symbol_rules_reports_the_path_and_offset_of_unreadable_input(
    root: Path,
    path: PurePosixPath,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({"src/a.py": "", "pyproject.toml": ""}),
    )
    invalid = root / path
    _ = invalid.write_bytes(b"# \xff\n")
    track(invalid)
    given = context(root)
    result = ran(given, "symbol-rules")

    assert isinstance(result.status, Failed)
    assert f"{path} is not UTF-8:" in log(given, check="symbol-rules")
    assert "at byte 2" in log(given, check="symbol-rules")


@pytest.mark.parametrize("folder", FrozenList((".", "component")))
def test_only_a_root_runtime_role_can_skip_the_collection_rules(
    root: Path,
    folder: str,
) -> None:
    component = root / folder
    write(
        component,
        files=FrozenOrderedDict.of({
            "src/a.py": "x = {1}\n",
            "pyproject.toml": '[project]\nname = "std"\n',
        }),
    )
    (found,) = ran(context(component), "immutability").findings
    assert found.rule == "IMM004"
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.standards]\nrole = "runtime"\n',
        }),
    )
    assert ran(context(component), "immutability") == Verdict(status=Passed())
    write(root, files=FrozenOrderedDict.of({"pyproject.toml": ""}))
    (again,) = ran(context(component), "immutability").findings
    assert again.rule == "IMM004"


def test_an_adopter_cannot_declare_itself_the_companion(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/a.py": "x = {1}\n",
            "pyproject.toml": (
                '[project]\nname = "app"\n[tool.standards]\ncompanion = true\n'
            ),
        }),
    )
    (found,) = ran(context(root), "immutability").findings
    assert (found.rule, str(found.path)) == ("IMM004", "src/a.py")


def test_purity_trusts_the_core_a_path_dependency_declares(root: Path) -> None:
    write(
        root.parent / "lib",
        files=FrozenOrderedDict.of({"pyproject.toml": CONTRACT.format("lib")}),
    )
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": CONTRACT.format("app")
            + '[tool.uv.sources]\nlib = { path = "../lib" }\n',
            "src/app/core.py": "from lib.core import x\nimport lib.shell\n",
        }),
    )
    verdict = ran(context(root), "purity")
    assert [(found.rule, found.line) for found in verdict.findings] == [
        ("PUR001:lib.shell", 2),
    ]


def uv_cache(cache: Path) -> Faked:
    def run(invocation: Invocation) -> Finished:
        if "cache" in invocation.argv:
            return Finished(status=0, stdout=f"{cache}\n".encode())
        return Finished(status=1)

    return run


def test_purity_trusts_the_core_a_git_dependency_declares(root: Path) -> None:
    cache = root.parent / "cache"
    commit = committed(
        cache / "git-v1/db/lib",
        files=FrozenOrderedDict.of({"pyproject.toml": CONTRACT.format("lib")}),
    )
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": CONTRACT.format("app")
            + '[tool.uv.sources]\nlib = { git = "https://lib.invalid" }\n',
            "uv.lock": LOCKED.format(commit),
            "src/app/core.py": "from lib.core import x\nimport lib.shell\n",
        }),
    )
    tools = shells.faked(uv_cache(cache))
    given = context(root, tools=tools)
    verdict = ran(given, "purity")
    assert [(found.rule, found.line) for found in verdict.findings] == [
        ("PUR001:lib.shell", 2),
    ]
    write(
        root, files=FrozenOrderedDict.of({"uv.lock": LOCKED.format("0" * 40)})
    )
    missing = ran(given, "purity")
    assert isinstance(missing.status, Failed)
    assert missing.status.reason is not None
    assert (
        "git dependency `lib`: no pyproject.toml at 0000"
        in missing.status.reason.text
    )
    assert "git dependency `lib`: no pyproject.toml at 0000" in log(
        given,
        check="purity",
    )


def test_rules_with_no_python_files_passes_without_ast_grep(root: Path) -> None:
    given = faked(root, Fake(missing=MISSING))
    assert ran(given, "rules") == Verdict(status=Passed())


def test_rules_reports_what_ast_grep_matched(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"a.py": "x = 1\n"}))
    match = FrozenOrderedDict.of({
        "file": "a.py",
        "range": FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": 0, "column": 0}),
            "end": FrozenOrderedDict.of({"line": 0, "column": 5}),
        }),
        "ruleId": "for-range-len",
        "message": "use enumerate",
        "metadata": EMPTY_MAPPING,
    })
    fake = Fake(probed=f"{dumps(match, default=dict)}\n")
    verdict = ran(faked(root, fake), "rules")
    assert verdict.findings == (
        Finding(
            rule="for-range-len",
            message="use enumerate",
            path=PurePosixPath("a.py"),
            line=1,
        ),
    )
    (call,) = calls(root)
    assert call.endswith("--json=stream --include-metadata -- a.py")


@pytest.mark.parametrize(
    ("manifest", "expected"),
    FrozenList((
        ("", FrozenList((1, 2))),
        ('[tool.standards]\ninterfaces = ["app.library"]\n', FrozenList((2,))),
    )),
)
def test_rules_allow_only_same_name_reexports_in_a_declared_interface(
    root: Path,
    manifest: str,
    expected: OrderedSequence[int],
) -> None:
    path = "src/app/library.py"
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": manifest,
            path: "from app.core import Read as Read\nfrom app.core import Plan as Renamed\n",
        }),
    )
    matches = FrozenList(
        dumps(
            FrozenOrderedDict.of({
                "file": path,
                "range": FrozenOrderedDict.of({
                    "start": FrozenOrderedDict.of({"line": line, "column": 21}),
                    "end": FrozenOrderedDict.of({"line": line, "column": 33}),
                }),
                "ruleId": "imports-keep-their-names",
                "message": "an import alias gives a name a second spelling",
                "metadata": EMPTY_MAPPING,
            }),
            default=dict,
        )
        for line in range(2)
    )
    fake = Fake(probed="".join(f"{match}\n" for match in matches))
    assert (
        FrozenList(
            finding.line for finding in ran(faked(root, fake), "rules").findings
        )
        == expected
    )


def test_lint_keeps_only_top_level_reexports_in_the_declared_module(
    root: Path,
) -> None:
    api = "src/app/library.py"
    other = "src/app/other.py"
    source = "from app.core import Read as Read\n"
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.standards]\ninterfaces = ["app.library"]\n',
            api: f"{source}def read():\n    {source}",
            other: source,
        }),
    )
    sent = dumps(
        FrozenList(
            FrozenOrderedDict.of({
                "filename": str(root / path),
                "code": "PLC0414",
                "name": "useless-import-alias",
                "message": "Import alias does not rename original package",
                "location": FrozenOrderedDict.of({
                    "row": line,
                    "column": column,
                }),
            })
            for path, line, column in (
                (api, 1, 22),
                (api, 3, 26),
                (other, 1, 22),
            )
        ),
        default=dict,
    )
    verdict = ran(faked(root, Fake(status=1, probed=sent)), "lint")
    assert FrozenList(
        (str(finding.path), finding.line) for finding in verdict.findings
    ) == ((api, 3), (other, 1))


def test_rules_register_and_scan_the_direct_io_file_unit(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "def step():\n    print('file')\n",
            "b.py": "async def step():\n    print('file')\n",
            "c.py": "from std.runtime import run\nasync def step():\n    run(work)\n",
        }),
    )
    given = faked(root, Fake())
    grain = next(
        check.units.grain
        for check in completed(checks(given))
        if check.name == "rules"
    )
    assert isinstance(grain, PerRule)
    rules = grain.rules()
    direct = PurePosixPath(HOME) / "rules/direct_io.py"
    assert rules.get("direct-io") == direct
    assert rules.get("nested-effect-run") == direct
    assert ran(given, "rules", selected=("b.py",)) == Verdict(status=Passed())
    (finding,) = ran(given, "rules", selected=("a.py",)).findings
    assert (finding.rule, str(finding.path), finding.line) == (
        "direct-io",
        "a.py",
        2,
    )
    (nested,) = ran(given, "rules", selected=("c.py",)).findings
    assert (nested.rule, str(nested.path), nested.line) == (
        "nested-effect-run",
        "c.py",
        3,
    )


@pytest.mark.parametrize(
    ("manifest", "expected"),
    FrozenList((
        (
            "",
            FrozenOrderedSet((
                "import-the-name",
                "no-collections-module",
                "no-try-except",
                "direct-io",
            )),
        ),
        (
            '[project]\nname = "std"\n',
            FrozenOrderedSet((
                "import-the-name",
                "no-collections-module",
                "no-try-except",
                "direct-io",
            )),
        ),
        (
            '[tool.standards]\nrole = "runtime"\n',
            FrozenOrderedSet(("import-the-name",)),
        ),
    )),
)
def test_only_the_runtime_role_skips_runtime_mechanism_rules(
    root: Path,
    manifest: str,
    expected: OrderedSet[str],
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": manifest,
            "a.py": "from collections import Counter\nimport math\ntry:\n    math.floor(1)\nexcept ValueError:\n    print(1)\n",
        }),
    )
    match = FrozenOrderedDict.of({
        "file": "a.py",
        "range": FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": 2, "column": 0}),
            "end": FrozenOrderedDict.of({"line": 2, "column": 5}),
        }),
        "ruleId": "no-try-except",
        "message": "use @catching",
        "metadata": EMPTY_MAPPING,
    })
    fake = Fake(probed=f"{dumps(match, default=dict)}\n")
    given = faked(root, fake)
    verdict = ran(given, "rules")
    grain = next(
        check.units.grain
        for check in completed(checks(given))
        if check.name == "rules"
    )
    assert isinstance(grain, PerRule)
    configured = grain.rules()
    assert all(rule in configured for rule in expected)
    assert (
        FrozenOrderedSet(finding.rule for finding in verdict.findings)
        == expected
    )


def test_rules_check_a_named_exception_after_scanning_its_files(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "b.py": "",
            "exceptions.toml": entry("*.py", rule="accept-abstract")
            + 'names = ["vendor_callback"]\n',
        }),
    )
    track(root / "exceptions.toml")
    given = faked(root, Fake())
    assert ran(given, "rules", selected=("a.py",)) == Verdict(status=Passed())
    (stale,) = ran(given, "rules").findings
    assert "vendor_callback" in stale.message


def test_the_rules_fix_rewrites_each_file_no_exception_covers(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "b.py": "",
            "exceptions.toml": entry("b.py", rule="immutable-literals"),
        }),
    )
    track(root / "exceptions.toml")
    assert fixed(faked(root, Fake(status=1)), "rules") == Verdict(
        status=Passed(),
    )
    proposed, remaining = calls(root)
    assert "--json=stream" in proposed
    assert "immutable-literals" in proposed
    assert proposed.endswith("-- a.py b.py")
    assert " --update-all --filter " in remaining
    assert r"immutable\-literals" not in remaining
    assert remaining.endswith("$ -- a.py b.py")
    assert fixed(faked(root, Fake(status=2)), "rules") == Verdict(
        status=Failed(),
    )
    assert fixed(faked(root, Fake(missing=MISSING)), "rules") == NO_UVX


@pytest.mark.parametrize("newline", FrozenList(("\n", "\r\n")))
def test_rules_fix_keeps_vendor_displays_and_fixes_other_lists(
    root: Path,
    newline: str,
) -> None:
    source = newline.join((
        "import pytest",
        "pytest.main([])",
        "owned = [1]",
        "",
    ))
    write(root, files=FrozenOrderedDict.of({"a.py": source}))
    candidates = FrozenList((
        ("[]", 1, 12, "FrozenList(())"),
        ("[1]", 2, 8, "FrozenList((1,))"),
    ))
    report = "".join(
        dumps(
            FrozenOrderedDict.of({
                "file": "a.py",
                "ruleId": "immutable-literals",
                "range": FrozenOrderedDict.of({
                    "start": FrozenOrderedDict.of({
                        "line": line,
                        "column": column,
                    }),
                }),
                "replacement": replacement,
                "replacementOffsets": FrozenOrderedDict.of({
                    "start": source.index(text),
                    "end": source.index(text) + len(text),
                }),
            }),
            default=dict,
        )
        + "\n"
        for text, line, column, replacement in candidates
    )
    assert fixed(faked(root, Fake(probed=report)), "rules") == Verdict(
        status=Passed(),
    )
    assert (root / "a.py").read_bytes() == newline.join((
        "from std.collections import FrozenList",
        "import pytest",
        "pytest.main([])",
        "owned = FrozenList((1,))",
        "",
    )).encode()


def test_banned_runs_the_core_rules_over_the_core_alone(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": (
                '[[tool.importlinter.contracts]]\ntype = "layers"\n'
                'containers = ["app"]\nlayers = ["shell", "core"]\n'
            ),
            "src/app/core.py": "",
            "src/app/shell.py": "",
        }),
    )
    fake = Fake()
    assert ran(faked(root, fake), "rules") == Verdict(status=Passed())
    everything, core = calls(root)
    assert everything.endswith("-- src/app/core.py src/app/shell.py")
    config = (HOME / "config/rules-core/sgconfig.yml").as_posix()
    assert f"--config {config} " in core
    assert core.endswith("-- src/app/core.py")


@pytest.mark.parametrize("package", FrozenList(("app", "standards-testkit")))
def test_structured_fields_exempt_only_declared_shell_typed_dicts(
    root: Path,
    package: str,
) -> None:
    payload = "from typing import TypedDict\n\nclass Payload(TypedDict):\n    path: str\n"
    domain = "\nfrom std.record import record\n\n@record\nclass File:\n    path: str\n"
    shell = "src/app/shell.py"
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": f'[project]\nname = "{package}"\n'
            + CONTRACT.format("app"),
            "src/app/core.py": payload,
            shell: payload + domain,
            "src/other/payload.py": payload,
        }),
    )
    verdict = ran(shells.real(root, tools=SUBPROCESSES), "rules")
    expected = FrozenList((
        "src/app/core.py:4",
        f"{shell}:10",
        "src/other/payload.py:4",
        *((f"{shell}:4",) if package == "standards-testkit" else ()),
    ))
    assert sorted(
        f"{found.path}:{found.line}"
        for found in verdict.findings
        if found.rule == "stringly-typed-field"
    ) == sorted(expected)


def test_unused_reports_what_vulture_found_on_its_side(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/a.py": "def forgotten() -> None:\n    pass\n",
            "tests/test_a.py": "def test_a() -> None:\n    pass\n",
        }),
    )
    given = context(root)
    verdict = ran(given, "unused")
    assert isinstance(verdict.status, Failed)
    (found,) = verdict.findings
    assert (found.rule, str(found.path), found.line) == (
        "unused",
        "src/a.py",
        1,
    )
    assert "forgotten" in found.message
    assert ran(given, "unused-tests") == Verdict(status=Passed())


def unused_name(message: str) -> str:
    _, name, _ = message.split("'", 2)
    return name


def test_unused_counts_the_uses_of_the_packages_around_the_project(
    root: Path,
) -> None:
    sourced = '[tool.uv.sources]\napp = {{ path = "../app" }}\n{}'
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/pyproject.toml": (
                '[project]\nname = "app"\n'
                '[project.entry-points.plugins]\nmain = "app.entry:LOADED"\n'
            ),
            "app/src/app/__init__.py": "",
            "app/src/app/api.py": (
                "def served() -> None: ...\n"
                "def tested() -> None: ...\n"
                "def only_tested() -> None: ...\n"
            ),
            "app/src/app/entry.py": "LOADED = 1\n",
            "app/src/app/_placement.py": "def _place() -> int:\n    return 1\n",
            "app/tests/test_api.py": (
                "class Double:\n    def called(self) -> None: ...\n\n\n"
                "def test_double() -> None:\n    assert Double()\n"
            ),
            "app/tests/test_placement.py": (
                "from app._placement import _place\n\n\n"
                "def test_place() -> None:\n    assert _place() == 1\n"
            ),
            "app/src/app/runner.py": "def run(x: object) -> None:\n    x.called()\n",
            "user/pyproject.toml": sourced.format(
                '[project]\nname = "user"\ndependencies = ["app>=1"]\n',
            ),
            "user/src/user/run.py": "from app.api import served\nserved()\n",
            "user/tests/test_run.py": (
                "from app.api import only_tested\nonly_tested()\n"
            ),
            "helper/pyproject.toml": sourced.format(
                '[dependency-groups]\ndev = ["app", {include-group = "x"}]\n',
            ),
            "helper/tests/test_h.py": "from app.api import tested\ntested()\n",
        }),
    )
    project = root / "app"
    given = Context(
        project=project,
        standards=STANDARDS,
        pins=PINS,
        snapshot=worktree(project),
        logs=root.parent / "logs",
    )
    verdict = ran(given, "unused")
    assert verdict.status == Failed()
    assert [unused_name(found.message) for found in verdict.findings] == [
        "_place",
        "only_tested",
        "run",
    ]
    private, *_ = verdict.findings
    assert private.message == (
        "unused function '_place' (60% confidence). Used only by tests."
        " Fix: connect it to the production code that needs it"
        " or remove it and its tests."
    )
    assert ran(given, "unused-tests") == Verdict(status=Passed())


RELEASE_COMMAND: Final = (
    "-m pytest -p no:cacheprovider -q -p standards_hypothesis_runner"
)


PROBE: Final = (
    "-c import importlib.util, sys;"
    f" sys.exit(importlib.util.find_spec({RECORDER!r}) is None)"
)


def test_test_reports_the_failures_of_the_junit_report(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    fake = Fake(report=JUNIT, test_status=1)
    given = faked(root, fake)
    assert ran(given, "test") == FAILED
    report = (given.logs / "test.xml").as_posix()
    assert calls(root, "tree-python") == (
        PROBE,
        (
            f"{RELEASE_COMMAND} --rootdir={root} -m "
            f" --standards-hypothesis-profile=full --junitxml={report} -o junit_family=xunit1"
        ),
    )
    passing = faked(root, replace(fake, test_status=0))
    assert ran(passing, "test") == Verdict(status=Passed())


def test_the_python_check_returns_individual_test_times(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    report = JUNIT.replace('line="0"', 'line="0" time="301.2"')
    given = faked(root, Fake(report=report, test_status=0))
    assert ran(given, "test").duration_by_scope == FrozenOrderedDict((
        (ScopeName("tests/test_a.py::test_passes"), 302),
    ))


def test_test_puts_pytest_s_base_folder_in_the_run_s_temp_folder(
    root: Path,
) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    temp = root.parent / "temp"
    temp.mkdir()
    tools = shells.faked(partial(Fake().run, root))
    environment = FrozenOrderedDict.of({"TMPDIR": str(temp)})
    given = with_tree(
        context(
            root,
            tools=tools,
            environment=environment,
        )
    )
    assert ran(given, "test") == Verdict(status=Passed())
    _, tested = calls(root, "tree-python")
    (made,) = temp.iterdir()
    assert made.name.startswith("test.")
    assert f" --basetemp={made} --junitxml=" in tested


def test_test_fails_when_the_junit_report_cannot_be_read(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    fake = Fake(report="<testsuites>", test_status=2)
    given = faked(root, fake)
    malformed = ran(given, "test")
    assert isinstance(malformed.status, Failed)
    assert malformed.status.reason is not None
    assert "Invalid XML" in malformed.status.reason.text
    assert "test: Invalid XML" in log(given, check="test")
    unreported = faked(root, replace(fake, report=None))
    assert ran(unreported, "test") == Verdict(status=Failed())
    missing = faked(root, Fake(missing=FrozenList(("tree-python",))))
    assert ran(missing, "test") == MISSING_TREE_PYTHON


def test_test_refuses_to_run_without_a_librarian_tree(root: Path) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    given = replace(faked(root, Fake()), open_tree=None)
    verdict = ran(given, "test")
    assert verdict == Verdict(
        status=Failed(
            reason=Reason(text="librarian's test tree requires a Git checkout")
        )
    )
    assert calls(root, "tree-python") == ()


@pytest.mark.parametrize(
    "failure",
    FrozenList((None, EnvironmentFailed(command=FrozenList(("uv", "sync"))))),
)
def test_a_tree_lease_belongs_to_one_run(
    root: Path,
    failure: EnvironmentFailed | None,
) -> None:
    given = faked(root, Fake())
    acquired = root.parent / "acquired"
    released = root.parent / "released"

    @contextmanager
    def lease() -> Generator[TreeRun | EnvironmentFailed]:
        acquired.touch(exist_ok=False)
        try:
            yield (
                failure
                if failure is not None
                else TreeRun(
                    root=PurePosixPath(root),
                    command=FrozenList(("tree-python", "-m", "pytest")),
                    environment=given.environment,
                    requested=TRACKED_PYTEST,
                    isolation=Isolation.TRACKED_TREE,
                    limitation=pytest_limitation(
                        TRACKED_PYTEST, isolation=Isolation.TRACKED_TREE
                    ),
                )
            )
        finally:
            released.touch(exist_ok=False)

    request = python.tested(replace(given, open_tree=lease), selected=())
    assert not acquired.exists()
    assert not released.exists()
    result = completed(request)
    assert acquired.exists()
    assert released.exists()
    expected = Failed if failure is not None else Passed
    assert isinstance(result.status, expected)


@pytest.mark.parametrize(
    ("reason", "message"),
    FrozenList((
        (PreparationFailure.SYNC, "`uv sync --frozen` failed"),
        (
            PreparationFailure.FILES_CHANGED,
            "the prepared files differ from the tracked snapshot",
        ),
        (
            PreparationFailure.INTERPRETER_CHANGED,
            "the prepared interpreter differs from the pinned interpreter",
        ),
        (
            PreparationFailure.DEPENDENCIES_CHANGED,
            "the installed dependencies differ from the snapshot",
        ),
    )),
)
def test_test_reports_librarian_s_environment_failure(
    root: Path,
    reason: PreparationFailure,
    message: str,
) -> None:
    write(
        root, files=FrozenOrderedDict.of({"tests/test_a.py": "", "uv.lock": ""})
    )
    failure = EnvironmentFailed(
        command=FrozenList(("uv", "sync", "--frozen")), reason=reason
    )
    given = replace(
        faked(root, Fake()), open_tree=partial(nullcontext, failure)
    )
    assert ran(given, "test") == Verdict(
        status=Failed(
            reason=Reason(
                text=f"could not prepare librarian's test tree: {message}"
            ),
        ),
    )
    assert calls(root, "tree-python") == ()


def test_test_runs_the_selected_files_recorded_under_the_full_profile(
    root: Path,
) -> None:
    conftest = 'settings.register_profile(  "full", max_examples=1000)\n'
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "tests/conftest.py": conftest,
            "tests/test_a.py": "",
            "tests/test_b.py": "",
        }),
    )
    given = faked(root, Fake(recorder_status=0))
    selected = ("tests/test_a.py", "tests/test_b.py")
    assert ran(given, "test", selected=selected) == Verdict(status=Passed())
    _, tested = calls(root, "tree-python")
    junit = (given.logs / "test.xml").as_posix()
    assert tested == (
        f"{RELEASE_COMMAND} --rootdir={root} "
        "-p standards_python.pytest_recording "
        "-m "
        " --standards-hypothesis-profile=full tests/test_a.py tests/test_b.py"
        f" --junitxml={junit} -o junit_family=xunit1"
    )


def test_test_reruns_what_pytest_collects_and_names_each_test_it_cannot(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({"uv.lock": "", "tests/test_a.py": ""}),
    )
    listed = "tests/test_a.py::test_f\ntests/test_a.py::Cargo::test_g[1]\n"
    unfound = "tests/test_a.py::Cargo::tested"
    given = faked(root, Fake(listed=listed, unfound=unfound))
    kept = (
        "tests/test_a.py::test_f",
        "tests/test_a.py::Cargo",
        "tests/test_a.py::Cargo::test_g",
    )
    lost = (unfound, "tests/test_b.py::test_h")
    assert ran(given, "test", selected=(*kept, *lost)) == Verdict(
        status=Passed(),
        unrun=FrozenOrderedDict(
            (test, Reason(text=f"pytest collects no test {test}"))
            for test in lost
        ),
    )
    made = calls(root, "tree-python")
    first, rerun = (call for call in made if "--junitxml=" in call)
    (collect,) = (call for call in made if "--collect-only" in call)
    assert (
        f" -m  --standards-hypothesis-profile=full {' '.join((*kept, unfound))} --junitxml="
        in first
    )
    assert (
        collect
        == f"{RELEASE_COMMAND} --rootdir={root} -m  --standards-hypothesis-profile=full --collect-only tests/test_a.py"
    )
    assert (
        f" -m  --standards-hypothesis-profile=full {' '.join(kept)} --junitxml="
        in rerun
    )


def definition(path: PurePosixPath, name: str, *, first: int = 1) -> Definition:
    return Definition(
        scope=ScopeName(f"{path}::{name}"),
        path=path,
        name=FrozenList(name.split(".")),
        first=first,
        last=first + 1,
    )


def mutation_ran(given: Context, *definitions: Definition) -> Verdict:
    return verdicts.ran(
        named(given, "mutation"),
        given=given,
        definitions=definitions,
    )


def test_mutation_reports_an_unreadable_generation_marker(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "src/app/core.py": "",
            "mutants/checks-run": "",
        }),
    )
    given = faked(root, Fake())
    (given.logs / "mutants").mkdir()
    _ = (given.logs / "mutants/checks-run").write_bytes(b"# \xff\n")
    target = definition(PurePosixPath("src/app/core.py"), "f")
    result = mutation_ran(given, target)

    assert isinstance(result.status, Failed)
    diagnostic = log(given, check="mutation")
    assert "mutants/checks-run is not UTF-8:" in diagnostic
    assert "at byte 2" in diagnostic


def test_mutation_runs_only_the_mutants_of_the_functions_it_is_given(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "src/app/core.py": "",
            "mutants/old": "",
        }),
    )
    codes = FrozenOrderedDict.of({
        "app.core.x_f__mutmut_1": 0,
        "app.core.x_f__mutmut_2": 1,
        "app.core.x\u01c1Box\u01c1put__mutmut_1": 1,
    })
    fake = Fake(meta=("src/app/core.py", meta(codes)))
    given = faked(root, fake)
    survived = definition(PurePosixPath("src/app/core.py"), "f", first=4)
    kept = definition(PurePosixPath("src/app/core.py"), "Box.put", first=9)
    assert mutation_ran(given, survived, kept) == Verdict(
        status=Passed(),
        passed=FrozenOrderedSet((survived.scope, kept.scope)),
        survivors=FrozenOrderedDict(((survived.scope, 1), (kept.scope, 0))),
        owned=FrozenOrderedDict.of({
            survived.scope: FrozenList(),
            kept.scope: FrozenList(),
        }),
    )
    assert (root / "mutants/old").exists()
    probe, run = calls(root, "tree-python")
    assert probe == "-c import os; os.fork"
    assert run.endswith(
        "mutmut_runner.py -- --max-children 1 app.core.x_f__mutmut_* app.core.xǁBoxǁput__mutmut_*"
    )
    assert "mutmut ran" in log(given, check="mutation")
    assert "app.core.x_f__mutmut_1: survived" in log(given, check="mutation")
    assert "src/app/core.py::f: 1 killed, 1 survived, 0 untested" in log(
        given,
        check="mutation",
    )


def meta[Code: int | None](codes: OrderedMapping[str, Code]) -> str:
    return dumps(
        FrozenOrderedDict.of({"exit_code_by_key": codes}), default=dict
    )


def test_mutation_without_mutable_functions_runs_nothing(root: Path) -> None:
    write(root, files=FrozenOrderedDict.of({"uv.lock": "", "src/a.py": ""}))
    given = faked(root, Fake())
    target = definition(PurePosixPath("src/a.py"), "A.B.c")
    assert mutation_ran(given, target) == Verdict(
        status=Passed(),
    )
    assert mutation_ran(given) == Verdict(status=Passed())
    assert calls(root, "tree-python") == ()


def test_mutation_units_are_the_functions_outside_the_shell(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "pyproject.toml": LAYERS,
            "src/app/core/model.py": "",
            "src/app/shell/[io].py": "",
            "src/app/__main__.py": "",
            "tests/test_app.py": "",
        }),
    )
    grain = named(context(root), "mutation").units.grain
    assert isinstance(grain, PerMutant)
    assert isinstance(grain.files, Matching)
    wanted = grain.files.wanted
    assert FrozenList(
        path
        for path in (
            "src/app/core/model.py",
            "src/app/shell/[io].py",
            "src/app/__main__.py",
            "tests/test_app.py",
        )
        if wanted(PurePosixPath(path))
    ) == ("src/app/core/model.py",)


LAYERS: Final = """\
[[tool.importlinter.contracts]]
type = "layers"
containers = ["app"]
layers = ["shell", "core"]
"""


def test_mutation_leaves_the_shell_unmutated(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "pyproject.toml": LAYERS,
            "src/app/core/model.py": "",
            "src/app/shell/[io].py": "",
            "src/app/__main__.py": "",
        }),
    )
    codes = meta(FrozenOrderedDict.of({"app.core.model.x_f__mutmut_1": 0}))
    fake = Fake(meta=("src/app/core/model.py", codes))
    target = definition(PurePosixPath("src/app/core/model.py"), "f")
    verdict = mutation_ran(
        faked(root, fake),
        target,
    )
    assert isinstance(verdict.status, Passed)
    _, run = calls(root, "tree-python")
    assert "mutmut_runner.py " in run
    selected = (
        "src/app/__main__.py src/app/shell/[[]io].py -- --max-children 1"
        " app.core.model.x_f__mutmut_*"
    )
    assert run.endswith(selected)
    write(
        root,
        files=FrozenOrderedDict.of({"pyproject.toml": "[tool.importlinter\n"}),
    )
    check = named(context(root), "mutation")
    assert isinstance(check.run, Verdict)


def test_mutation_is_skipped_without_fork_and_fails_when_mutmut_fails(
    root: Path,
) -> None:
    write(root, files=FrozenOrderedDict.of({"uv.lock": "", "src/a.py": ""}))
    given = definition(PurePosixPath("src/a.py"), "f")
    failing = Fake(mutmut_status=1)
    assert mutation_ran(faked(root, failing), given) == Verdict(status=Failed())
    unforked = faked(root, replace(failing, fork_status=1))
    assert mutation_ran(unforked, given) == NO_FORK
    nothing = replace(failing, says=NOTHING_MATCHES.decode())
    assert mutation_ran(faked(root, nothing), given) == Verdict(status=Passed())
    missing = faked(root, Fake(missing=FrozenList(("tree-python",))))
    assert mutation_ran(missing, given) == MISSING_TREE_PYTHON


def test_mutation_runs_in_the_mutants_of_its_run(
    root: Path,
    tmp_path: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "uv.lock": "",
            "src/a.py": "",
            "src/b.py": "",
            "mutants/old": "",
        }),
    )
    given = faked(root, Fake())
    _ = completed(
        mutated(
            given,
            shell=(),
            definitions=(definition(PurePosixPath("src/a.py"), "f"),),
        )
    )
    assert (root / "mutants/old").exists()
    write(given.logs, files=FrozenOrderedDict.of({"mutants/kept": ""}))
    _ = completed(
        mutated(
            given,
            shell=(),
            definitions=(definition(PurePosixPath("src/b.py"), "g"),),
        )
    )
    assert (given.logs / "mutants/kept").exists()
    tools = shells.faked(partial(Fake().run, root))
    later = with_tree(
        context(
            root,
            logs=tmp_path / "later",
            tools=tools,
        )
    )
    (tmp_path / "later").mkdir()
    _ = completed(
        mutated(
            later,
            shell=(),
            definitions=(definition(PurePosixPath("src/a.py"), "f"),),
        )
    )
    assert not (root / "mutants/kept").exists()


LIBRARY: Final = "def helper():\n    return 1\n\n\ndef stale():\n    return 2\n"
USER: Final = "from app.library import helper\n\nhelper()\n\n\ndef dead():\n    return 3\n"
EXTRA: Final = "def never_called():\n    return 1\n"
ABLE: Final = """\
def test_never_called():
    return 1


class NeverTested:
    pass
"""
NOQA_IN_STRINGS: Final = """\
MARKER = "# noqa"


def quiet(marker: str = "# noqa") -> str:
    return marker
"""
IGNORED_ARGUMENTS: Final = """\
def handle(_event: int, _: int) -> int:
    return 1


_ = handle(1, 2)
"""
UNCOLLECTED_TESTS: Final = """\
class Helper:
    def test_method(self):
        pass


def outer():
    def test_inner():
        pass
"""


def swept(project: Path, check: str = "unused") -> Verdict:
    return ran(context(project), check)


def found(verdict: Verdict) -> OrderedSequence[str]:
    return FrozenList(
        f"{finding.path}:{finding.line} {finding.message}"
        for finding in verdict.findings
    )


def test_vulture_reads_the_uses_in_a_file_excepted_from_unused(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/__init__.py": "",
            "app/library.py": LIBRARY,
            "app/user.py": USER,
            "exceptions.toml": entry("app/user.py", rule="unused"),
        }),
    )
    track(root / "exceptions.toml")
    verdict = swept(root)
    assert isinstance(verdict.status, Failed)
    (stale,) = found(verdict)
    assert stale.startswith("app/library.py:5 unused function 'stale'")


def test_no_finding_left_after_the_excepted_files_passes(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/__init__.py": "",
            "app/library.py": LIBRARY,
            "app/user.py": USER,
            "exceptions.toml": entry("app/**", rule="unused"),
        }),
    )
    track(root / "exceptions.toml")
    assert swept(root) == Verdict(status=Passed())


def test_an_exception_for_both_sides_stays_live_while_either_finds_one(
    root: Path,
) -> None:
    tested = FrozenOrderedDict.of({
        "tests/test_a.py": "def _dead():\n    return 1\n",
    })
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/app/a.py": "",
            **tested,
            "exceptions.toml": entry("**/*.py", rule="unused"),
        }),
    )
    track(root / "exceptions.toml")
    assert swept(root) == Verdict(status=Passed())
    assert swept(root, "unused-tests") == Verdict(status=Passed())
    write(root, files=FrozenOrderedDict.of({"tests/test_a.py": ""}))
    stale = swept(root)
    assert isinstance(stale.status, Failed)
    assert "exceptions.toml (**/*.py, unused): matches no finding" in log(
        context(root),
        check="unused",
    )
    assert swept(root, "unused-tests") == Verdict(status=Passed())


def test_a_project_s_vulture_config_does_not_relax_unused(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/__init__.py": "",
            "app/library.py": LIBRARY,
            "app/user.py": "from app.library import helper\n\nhelper()\n",
            "pyproject.toml": '[tool.vulture]\nignore_names = ["stale"]\n',
        }),
    )
    (stale,) = found(swept(root))
    assert "'stale'" in stale


def test_unused_reads_an_untracked_file(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/ordered/__init__.py": "",
            "src/ordered/extra.py": EXTRA.replace("never", "_never"),
        }),
    )
    (dead,) = found(swept(root))
    assert dead.startswith("src/ordered/extra.py:1 ")


def test_test_names_in_a_source_fail_unused_under_a_test_checkout(
    tmp_path: Path,
) -> None:
    (tmp_path / "test").mkdir()
    checkout = repository(tmp_path / "test")
    write(
        checkout,
        files=FrozenOrderedDict.of({
            "src/ordered/__init__.py": "",
            "src/ordered/able.py": ABLE,
        }),
    )
    verdict = swept(checkout)
    assert len(found(verdict)) == 2


def test_a_test_function_pytest_never_collects_fails_unused_tests(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "tests/__init__.py": "",
            "tests/helpers.py": "def test_never_collected():\n    return 1\n",
        }),
    )
    (uncollected,) = found(swept(root, "unused-tests"))
    assert uncollected.startswith("tests/helpers.py:1 ")


def test_test_names_pytest_never_collects_fail_unused_tests(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "tests/__init__.py": "",
            "tests/test_mod.py": UNCOLLECTED_TESTS,
        }),
    )
    verdict = swept(root, "unused-tests")
    assert len(found(verdict)) == 4


def test_a_noqa_inside_a_string_hides_nothing_from_unused(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/pkg/__init__.py": "",
            "src/pkg/extra.py": NOQA_IN_STRINGS,
        }),
    )
    verdict = swept(root)
    assert len(found(verdict)) == 2


def test_a_dead_private_variable_fails_unused(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/pkg/__init__.py": "",
            "src/pkg/extra.py": "_DEAD = 1\n",
        }),
    )
    (dead,) = found(swept(root))
    assert "'_DEAD'" in dead


def test_an_underscore_argument_passes_unused(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "src/pkg/__init__.py": "",
            "src/pkg/extra.py": IGNORED_ARGUMENTS,
        }),
    )
    assert swept(root) == Verdict(status=Passed())


def test_a_vulture_error_fails_the_unused_check(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/__init__.py": "",
            "app/broken.py": "def (:\n",
            "exceptions.toml": entry("app/**", rule="unused"),
        }),
    )
    track(root / "exceptions.toml")
    verdict = swept(root)
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings


def test_a_failed_ast_grep_reports_no_stale_exception(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "",
            "exceptions.toml": entry("a.py", rule="x"),
        }),
    )
    given = faked(root, Fake(status=2))
    assert ran(given, "rules") == Verdict(status=Failed())
    assert "matches no finding" not in log(given, check="rules")


UNSHAPED: Final = """\
# Examples

```python
from enum import StrEnum
class Shade(StrEnum):
    DARK = 'dark'
def shaded(first_shade: Shade, second_shade: Shade, third_shades: Shade) -> bool:
    return first_shade == second_shade
```
"""
SHAPED: Final = """\
# Examples

```python
from enum import StrEnum


class Shade(StrEnum):
    DARK = "dark"


def shaded(
    first_shade: Shade, second_shade: Shade, third_shades: Shade
) -> bool:
    return first_shade == second_shade
```
"""


def test_skill_examples_take_the_shape_the_format_check_accepts(
    root: Path,
) -> None:
    given = shells.real(root, tools=SUBPROCESSES)
    path = PurePosixPath(".agents/skills/standards-python/examples.md")
    assert (
        formatted_text(given, path=path, text=UNSHAPED) > runtime.run
    ) == Ok(SHAPED)
    assert (formatted_text(given, path=path, text=SHAPED) > runtime.run) == Ok(
        SHAPED
    )


def test_the_runtime_fixer_keeps_assignments_that_install_a_schema(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.standards]\nrole = "runtime"\n',
            "config.py": 'def configure(cls): setattr(cls, "__pydantic_config__", {})\n',
        }),
    )
    track(root / "pyproject.toml")
    given = faked(root, Fake(found="[]"))
    assert fixed(given, "lint") == Verdict(status=Passed())
    *_, command = calls(root)
    assert "--unfixable B010" in command
    assert "--fix" in command


def test_rewrite_uses_the_manifest_at_execution(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "a.py": "numbers = [1]\n",
            "pyproject.toml": "",
        }),
    )
    given = faked(root, Fake())
    work = rules_rewritten(given, files=FrozenList((PurePosixPath("a.py"),)))
    assert not calls(root)
    _ = (root / "pyproject.toml").write_text("[invalid")
    verdict = completed(work)
    assert isinstance(verdict.status, Failed)
    assert not calls(root)
    assert (root / "a.py").read_text() == "numbers = [1]\n"


STORE_TEST: Final = "tests/test_store.py"


def store_project(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": CONTRACT.format("app"),
            "src/app/__init__.py": "",
            "src/app/shell/__init__.py": "",
            "src/app/shell/db.py": "VALUE = 1\n",
            "src/app/shell/fs.py": "VALUE = 2\n",
            "tests/helper.py": "from app.shell import db, fs\n",
            "tests/conftest.py": (
                "import pytest\n"
                "import helper\n"
                "@pytest.fixture\n"
                "def store(): return helper.db.VALUE\n"
            ),
            STORE_TEST: "def test_store(store): pass\n",
        }),
    )


def test_symbol_rules_enforce_shell_routes_and_exact_suite_approval(
    root: Path,
) -> None:
    store_project(root)
    (finding,) = ran(context(root), "symbol-rules").findings
    assert finding.rule == "test-shell-boundary"
    assert finding.path == PurePosixPath(STORE_TEST)
    assert (
        "tests/conftest.py::store -> tests/helper.py -> src/app/shell/fs.py"
        in finding.message
    )
    assert "fix: fake the collaborator" in finding.message
    approval = '[[e2e]]\npath = "tests/test_store.py"\n'
    write(root, files=FrozenOrderedDict.of({"checks.toml": approval}))
    assert ran(context(root), "symbol-rules").findings == (finding,)
    track(root / "checks.toml")
    assert ran(context(root), "symbol-rules") == Verdict(status=Passed())
    write(root, files=FrozenOrderedDict.of({"checks.toml": ""}))
    assert ran(context(root), "symbol-rules").findings == (finding,)
    write(
        root,
        files=FrozenOrderedDict.of({
            "tests/helper.py": "from app.shell import db\n"
        }),
    )
    assert ran(context(root), "symbol-rules") == Verdict(status=Passed())


def test_symbol_rules_report_invalid_suite_approval(root: Path) -> None:
    store_project(root)
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[e2e]]\npath = "tests/missing.py"\n'
        }),
    )
    track(root / "checks.toml")
    given = context(root)
    assert isinstance(ran(given, "symbol-rules").status, Failed)
    assert "names no test file" in log(given, check="symbol-rules")


def test_the_shell_boundary_owns_its_exception_until_the_helper_is_fixed(
    root: Path,
) -> None:
    store_project(root)
    waiver = entry(STORE_TEST, rule="test-shell-boundary")
    write(root, files=FrozenOrderedDict.of({"exceptions.toml": waiver}))
    track(root / "exceptions.toml")
    assert ran(context(root), "symbol-rules") == Verdict(status=Passed())
    write(
        root,
        files=FrozenOrderedDict.of({
            "tests/helper.py": "from app.shell import db\n"
        }),
    )
    given = context(root)
    assert isinstance(ran(given, "symbol-rules").status, Failed)
    assert "test-shell-boundary" in log(given, check="symbol-rules")


BLOCKING_ADAPTER: Final = "blocking.call(partial(worktree, folder))"


@pytest.mark.parametrize(
    ("path", "text"),
    FrozenList((
        (PurePosixPath("cli.py"), "from asyncio import to_thread as worker\n"),
        (
            PurePosixPath("shell/read.pyw"),
            "import asyncio as aio\ninvoke = aio.to_thread\n",
        ),
        (
            PurePosixPath("tests/test_read.py"),
            "from asyncio.threads import to_thread\n",
        ),
        (
            PurePosixPath("conftest.py"),
            "from asyncio import threads\nworker = threads.to_thread\n",
        ),
        (
            PurePosixPath("shell/bridge.py"),
            "import asyncio\nasync def adapter(job):\n    return await asyncio.to_thread(job)\n",
        ),
    )),
)
def test_thread_advice_uses_the_adopters_blocking_effect(
    root: Path,
    path: PurePosixPath,
    text: str,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            path.as_posix(): text,
            "std/__init__.py": "",
            "std/blocking.py": "def call(work, *, catching=()): ...\n",
        }),
    )
    given = faked(root, Fake())
    (finding,) = ran(given, "rules", selected=(path.as_posix(),)).findings
    assert finding.rule == "asyncio-to-thread"
    assert BLOCKING_ADAPTER in finding.message
    assert "catching=OSError" in finding.message
    assert "std.files" in finding.message
    assert "synchronous" in finding.message


@pytest.mark.parametrize(
    "api",
    FrozenList((
        "",
        "def call(work): ...",
        "def call(work, *, catching): ...",
        "def call(work, more, *, catching=()): ...",
        "def call(work, *, catching=(), mode): ...",
        "async def call(work, *, catching=()): ...",
        "class call: ...",
    )),
)
def test_thread_rule_preserves_the_boundary_without_a_usable_adapter(
    root: Path,
    api: str,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "launch.py": "from asyncio import to_thread\n",
            "std/__init__.py": "",
            "std/blocking.py": api,
        }),
    )
    given = faked(root, Fake())
    (finding,) = ran(given, "rules", selected=("launch.py",)).findings
    assert finding.rule == "asyncio-to-thread"
    assert "std.files" in finding.message
    assert "named shell adapter" in finding.message
    assert "blocking.call" not in finding.message
