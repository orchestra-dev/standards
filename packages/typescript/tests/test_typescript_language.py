import re
from fnmatch import fnmatchcase
from functools import partial
from itertools import pairwise
from json import dumps
from pathlib import Path, PurePosixPath
from re import fullmatch, search
from typing import Final, Literal
lazy from collections.abc import Callable, Iterable, Iterator

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import (
    Failed,
    Finding,
    Passed,
    Skipped,
    Verdict,
)
from checks.plan.declaration import (
    NO_TOOLS,
    Context,
    Definition,
    Finished,
    Invocation,
    SeparateStreams,
    Tools,
)
from checks.plan.package import Run
from checks.plan.selection import Selection
from checks.runtime.adapters import completed
from checks.runtime.git import worktree
from checks.runtime.package import languages
from checks.runtime.runner import (
    Host,
    Session,
    aggregate_mutations,
    initial,
    prepared,
)
from checks.runtime.units import (
    Checking,
    ExternalStandards,
    Growing,
    Opened,
    Shipped,
    Unknown,
    check_of,
    opened,
)
from librarian.core.tree import File, RepoPath, parse_path
from librarian.core.units import NamedTest, Recorded, Unit
from librarian.core.verification import ScopeName
from standards_testkit import shells, verdicts
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, STANDARDS, decode_json, entry, ok
from standards_testkit.runner import appended, host
from standards_testkit.shells import CALLS, calls, context
from standards_testkit.worktrees import (
    repository,
    track,
    tracked,
    tracked_project,
    write,
)
from std import runtime
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, field, record, to
from std.result import Err, Ok, raised
from std.schema import Malformed
lazy from checks.plan.declaration import Check

from standards_typescript.languages.typescript import (
    LANGUAGE,
    NO_MANIFEST,
    NO_NODE,
    NO_SCRIPTS,
    NO_STRYKER,
    NO_VITEST,
    TSGOLINT,
    TSGOLINT_PATH,
    checks,
    formatted_text,
    mutable,
    mutated,
    project_paths,
    tools_folder,
    vitest_verdict,
)
from tests.web_fixtures import web_fixture

ORDER: Final = (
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
    "unused",
    "unused-tests",
    "test",
    "mutation",
    "duplication",
    "volume",
)
WORKSPACE: Final = FrozenOrderedDict.of({
    "package.json": dumps(
        FrozenOrderedDict.of({
            "name": "root",
            "workspaces": FrozenList("packages/*"),
        }),
        default=dict,
    ),
    "packages/a/package.json": dumps(
        FrozenOrderedDict.of({"name": "a"}),
        default=dict,
    ),
    "packages/a/src/x.ts": web_fixture(
        "test_typescript_language/workspace-x.ts"
    ),
    "src/y.ts": web_fixture("test_typescript_language/workspace-y.ts"),
    "package-lock.json": "{}\n",
    "README.md": "# Read me\n",
})
UNFORMATTED: Final = "packages/a/src/x.ts\n"
COMPILED: Final = """\
src/y.ts(3,7): warning TS377136: `effect/Path#Path` is an unstable API.
src/y.ts(1,14): error TS2322: Type 'string' is not assignable to type 'number'.
error TS5083: Cannot read file 'missing.json'.
"""
CLEAN: Final = '{"diagnostics": []}'
LINTED: Final = dumps(
    FrozenOrderedDict.of({
        "diagnostics": FrozenList(
            FrozenOrderedDict.of({
                "message": "Unexpected use of '&'.",
                "code": "eslint(no-bitwise)",
                "severity": "error",
                "filename": "./src/masked.ts",
                "labels": FrozenList(
                    FrozenOrderedDict.of({
                        "span": FrozenOrderedDict.of({
                            "offset": 9,
                            "length": 1,
                            "line": 2,
                            "column": 7,
                        }),
                    })
                ),
            }),
            FrozenOrderedDict.of({
                "message": "Parse error",
                "severity": "warning",
                "filename": "src/broken.ts",
            }),
        ),
    }),
    default=dict,
)
NO_ISSUES: Final = '{"issues": []}'
KNIP_REPORT: Final = dumps(
    FrozenOrderedDict.of({
        "issues": FrozenList(
            FrozenOrderedDict.of({
                "file": "src/a.ts",
                "owners": FrozenList(FrozenOrderedDict.of({"name": "@team"})),
                "files": FrozenList(),
                "exports": FrozenList(
                    FrozenOrderedDict.of({
                        "name": "lower",
                        "line": 3,
                        "col": 14,
                        "pos": 60,
                    }),
                    FrozenOrderedDict.of({
                        "name": "Shape",
                        "namespace": "shapes",
                        "line": 5,
                    }),
                ),
                "duplicates": FrozenList(
                    FrozenList(
                        FrozenOrderedDict.of({"name": "a", "line": 1}),
                        FrozenOrderedDict.of({"name": "b"}),
                    )
                ),
            }),
            FrozenOrderedDict.of({
                "file": "package.json",
                "binaries": FrozenList(
                    FrozenOrderedDict.of({"name": "wasm-pack"})
                ),
            }),
            FrozenOrderedDict.of({
                "file": "./src/dead.ts",
                "files": FrozenList(
                    FrozenOrderedDict.of({"name": "src/dead.ts"})
                ),
            }),
        ),
    }),
    default=dict,
)
UNUSED_FINDINGS: Final = FrozenList(
    Finding(
        rule="knip/exports",
        message="unused export `lower`",
        path=PurePosixPath("src/a.ts"),
        line=3,
    ),
    Finding(
        rule="knip/exports",
        message="unused export `shapes.Shape`",
        path=PurePosixPath("src/a.ts"),
        line=5,
    ),
    Finding(
        rule="knip/duplicates",
        message="duplicate export `a, b`",
        path=PurePosixPath("src/a.ts"),
        line=1,
    ),
    Finding(
        rule="knip/binaries",
        message="unlisted binary `wasm-pack`",
        path=PurePosixPath("package.json"),
    ),
    Finding(
        rule="knip/files",
        message="unused file `src/dead.ts`",
        path=PurePosixPath("src/dead.ts"),
    ),
)
HINTS_REPORTER: Final = (
    STANDARDS
    / "packages/typescript/src/standards_typescript/config/knip-hints.config.mjs"
).as_posix()
HINTS: Final = dumps(
    FrozenList(
        FrozenOrderedDict.of({
            "type": "ignoreBinaries",
            "identifier": "cargo",
            "workspace": ".",
        })
    ),
    default=dict,
)

OXLINT_NAME: Final = "oxlint.config.ts"
OXLINT_CONFIG: Final = web_fixture("test_typescript_language/oxlint-config.ts")
REPLIES: Final = (
    ("*require.resolve*", "resolve"),
    ("*--debug=files*", "files"),
    ("*--rules*", "rules"),
    ("*oxlint.imports.mjs*--format=json*", "oxlint-imports"),
    (
        "*oxlint.audit.mjs*--format=json --no-error-on-unmatched-pattern*",
        "oxlint-audit",
    ),
    ("*oxlint.config.mjs*--format=json*", "oxlint"),
    ("*--format=json*", "json"),
    ("*oxfmt*", "oxfmt"),
    ("*effect-tsgo*", "tsgo"),
    ("*--print-config*", "printed"),
)
DEFAULTS: Final = FrozenOrderedDict.of({
    "resolve": "/tools/tsgolint\n",
    "rules": "[]",
    "json": CLEAN,
    "oxlint": CLEAN,
    "oxlint-imports": CLEAN,
    "oxlint-audit": CLEAN,
    "knip": NO_ISSUES,
    "knip-tests": NO_ISSUES,
    "knip-audit": NO_ISSUES,
    "knip-hints": "[]",
})
KNIP_CONFIGS: Final = FrozenOrderedDict.of({
    "knip.json": "knip",
    "knip-tests.json": "knip-tests",
})
STRYKER_REPORT: Final = re.compile(r'jsonReporter: \{ fileName: "([^"]*)"')


def after(argv: OrderedSequence[str], flag: str) -> Iterator[str]:
    return (value for given, value in pairwise(argv) if given == flag)


@record
class Node:
    texts: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict[str, str],
    )
    statuses: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict[str, int],
    )

    def text(self, key: str) -> str:
        return self.texts.get(key, DEFAULTS.get(key, ""))

    def said(self, key: str, printed: str | None = None) -> Finished:
        told = printed if printed is not None else self.text(key)
        return Finished(status=self.statuses.get(key, 0), stdout=told.encode())

    def wrote(self, path: Path, key: str) -> None:
        if text := self.text(key):
            _ = path.write_text(text, encoding="utf-8")

    def knip(self, argv: OrderedSequence[str]) -> Finished:
        (_, _, report), (_, _, hints) = (
            output.partition("=") for output in after(argv, "--output-file")
        )
        [config] = after(argv, "--config")
        label = KNIP_CONFIGS.get(Path(config).name, "knip-audit")
        self.wrote(Path(report), label)
        self.wrote(Path(hints), "knip-hints")
        return self.said("knip", self.text("knip-text"))

    def npx(self, cwd: Path, argv: OrderedSequence[str]) -> Finished:
        if "vitest" in argv:
            [report] = (
                given.removeprefix("--outputFile.json=")
                for given in argv
                if given.startswith("--outputFile.json=")
            )
            self.wrote(Path(report), "vitest")
            return self.said("vitest", "vitest printed\n")
        [config] = after(argv, "run")
        text = (cwd / config).read_text(encoding="utf-8")
        report = next(STRYKER_REPORT.finditer(text)).group(1)
        self.wrote(Path(report), "stryker")
        return self.said("stryker", "stryker printed\n")

    def run(self, folder: Path, invocation: Invocation) -> Finished:
        program, *argv = invocation.argv
        appended(f"{' '.join(invocation.argv)}\n", path=folder / CALLS)
        joined = " ".join(argv)
        if program == "npx":
            return self.npx(Path(invocation.cwd), FrozenList.of(argv))
        if "knip.js" in joined:
            return self.knip(FrozenList.of(argv))
        key = next(
            (key for pattern, key in REPLIES if fnmatchcase(joined, pattern)),
            "",
        )
        if key == "oxlint":
            linted = invocation.env.get(TSGOLINT_PATH, "")
            appended(f"{linted}\n", path=folder / "linted")
        return self.said(key)


def given(project: Path, node: Node | None = None) -> Context:
    found = partial((node or Node()).run, project.parent)
    return nowhere(project, shells.faked(found))


def nowhere(project: Path, tools: Tools = NO_TOOLS) -> Context:
    cache = str(project.parent / "cache")
    return context(
        project,
        tools=tools,
        environment=FrozenOrderedDict.of({"XDG_CACHE_HOME": cache}),
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


@pytest.fixture
def tools(root: Path) -> Path:
    raised(tools_folder(given(root)) > runtime.run).mkdir(parents=True)
    return root


def named(context: Context, name: str) -> Check:
    return next(found for found in checks(context) if found.name == name)


def ran(
    context: Context,
    check: str,
    selected: OrderedSequence[str],
) -> Verdict:
    return verdicts.ran(
        named(context, check),
        given=context,
        selected=selected,
        definitions=(A,),
    )


def definition(
    path: PurePosixPath,
    name: str,
    *,
    lines: tuple[int, int],
) -> Definition:
    first, last = lines
    return Definition(
        scope=ScopeName(f"{path}::{name}"),
        path=path,
        name=FrozenList(name),
        first=first,
        last=last,
    )


A: Final = definition(PurePosixPath("src/a.ts"), "a", lines=(1, 4))
B: Final = definition(PurePosixPath("src/b.ts"), "b", lines=(1, 1))


def mutation_ran(
    context: Context,
    definitions: Iterable[Definition],
) -> Verdict:
    selected = FrozenList.of(definitions)
    return completed(mutated(context, definitions=selected))


def test_the_typescript_language_is_declared() -> None:
    loaded = languages().get("typescript")
    assert loaded is not None
    assert ok(loaded()) is LANGUAGE
    assert LANGUAGE.language == "typescript"


def test_the_language_declares_its_checks_in_order(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "tsconfig.json": "{}\n",
            "package.json": "{}\n",
            "src/a.ts": "",
        }),
    )
    declared = checks(context(root))
    assert FrozenList.of(found.name for found in declared) == ORDER
    tools = FrozenOrderedDict.of({
        found.name: found.tools for found in declared if found.tools
    })
    assert tools == FrozenOrderedDict.of({
        "workflows": ("ACTIONLINT", "SHELLCHECK"),
        "format": ("OXFMT",),
        "lint": (
            "OXLINT",
            "OXLINT_TSGOLINT",
            "CLOUDFLARE_OXLINT_CONFIG",
            "TYPESCRIPT",
            "EFFECT_TSGO",
        ),
        "rules": ("AST_GREP",),
        "types": ("TYPESCRIPT", "EFFECT_TSGO"),
        "duplication": ("JSCPD",),
        "unused": ("KNIP",),
        "unused-tests": ("KNIP",),
        "test": ("VITEST", "EFFECT"),
        "mutation": ("STRYKER", "VITEST", "EFFECT"),
        "volume": ("SCC",),
    })
    (root / "tsconfig.json").unlink()
    (root / "package.json").unlink()
    names = FrozenList.of(found.name for found in checks(context(root)))
    for check in ("types", "unused", "unused-tests", "test"):
        assert check not in names
    assert "mutation" in names


def test_the_toolchain_is_the_node_pin_whatever_is_installed(
    tools: Path,
) -> None:
    pinned = f"v{PINS.NODE}"
    assert LANGUAGE.toolchain(given(tools)) == pinned


def test_format_is_scoped_by_the_workspaces_unless_a_config_is_kept(
    root: Path,
) -> None:
    write(root, files=WORKSPACE)
    scoped = LANGUAGE.packages(context(root))
    assert FrozenList.of(scoped) == (".", "packages/a")
    write(root, files=FrozenOrderedDict.of({".oxfmtrc.json": "{}\n"}))
    assert not LANGUAGE.packages(context(root))


def mutable_paths(root: Path) -> FrozenList[PurePosixPath]:
    given = context(root)
    return ok(mutable(given))


def test_mutation_is_a_check_for_each_script_the_stryker_config_mutates(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            **WORKSPACE,
            "packages/a/src/x.test.ts": web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-x-test.ts"
            ),
            "main.ts": web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-main.ts"
            ),
        }),
    )
    declared = mutable_paths(root)
    assert declared == (
        PurePosixPath("packages/a/src/x.ts"),
        PurePosixPath("src/y.ts"),
    )
    write(
        root,
        files=FrozenOrderedDict.of({
            "stryker.config.mjs": web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-stryker-config.ts"
            )
        }),
    )
    assert mutable_paths(root) == declared
    write(
        root,
        files=FrozenOrderedDict.of({
            "stryker.config.json": '{"mutate": ["src/**/*.ts"]}\n',
        }),
    )
    assert mutable_paths(root) == (PurePosixPath("src/y.ts"),)
    write(
        root,
        files=FrozenOrderedDict.of({
            "stryker.config.json": '{"mutate": ["lib/**"]}\n',
        }),
    )
    assert named(context(root), "mutation").run == NO_SCRIPTS


def test_format_checks_the_selected_packages_with_the_standard_config(
    tools: Path,
) -> None:
    write(tools, files=WORKSPACE)
    node = Node(
        texts=FrozenOrderedDict.of({"oxfmt": UNFORMATTED}),
        statuses=FrozenOrderedDict.of({"oxfmt": 1}),
    )
    verdict = ran(given(tools, node), "format", FrozenList("packages/a"))
    assert isinstance(verdict.status, Failed)
    [finding] = verdict.findings
    assert (finding.rule, finding.path) == (
        "oxfmt",
        PurePosixPath("packages/a/src/x.ts"),
    )
    [call] = calls(tools)
    standard = (
        STANDARDS
        / "packages/typescript/src/standards_typescript/config/.oxfmtrc.json"
    ).as_posix()
    assert (
        f" --list-different --no-error-on-unmatched-pattern --config={standard} "
        in (f"{call} ")
    )
    checked = call.split()
    assert "packages/a/src/x.ts" in checked
    assert "README.md" in checked
    assert "package.json" in checked
    assert "src/y.ts" not in checked
    assert "package-lock.json" not in checked
    log = Path(tools.parent / "logs/format.log").read_text(encoding="utf-8")
    assert "packages/a/src/x.ts" in log


def test_format_keeps_a_project_config_and_checks_every_file(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({**WORKSPACE, ".oxfmtrc.jsonc": "{}\n"}),
    )
    node = Node()
    assert ran(given(tools, node), "format", FrozenList()) == Verdict(
        status=Passed(),
    )
    [call] = calls(tools)
    assert "--config=" not in call
    assert "src/y.ts" in call.split()


def test_the_format_fix_runs_oxfmt_as_the_check_with_write(tools: Path) -> None:
    write(tools, files=WORKSPACE)
    found = given(tools, Node())
    assert ran(found, "format", FrozenList()) == Verdict(status=Passed())
    declared = named(found, "format")
    fixed = verdicts.ran(
        amend(declared, to(Check, run=declared.fix or declared.run)),
        given=found,
    )
    assert fixed == Verdict(status=Passed())
    checked, written = calls(tools)
    assert written == checked.replace(" --list-different ", " --write ")
    failing = given(
        tools,
        Node(
            texts=FrozenOrderedDict.of({"oxfmt": "broken\n"}),
            statuses=FrozenOrderedDict.of({"oxfmt": 2}),
        ),
    )
    failed = verdicts.ran(
        amend(declared, to(Check, run=declared.fix or declared.run)),
        given=failing,
    )
    assert failed == Verdict(status=Failed())


def test_format_passes_without_files_and_skips_without_node(
    tools: Path,
) -> None:
    node = Node()
    assert ran(given(tools, node), "format", FrozenList()) == Verdict(
        status=Passed(),
    )
    assert not calls(tools)
    write(tools, files=FrozenOrderedDict.of({"a.ts": ""}))
    assert ran(nowhere(tools), "format", FrozenList()) == NO_NODE


def test_types_reports_the_errors_effect_tsgo_found(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({"tsconfig.json": "{}\n", "src/y.ts": ""}),
    )
    node = Node(
        texts=FrozenOrderedDict.of({"tsgo": COMPILED}),
        statuses=FrozenOrderedDict.of({"tsgo": 2}),
    )
    verdict = ran(given(tools, node), "types", FrozenList())
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList(
            Finding(
                rule="TS2322",
                message="Type 'string' is not assignable to type 'number'.",
                path=PurePosixPath("src/y.ts"),
                line=1,
            ),
            Finding(rule="TS5083", message="Cannot read file 'missing.json'."),
        ),
    )
    [call] = calls(tools)
    config = tools.parent / "logs/tsconfig.json"
    assert call.endswith(f" tsc@{PINS.TYPESCRIPT} -p {config.as_posix()}")
    real = tools.resolve().as_posix()
    merged = config.read_text(encoding="utf-8")
    assert decode_json(
        merged,
        schema=dict[str, JsonValue],
    ) == FrozenOrderedDict.of({
        "extends": [
            f"{real}/tsconfig.json",
            (
                STANDARDS
                / "packages/typescript/src/standards_typescript/config/tsconfig.base.json"
            ).as_posix(),
        ],
        "compilerOptions": FrozenOrderedDict.of({
            "typeRoots": [f"{real}/node_modules/@types"],
        }),
    })
    assert ran(given(tools), "types", FrozenList()) == Verdict(status=Passed())


def test_each_check_that_needs_node_is_skipped_with_a_fix_without_it(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "tsconfig.json": "{}\n",
            "package.json": "{}\n",
            "a.ts": "",
            "oxlint.config.ts": OXLINT_CONFIG,
        }),
    )
    checks = ("exceptions", "format", "lint", "types", "unused", "unused-tests")
    for check in checks:
        verdict = ran(nowhere(tools), check, FrozenList())
        assert verdict == NO_NODE
    assert isinstance(NO_NODE.status, Skipped)
    assert_names_the_fix(
        f"{NO_NODE.status.reason.text}; fix: {NO_NODE.status.reason.fix}",
    )


def test_exceptions_read_the_oxlint_configs_a_project_config_resolves_to(
    tools: Path,
) -> None:
    write(
        tools, files=FrozenOrderedDict.of({"oxlint.config.ts": OXLINT_CONFIG})
    )
    node = Node(
        texts=FrozenOrderedDict.of({"printed": "oxlint said no\n"}),
        statuses=FrozenOrderedDict.of({"printed": 1}),
    )
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert verdict == Verdict(status=Failed())
    [printed] = calls(tools)
    found = search(r" (\S+) (\S+) --config=\1 --print-config$", printed)
    assert found is not None
    virtual, generated = found.groups()
    assert virtual.startswith(f"{tools.resolve().as_posix()}/.standards-run.")
    inspection = tools.parent / "logs/oxlint.inspection.json.mjs"
    assert generated == inspection.as_posix()
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint said no" in log
    assert (
        FrozenList.of(
            raised(tools_folder(given(tools)) > runtime.run).iterdir()
        )
        == ()
    )


def test_exceptions_print_the_project_config_then_the_standard(
    tools: Path,
) -> None:
    write(
        tools, files=FrozenOrderedDict.of({"oxlint.config.ts": OXLINT_CONFIG})
    )
    node = Node(texts=FrozenOrderedDict.of({"printed": "{}\n"}))
    _ = ran(given(tools, node), "exceptions", FrozenList())
    *_, prepared, standard = calls(tools)
    assert prepared.endswith(" --print-config")
    run = fullmatch(r"\S+ \S+ (\S+) \S+   --print-config -c \1", standard)
    assert run is not None
    assert run.group(1).endswith("/oxlint.config.ts")
    assert (
        FrozenList.of(
            raised(tools_folder(given(tools)) > runtime.run).iterdir()
        )
        == ()
    )


def test_exceptions_validate_the_inspection_when_oxlint_cannot_load(
    tools: Path,
) -> None:
    write(
        tools, files=FrozenOrderedDict.of({"oxlint.config.ts": OXLINT_CONFIG})
    )
    write(
        tools.parent / "logs",
        files=FrozenOrderedDict.of({
            "oxlint.inspection.json": dumps(
                FrozenOrderedDict.of({"extendsStandard": False}),
                default=dict,
            ),
        }),
    )
    node = Node(statuses=FrozenOrderedDict.of({"printed": 1}))
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert isinstance(verdict.status, Failed)
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint.config.ts doesn't extend the standard's" in log


def test_exceptions_pass_the_resolved_configs_to_policy(tools: Path) -> None:
    write(
        tools, files=FrozenOrderedDict.of({"oxlint.config.ts": OXLINT_CONFIG})
    )
    write(
        tools.parent / "logs",
        files=FrozenOrderedDict.of({
            "oxlint.inspection.json": dumps(
                FrozenOrderedDict.of({"extendsStandard": False}),
                default=dict,
            ),
        }),
    )
    node = Node(texts=FrozenOrderedDict.of({"printed": "{}\n"}))
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert isinstance(verdict.status, Failed)
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint.config.ts doesn't extend the standard's" in log


def test_the_standards_own_exceptions_run_policy_without_oxlint(
    tools: Path,
) -> None:
    node = Node()
    runner = shells.faked(partial(node.run, tools.parent))
    defaults = nowhere(
        STANDARDS / "packages/typescript/src/standards_typescript/config",
        runner,
    )
    own = amend(defaults, to(Context, logs=tools.parent / "logs"))
    assert ran(own, "exceptions", FrozenList()) == Verdict(status=Passed())
    assert not calls(tools)


def test_the_standards_own_check_leaves_out_their_parts(tmp_path: Path) -> None:
    config = STANDARDS / "packages/typescript/src/standards_typescript/config"
    project = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "tsconfig.base.json": "{}",
            "fixtures/compliant/package.json": "{}",
            "fixtures/compliant/packages/core/test.ts": web_fixture(
                "test_typescript_language/the-standards-own-check-leaves-out-their-parts-project-test.ts"
            ),
        }),
    )
    own = amend(
        context(config, logs=tmp_path), to(Context, snapshot=worktree(project))
    )
    paths = FrozenList.of(project_paths(own))
    assert paths == (PurePosixPath("tsconfig.base.json"),)
    assert not any(PurePosixPath("fixtures") in path.parents for path in paths)
    assert not LANGUAGE.packages(own)


def test_lint_passes_a_project_without_scripts_without_node(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict.of({"README.md": "# Read me\n"}))
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed(),
    )
    assert not calls(tools)


def test_lint_reports_the_problems_in_oxlint_json(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "src/masked.ts": "",
            "README.md": "# Read me\n",
        }),
    )
    node = Node(
        texts=FrozenOrderedDict.of({"oxlint": LINTED}),
        statuses=FrozenOrderedDict.of({"oxlint": 1}),
    )
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList(
            Finding(
                rule="eslint(no-bitwise)",
                message="Unexpected use of '&'.",
                path=PurePosixPath("src/masked.ts"),
                line=2,
            ),
            Finding(
                rule="oxlint",
                message="Parse error",
                path=PurePosixPath("src/broken.ts"),
            ),
        ),
    )
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert (
        "src/masked.ts:2:7: Unexpected use of '&'. [Error/eslint(no-bitwise)]"
        in log
    )
    assert "src/broken.ts: Parse error [Warning/oxlint]" in log
    [linted] = (
        call for call in calls(tools) if "oxlint.config.mjs --config" in call
    )
    assert "--format=json src/masked.ts" in linted
    assert "--untyped" not in linted
    assert "README.md" not in linted
    generated = tools / "node_modules/.cache/standards/oxlint.config.mjs"
    assert "typeAware: false" in generated.read_text(encoding="utf-8")
    assert shells.recorded(tools, name="linted") == ("/tools/tsgolint",)
    assert (
        FrozenList.of(
            raised(tools_folder(given(tools)) > runtime.run).iterdir()
        )
        == ()
    )


def test_lint_fails_naming_what_oxlint_printed_when_it_is_no_report(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict.of({"a.ts": ""}))
    printed = "Failed to parse the configuration\n"
    node = Node(
        texts=FrozenOrderedDict.of({"oxlint": printed}),
        statuses=FrozenOrderedDict.of({"oxlint": 1}),
    )
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Failed(),
    )
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert "Failed to parse the configuration" in log


def test_type_aware_lint_runs_tsgolint_through_the_checks_script(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({"tsconfig.json": "{}\n", "src/a.ts": ""}),
    )
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed(),
    )
    wrapper = tools.parent / "logs/tsgolint"
    settings = tools.parent / "logs/tsgolint.json"
    assert shells.recorded(tools, name="linted") == (wrapper.as_posix(),)
    assert wrapper.read_text(encoding="utf-8") == f"#!{TSGOLINT}\n"
    assert '"binary": "/tools/tsgolint"' in settings.read_text(encoding="utf-8")
    assert (tools.parent / "logs/tsconfig.json").is_file()
    assert not any(
        path.name.startswith(TSGOLINT) for path in tools.parent.rglob("*")
    )


def test_type_aware_lint_scopes_the_root_program_for_tsgolint(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "tsconfig.json": "{}\n",
            "packages/a/tsconfig.json": "{}\n",
            "packages/a/src/a.ts": "",
        }),
    )
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed(),
    )
    scoped = FrozenList.of(
        call for call in calls(tools) if "effect-tsgo" in call
    )
    assert FrozenList.of(flag for *_, flag in map(str.split, scoped)) == (
        "--listFilesOnly",
        "--showConfig",
    )


def test_lint_reports_an_exception_no_lint_problem_matches(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "src/a.ts": "",
            "exceptions.toml": entry("src/a.ts", rule="lint/eslint/no-bitwise"),
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(texts=FrozenOrderedDict.of({"files": "src/a.ts\n"}))
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert isinstance(verdict.status, Failed)
    [finding] = verdict.findings
    assert finding.rule == "stale-exception"
    assert finding.path == PurePosixPath("exceptions.toml")
    assert "src/a.ts, lint/eslint/no-bitwise" in finding.message
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert "exceptions.toml (src/a.ts, lint/eslint/no-bitwise)" in log


def ends(call: str, *argv: str) -> bool:
    return call.endswith(f" {' '.join(argv)}")


def knip_calls(project: Path) -> Iterator[str]:
    return (call for call in calls(project) if "knip.js" in call)


def test_unused_reports_the_issues_in_knip_json(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({"package.json": "{}\n", "src/a.ts": ""}),
    )
    printed = "Unused exports (2)\nlower  src/a.ts:3:14\n"
    node = Node(
        texts=FrozenOrderedDict.of({"knip": KNIP_REPORT, "knip-text": printed}),
        statuses=FrozenOrderedDict.of({"knip": 1}),
    )
    verdict = ran(given(tools, node), "unused", FrozenList())
    assert verdict == Verdict(status=Failed(), findings=UNUSED_FINDINGS)
    [call] = knip_calls(tools)
    report = (tools.parent / "logs/knip.json").as_posix()
    assert ends(
        call,
        "--no-progress",
        "--reporter",
        "symbols",
        "--production",
        "--reporter",
        "json",
        "--output-file",
        f"json={report}",
        "--reporter",
        HINTS_REPORTER,
        "--output-file",
        f"{HINTS_REPORTER}={report.removesuffix('.json')}.hints.json",
        "--config",
        "node_modules/.cache/standards/knip.json",
    )
    written = tools / "node_modules/.cache/standards/knip.json"
    config = decode_json(
        written.read_text(encoding="utf-8"),
        schema=dict[str, JsonValue],
    )
    assert config.get("includeEntryExports") is True
    assert "stryker" not in dumps(config, default=dict)
    log = (tools.parent / "logs/unused.log").read_text(encoding="utf-8")
    assert "lower  src/a.ts:3:14" in log
    assert ran(given(tools), "unused", FrozenList()) == Verdict(status=Passed())


def test_unused_reports_the_path_and_byte_of_an_invalid_knip_config(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict.of({"package.json": "{}\n"}))
    _ = (tools / "knip.json").write_bytes(b'{"bad": "\xff"}')
    verdict = ran(given(tools), "unused", FrozenList())
    assert isinstance(verdict.status, Failed)
    log = (tools.parent / "logs/unused.log").read_text(encoding="utf-8")
    assert "knip.json is not UTF-8: invalid start byte at byte 9" in log


def test_unused_fails_naming_what_knip_printed_without_a_report(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict.of({"package.json": "{}\n"}))
    printed = "ERROR: Unable to load the config\n"
    node = Node(
        texts=FrozenOrderedDict.of({"knip-text": printed}),
        statuses=FrozenOrderedDict.of({"knip": 2}),
    )
    assert ran(given(tools, node), "unused", FrozenList()) == Verdict(
        status=Failed(),
    )
    log = (tools.parent / "logs/unused.log").read_text(encoding="utf-8")
    assert "Unable to load the config" in log
    silent = Node(
        texts=FrozenOrderedDict.of({"knip": ""}),
        statuses=FrozenOrderedDict.of({"knip": 1}),
    )
    assert ran(given(tools, silent), "unused", FrozenList()) == Verdict(
        status=Failed(),
    )
    malformed = Node(texts=FrozenOrderedDict.of({"knip": "not json"}))
    verdict = ran(given(tools, malformed), "unused", FrozenList())
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings


@pytest.mark.parametrize("availability", FrozenList("absent", "present"))
def test_knip_reads_the_fallback_stryker_config_when_the_project_has_none(
    tools: Path,
    *,
    availability: Literal["absent", "present"],
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": "{}\n",
            "node_modules/@stryker-mutator/core/package.json": "{}\n",
            **(
                FrozenOrderedDict.of({
                    ".stryker.conf.mjs": web_fixture(
                        "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-stryker-config.ts"
                    )
                })
                if availability == "present"
                else EMPTY_MAPPING
            ),
        }),
    )
    assert ran(given(tools), "unused", FrozenList()) == Verdict(status=Passed())
    written = tools / "node_modules/.cache/standards/knip.json"
    config = decode_json(
        written.read_text(encoding="utf-8"),
        schema=dict[str, JsonValue],
    )
    fallback = tools / "node_modules/.cache/standards/stryker-fallback.json"
    assert fallback.is_file() is (availability == "absent")
    if availability == "present":
        assert "stryker" not in dumps(config, default=dict)
        return
    workspaces = config.get("workspaces")
    assert isinstance(workspaces, dict)
    assert workspaces.get(".") == FrozenOrderedDict.of({
        "entry": [],
        "stryker": FrozenOrderedDict.of({
            "config": ["node_modules/.cache/standards/stryker-fallback.json"],
        }),
    })
    standard = (
        STANDARDS
        / "packages/typescript/src/standards_typescript/config/stryker.config.json"
    )
    assert fallback.read_bytes() == standard.read_bytes()


def test_unused_tests_reports_knip_issues_and_names_no_finding_matches(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": "{}\n",
            "exceptions.toml": entry(
                "package.json",
                rule="unused",
                reason="a Rust tool",
            )
            + 'binaries = ["cargo"]\n',
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(
        texts=FrozenOrderedDict.of({
            "knip-tests": KNIP_REPORT,
            "knip-hints": HINTS,
        }),
        statuses=FrozenOrderedDict.of({"knip": 1}),
    )
    verdict = ran(given(tools, node), "unused-tests", FrozenList())
    stale = Finding(
        rule="stale-exception",
        message=(
            "(package.json) unused name `cargo` matches no finding; fix:"
            " remove it from `binaries`"
        ),
        path=PurePosixPath("exceptions.toml"),
    )
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList(*UNUSED_FINDINGS, stale),
    )
    [call] = knip_calls(tools)
    assert "--production" not in call
    assert call.endswith(
        " --config node_modules/.cache/standards/knip-tests.json",
    )
    written = tools / "node_modules/.cache/standards/knip-tests.json"
    config = decode_json(
        written.read_text(encoding="utf-8"),
        schema=dict[str, JsonValue],
    )
    assert config.get("workspaces") == FrozenOrderedDict.of({
        ".": FrozenOrderedDict.of({
            "ignoreBinaries": ["cargo"],
            "ignoreDependencies": [],
        }),
    })
    log = (tools.parent / "logs/unused-tests.log").read_text(encoding="utf-8")
    assert "exceptions.toml (package.json): unused name `cargo`" in log


def test_unused_tests_audits_an_unused_exception_against_both_reports(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": "{}\n",
            "src/a.ts": "",
            "exceptions.toml": entry("src/*.ts", rule="unused"),
        }),
    )
    track(tools / "exceptions.toml")
    node = Node()
    verdict = ran(given(tools, node), "unused-tests", FrozenList())
    assert isinstance(verdict.status, Failed)
    [finding] = verdict.findings
    assert finding.rule == "stale-exception"
    assert "src/*.ts, unused" in finding.message
    tests, production, audit = knip_calls(tools)
    assert tests.endswith("knip-tests.json")
    logs = (tools.parent / "logs").as_posix()
    assert ends(
        production,
        "--no-progress",
        "--production",
        "--no-exit-code",
        "--reporter",
        "json",
        "--output-file",
        f"json={logs}/knip-audit.json",
        "--reporter",
        HINTS_REPORTER,
        "--output-file",
        f"{HINTS_REPORTER}={logs}/knip-audit.hints.json",
        "--config",
        "node_modules/.cache/standards/knip-audit.json",
    )
    assert ends(
        audit,
        "--no-progress",
        "--no-exit-code",
        "--reporter",
        "json",
        "--output-file",
        f"json={logs}/knip-tests-audit.json",
        "--reporter",
        HINTS_REPORTER,
        "--output-file",
        f"{HINTS_REPORTER}={logs}/knip-tests-audit.hints.json",
        "--config",
        "node_modules/.cache/standards/knip-tests-audit.json",
    )
    write(
        tools,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("src/a.ts", rule="unused"),
        }),
    )
    audited = Node(texts=FrozenOrderedDict.of({"knip-audit": KNIP_REPORT}))
    assert ran(given(tools, audited), "unused-tests", FrozenList()) == Verdict(
        status=Passed(),
    )


def test_unused_tests_fails_on_a_name_matching_no_finding_alone(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": "{}\n",
            "exceptions.toml": entry(
                "package.json",
                rule="unused",
                reason="a Rust tool",
            )
            + 'binaries = ["cargo"]\n',
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(texts=FrozenOrderedDict.of({"knip-hints": HINTS}))
    verdict = ran(given(tools, node), "unused-tests", FrozenList())
    assert isinstance(verdict.status, Failed)
    [finding] = verdict.findings
    assert finding.rule == "stale-exception"
    assert "unused name `cargo` matches no finding" in finding.message


def diagnosed(finding: Finding) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "diagnostics": FrozenList(
                FrozenOrderedDict.of({
                    "message": finding.message,
                    "code": finding.rule,
                    "severity": "error",
                    "filename": str(finding.path),
                    "labels": FrozenList(
                        FrozenOrderedDict.of({
                            "span": FrozenOrderedDict.of({
                                "line": 1,
                                "column": 1,
                            }),
                        })
                    ),
                })
            ),
        }),
        default=dict,
    )


def test_lint_reports_the_layer_imports_the_import_config_finds(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": dumps(
                FrozenOrderedDict.of({"workspaces": FrozenList("packages/*")}),
                default=dict,
            ),
            "packages/core/package.json": dumps(
                FrozenOrderedDict.of({
                    "name": "core",
                    "standards": FrozenOrderedDict.of({"layer": "core"}),
                }),
                default=dict,
            ),
            "packages/core/src/a.ts": "",
        }),
    )
    restricted = Finding(
        rule="eslint(no-restricted-imports)",
        message="'node:fs' import is restricted from being used.",
        path=PurePosixPath("packages/core/src/a.ts"),
        line=1,
    )
    imported = diagnosed(restricted)
    node = Node(
        texts=FrozenOrderedDict.of({"oxlint-imports": imported}),
        statuses=FrozenOrderedDict.of({"oxlint-imports": 1}),
    )
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList(restricted),
    )
    main, imports = (call for call in calls(tools) if " --format=json " in call)
    assert main.endswith(" --format=json packages/core/src/a.ts")
    assert imports.endswith(
        " --format=json --no-error-on-unmatched-pattern packages/core/src/a.ts",
    )


def test_lint_passes_an_exception_the_audit_report_finds_a_problem_for(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "src/a.ts": "",
            "exceptions.toml": entry("src/a.ts", rule="lint/eslint/no-bitwise"),
        }),
    )
    track(tools / "exceptions.toml")
    found = Finding(
        rule="eslint(no-bitwise)",
        message="Unexpected use of '&'.",
        path=PurePosixPath("src/a.ts"),
        line=1,
    )
    texts = FrozenOrderedDict.of({
        "files": "src/a.ts\n",
        "oxlint-audit": diagnosed(found),
    })
    node = Node(texts=texts, statuses=FrozenOrderedDict.of({"oxlint-audit": 1}))
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed(),
    )
    crashed = Node(
        texts=texts, statuses=FrozenOrderedDict.of({"oxlint-audit": 2})
    )
    crash = ran(given(tools, crashed), "lint", FrozenList())
    assert isinstance(
        crash.status,
        Failed,
    )


@pytest.mark.parametrize("availability", FrozenList("absent", "present"))
def test_lint_extends_the_project_oxlint_config_when_it_keeps_one(
    tools: Path,
    *,
    availability: Literal["absent", "present"],
) -> None:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "src/a.ts": "",
            **(
                FrozenOrderedDict.of({OXLINT_NAME: OXLINT_CONFIG})
                if availability == "present"
                else EMPTY_MAPPING
            ),
        }),
    )
    assert ran(given(tools), "lint", FrozenList()) == Verdict(status=Passed())
    generated = tools / "node_modules/.cache/standards/oxlint.config.mjs"
    project = (tools / OXLINT_NAME).resolve().as_uri()
    assert (project in generated.read_text(encoding="utf-8")) is (
        availability == "present"
    )


VITEST_REPORT: Final = """{
  "numTotalTests": 3,
  "success": false,
  "testResults": [
    {
      "name": "{root}/src/a.test.ts",
      "status": "failed",
      "message": "",
      "assertionResults": [
        {
          "ancestorTitles": ["greet"],
          "fullName": "greet names the guest",
          "status": "failed",
          "title": "names the guest",
          "failureMessages": [
            "AssertionError: expected 'Hi' to be 'Hello'\\n    at src/a.test.ts:4:3"
          ],
          "location": {"line": 3, "column": 2}
        },
        {
          "fullName": "greet passes",
          "status": "passed",
          "failureMessages": []
        }
      ]
    },
    {
      "name": "{root}/src/b.test.ts",
      "status": "failed",
      "message": "Failed to load url ./missing.ts\\nin src/b.test.ts",
      "assertionResults": []
    },
    {
      "name": "{root}/src/c.test.ts",
      "status": "passed",
      "message": "",
      "assertionResults": [
        {"fullName": "c passes", "status": "passed", "failureMessages": []}
      ]
    }
  ]
}"""
TEST_FINDINGS: Final = FrozenList(
    Finding(
        rule="vitest",
        message="greet names the guest: AssertionError: expected 'Hi' to be 'Hello'",
        path=PurePosixPath("src/a.test.ts"),
        line=3,
    ),
    Finding(
        rule="vitest",
        message="Failed to load url ./missing.ts",
        path=PurePosixPath("src/b.test.ts"),
    ),
)


def mutant(status: str, line: int, **fields: str) -> JsonValue:
    return FrozenOrderedDict.of({
        "id": str(line),
        "mutatorName": "EqualityOperator",
        "status": status,
        "location": FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": line, "column": 1}),
            "end": FrozenOrderedDict.of({"line": line, "column": 9}),
        }),
        **fields,
    })


def stryker_report(
    files: OrderedMapping[str, OrderedSequence[JsonValue]],
) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "schemaVersion": "2",
            "thresholds": FrozenOrderedDict.of({"high": 100, "low": 100}),
            "files": FrozenOrderedDict.of({
                path: FrozenOrderedDict.of({
                    "language": "typescript",
                    "source": "",
                    "mutants": mutants,
                })
                for path, mutants in files.items()
            }),
        }),
        default=dict,
    )


@pytest.fixture
def npx(tools: Path) -> Path:
    write(
        tools,
        files=FrozenOrderedDict.of({
            "package.json": "{}\n",
            "node_modules/vitest/package.json": "{}\n",
            "node_modules/@stryker-mutator/core/package.json": "{}\n",
            "src/a.ts": web_fixture("test_typescript_language/npx-a.ts"),
        }),
    )
    return tools


def npx_calls(project: Path) -> Iterator[str]:
    return (
        call.removeprefix("npx ")
        for call in calls(project)
        if call.startswith("npx ")
    )


def test_vitest_reports_each_files_duration_from_its_own_timestamps(
    npx: Path,
) -> None:
    report = dumps(
        FrozenOrderedDict.of({
            "testResults": FrozenList.of(
                FrozenOrderedDict.of({
                    "name": str(npx / file),
                    "startTime": 1500,
                    "endTime": end,
                    "status": "passed",
                    "assertionResults": FrozenList[str](),
                })
                for file, end in (
                    ("a.test.ts", 301500),
                    ("b.test.ts", 301501),
                    ("b.test.ts", 3000),
                    ("missing.test.ts", None),
                    ("invalid.test.ts", 0),
                )
            ),
        }),
        default=dict,
    )
    node = Node(texts=FrozenOrderedDict.of({"vitest": report}))
    verdict = ran(given(npx, node), "test", FrozenList())
    assert verdict.duration_by_scope == FrozenOrderedDict.of({
        "a.test.ts": 300,
        "b.test.ts": 301,
    })


def test_the_tests_report_the_failures_in_vitest_json(npx: Path) -> None:
    check = "test"
    root = npx.resolve().as_posix()
    reported = VITEST_REPORT.replace("{root}", root)
    node = Node(
        texts=FrozenOrderedDict.of({"vitest": reported}),
        statuses=FrozenOrderedDict.of({"vitest": 1}),
    )
    verdict = ran(given(npx, node), check, FrozenList())
    assert verdict == Verdict(status=Failed(), findings=TEST_FINDINGS)
    report = (npx.parent / f"logs/{check}.json").as_posix()
    assert FrozenList.of(npx_calls(npx)) == (
        (
            "--no-install vitest run"
            " --config=node_modules/.cache/standards/vitest.config.ts"
            " --mode full --reporter=verbose --reporter=json"
            f" --outputFile.json={report} --includeTaskLocation"
            " --maxWorkers=1"
        ),
    )
    for name in ("vitest.config.ts", "vitest.setup.ts"):
        copied = npx / "node_modules/.cache/standards" / name
        standard = (
            STANDARDS
            / "packages/typescript/src/standards_typescript/config"
            / name
        )
        assert copied.read_bytes() == standard.read_bytes()
    log = (npx.parent / f"logs/{check}.log").read_text(encoding="utf-8")
    assert "vitest printed" in log
    empty = Node(texts=FrozenOrderedDict.of({"vitest": '{"testResults": []}'}))
    assert ran(given(npx, empty), check, FrozenList()) == Verdict(
        status=Passed(),
    )
    reporting = given(
        npx, Node(texts=FrozenOrderedDict.of({"vitest": reported}))
    )
    _ = ran(
        reporting,
        check,
        FrozenList(),
    )
    crashed = Node(statuses=FrozenOrderedDict.of({"vitest": 1}))
    assert ran(given(npx, crashed), check, FrozenList()) == Verdict(
        status=Failed(),
    )


@pytest.mark.parametrize(
    "kept",
    FrozenList("vitest.config.mts", "vite.config.ts"),
)
def test_the_tests_run_on_a_vitest_config_the_project_keeps(
    npx: Path,
    kept: str,
) -> None:
    write(
        npx,
        files=FrozenOrderedDict.of({
            kept: web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-stryker-config.ts"
            )
        }),
    )
    node = Node()
    assert ran(given(npx, node), "test", FrozenList()) == Verdict(
        status=Passed(),
    )
    [call] = npx_calls(npx)
    assert "--config" not in call
    assert not (npx / "node_modules/.cache/standards").exists()


def every_file(_: Checking) -> Callable[[PurePosixPath], bool]:
    return any_path


def any_path(_: PurePosixPath) -> bool:
    return True


def no_projection(_: str) -> None:
    return None


def vitest_key(project: Path, *, test: str) -> str:
    declared = named(given(project), "test")
    library = raised(opened(project, root=project) > runtime.run(core_limit=1))
    assert isinstance(library, Opened)
    at = parse_path(test)
    assert isinstance(at, RepoPath)
    file = library.keys.tree.file(at)
    assert isinstance(file, File)
    chosen = check_of(
        Checking(
            check="typescript test",
            units=declared.units,
            checkers=declared.checkers,
            standards_source=ExternalStandards(),
            version="1",
            shipped=Shipped(
                paths=FrozenList.of(Path(path) for path in declared.shipped),
                home=STANDARDS,
                root=project,
            ),
        ),
        reach=Recorded(),
        growing=Growing(
            keys=library.keys,
            part=library.part,
            root=project,
            otherwise=every_file,
            by=no_projection,
        ),
    )
    assert not isinstance(chosen, Unknown)
    unit = Unit(check=chosen, subject=NamedTest(file=file, name=""))
    [key] = library.keys.analysis.static_unit_keys((unit,)).values()
    assert isinstance(key, str)
    return key


def mutation_keys(project: Path) -> OrderedMapping[str, str]:
    return check_keys(project, selection=Selection(mode="mutate"))


def check_keys(
    project: Path,
    *,
    selection: Selection,
) -> OrderedMapping[str, str]:
    tracked(project)
    started = Run(
        package=LANGUAGE,
        selection=selection,
        project=project,
        home=STANDARDS,
        pins=PINS,
        logs=project.parent / "logs",
        tools=NO_TOOLS,
        environment=FrozenOrderedDict(),
        languages=FrozenOrderedDict((LANGUAGE.language, LANGUAGE.files)),
    )
    workspace = amend(host(project.parent), to(Host, profile=None))
    found = completed(prepared(started, host=workspace))
    session = amend(found.session, to(Session, installed_standards="fixture"))
    starting = initial(session, project=found.project, errors=FrozenList())
    current = raised(starting > runtime.run(core_limit=1))
    assert not current.errors
    assert current.library is not None
    if selection.mode == "mutate":
        planning = aggregate_mutations(
            session, project=found.project, library=current.library
        )
        planned = raised(planning > runtime.run(core_limit=1))
        assert not planned.unknown
        assert planned.plan == current.plan
    assert current.plan is not None
    [scopes] = current.plan.checks.values()
    return FrozenOrderedDict.of_pairs(
        (str(scope.scope), str(scope.fingerprint)) for scope in scopes
    )


def test_format_rechecks_a_changed_rule_even_when_every_script_has_a_pass(
    root: Path,
) -> None:
    selection = Selection(checks=FrozenList("format"))
    source = "src/a.ts"
    rule = "rules/nested-effect-run.yml"
    lock = "package-lock.json"
    write(
        root,
        files=FrozenOrderedDict.of({
            source: web_fixture("test_typescript_language/npx-a.ts"),
            rule: 'id: "nested-effect-run"\n',
            lock: "{}\n",
        }),
    )
    before = check_keys(root, selection=selection)
    assert before.get(source)
    assert before.get(rule)
    assert lock not in before
    write(root, files=FrozenOrderedDict((rule, "id: nested-effect-run\n")))
    after = check_keys(root, selection=selection)
    assert before.get(rule) != after.get(rule)
    assert before.get(source) == after.get(source)


def mutation_project(project: Path, *, test: str) -> None:
    write(
        project,
        files=FrozenOrderedDict.of({
            "tsconfig.json": '{"include":["**/*.ts"]}',
            "src/b.ts": web_fixture("test_typescript_language/npx-a.ts"),
            "src/a.test.ts": web_fixture(test),
            "src/b.test.ts": web_fixture("mutation-keys/b.test.ts"),
            "bridge.ts": web_fixture("mutation-keys/bridge.ts"),
        }),
    )


@pytest.mark.parametrize(
    "test", FrozenList("mutation-keys/a.test.ts", "mutation-keys/via.test.ts")
)
def test_mutation_follows_the_importing_test_through_helpers(
    npx: Path,
    test: str,
) -> None:
    mutation_project(npx, test=test)
    before = mutation_keys(npx)
    alpha = "src/a.ts::a"
    beta = "src/b.ts::a"
    assert before.get(alpha)
    assert before.get(beta)
    source = web_fixture(test)
    write(
        npx,
        files=FrozenOrderedDict((
            "src/a.test.ts",
            source.replace("a(1)", "a(2)"),
        )),
    )
    changed = mutation_keys(npx)
    assert before.get(alpha) != changed.get(alpha)
    assert before.get(beta) == changed.get(beta)
    (npx / "src/a.test.ts").unlink()
    removed = mutation_keys(npx)
    assert changed.get(alpha) != removed.get(alpha)
    assert before.get(beta) == removed.get(beta)
    write(npx, files=FrozenOrderedDict(("src/a.test.ts", source)))
    assert mutation_keys(npx) == before


def test_vitest_and_mutation_share_setup_imports(npx: Path) -> None:
    mutation_project(npx, test="mutation-keys/a.test.ts")
    write(
        npx,
        files=FrozenOrderedDict.of({
            "vitest.config.ts": web_fixture("test_vitest_setup/direct-path.ts"),
            "tests/recording.ts": web_fixture("mutation-keys/setup.ts"),
            "seed.ts": web_fixture("test_typescript_language/npx-a.ts"),
        }),
    )
    before = mutation_keys(npx)
    test = vitest_key(npx, test="src/a.test.ts")
    write(
        npx,
        files=FrozenOrderedDict((
            "seed.ts",
            web_fixture("test_typescript_language/npx-a.ts").replace(
                "=== 1", "=== 2"
            ),
        )),
    )
    changed = mutation_keys(npx)
    assert len(before) == 2
    assert changed.keys() == before.keys()
    assert all(changed.get(key) != value for key, value in before.items())
    assert vitest_key(npx, test="src/a.test.ts") != test


def test_vitest_rekeys_for_the_part_config_only(npx: Path) -> None:
    test = "src/value.test.ts"
    config = "vitest.config.ts"
    write(
        npx,
        files=FrozenOrderedDict((
            test,
            web_fixture(
                "test_typescript_language/vitest-rekeys-for-the-part-config-only.ts"
            ),
        )),
    )
    tracked(npx)
    before = vitest_key(npx, test=test)
    write(
        npx,
        files=FrozenOrderedDict((
            f"src/{config}",
            web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-stryker-config.ts"
            ),
        )),
    )
    tracked(npx)
    assert vitest_key(npx, test=test) == before

    write(
        npx,
        files=FrozenOrderedDict((
            config,
            web_fixture(
                "test_typescript_language/mutation-is-a-check-for-each-script-the-stryker-config-mutates-stryker-config.ts"
            ),
        )),
    )
    tracked(npx)
    assert vitest_key(npx, test=test) != before

    (npx / config).unlink()
    tracked(npx)
    assert vitest_key(npx, test=test) == before


def test_vitest_rekeys_when_a_sibling_workspace_declares_fast_check(
    npx: Path,
) -> None:
    test = "packages/a/src/value.test.ts"
    sibling = "packages/b/package.json"
    write(
        npx,
        files=FrozenOrderedDict.of({
            "package.json": '{"name": "root", "workspaces": ["packages/*"]}\n',
            "packages/a/package.json": '{"name": "a"}\n',
            sibling: '{"name": "b"}\n',
            test: web_fixture(
                "test_typescript_language/vitest-rekeys-for-the-part-config-only.ts"
            ),
        }),
    )
    tracked(npx)
    before = vitest_key(npx, test=test)

    write(
        npx,
        files=FrozenOrderedDict.of({
            sibling: '{"name": "b", "devDependencies": {"fast-check": "4.11.0"}}\n',
        }),
    )
    tracked(npx)
    assert vitest_key(npx, test=test) != before


def test_vitest_emits_the_same_profile_for_each_participating_workspace(
    npx: Path,
) -> None:
    first = "packages/a"
    second = "packages/b"
    declaration = '"devDependencies": {"fast-check": "4.11.0"}'
    write(
        npx,
        files=FrozenOrderedDict.of({
            "package.json": '{"name": "root", "workspaces": ["packages/*"]}\n',
            f"{first}/package.json": f'{{"name": "a", {declaration}}}\n',
            f"{second}/package.json": f'{{"name": "b", {declaration}}}\n',
        }),
    )
    tracked(npx)

    assert ran(given(npx), "test", FrozenList()) == Verdict(status=Passed())
    cache = "node_modules/.cache/standards"
    setup = "vitest.fast-check.setup.ts"
    config = (npx / cache / "vitest.fast-check.config.ts").read_text()
    standard = (
        STANDARDS
        / "packages/typescript/src/standards_typescript/config"
        / setup
    ).read_bytes()
    for workspace in (first, second):
        emitted = npx / workspace / cache / setup
        assert emitted.as_posix() in config
        assert emitted.read_bytes() == standard


def test_the_tests_fail_naming_a_vitest_report_they_cannot_read(
    npx: Path,
) -> None:
    node = Node(
        texts=FrozenOrderedDict.of({"vitest": '{"testResults": 3}'}),
        statuses=FrozenOrderedDict.of({"vitest": 1}),
    )
    verdict = ran(given(npx, node), "test", FrozenList())
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings
    log = (npx.parent / "logs/test.log").read_text(encoding="utf-8")
    assert "test: " in log
    crashed = Node(statuses=FrozenOrderedDict.of({"vitest": 1}))
    assert ran(given(npx, crashed), "test", FrozenList()) == Verdict(
        status=Failed(),
    )


def test_mutation_is_declared_skipped_without_a_package_manifest(
    npx: Path,
) -> None:
    (npx / "package.json").unlink()
    node = Node()
    assert named(given(npx, node), "mutation").run == NO_MANIFEST
    assert isinstance(NO_MANIFEST.status, Skipped)
    assert NO_MANIFEST.status.reason.fix is None
    assert next(npx_calls(npx), None) is None


def test_tests_and_mutation_skip_naming_the_fix_without_their_tools(
    npx: Path,
) -> None:
    removed = npx / "node_modules"
    for path in sorted(removed.rglob("*"), reverse=True):
        _ = path.unlink() if path.is_file() else path.rmdir()
    expected = FrozenOrderedDict.of({"test": NO_VITEST, "mutation": NO_STRYKER})
    node = Node()
    for check, skipped in expected.items():
        assert ran(given(npx, node), check, FrozenList()) == skipped
        assert isinstance(skipped.status, Skipped)
        assert_names_the_fix(
            f"{skipped.status.reason.text}; fix: {skipped.status.reason.fix}",
        )
    assert next(npx_calls(npx), None) is None
    write(
        npx,
        files=FrozenOrderedDict.of({
            "node_modules/vitest/package.json": "{}\n",
            "node_modules/@stryker-mutator/core/package.json": "{}\n",
        }),
    )
    for missing in expected:
        verdict = ran(nowhere(npx), missing, FrozenList())
        assert verdict == NO_NODE


def generated_config(project: Path, name: str) -> str:
    written = project / "node_modules/.cache/standards" / name
    return written.read_text(encoding="utf-8")


def test_mutation_logs_the_counts_and_survivors_and_passes(npx: Path) -> None:
    root = npx.resolve().as_posix()
    reported = stryker_report(
        FrozenOrderedDict.of({
            f"{root}/src/a.ts": FrozenList(
                mutant("Survived", 1, replacement="b !== 1"),
                mutant("NoCoverage", 2),
                mutant("Killed", 3),
            ),
            "src/b.ts": FrozenList(mutant("Killed", 1)),
        }),
    )
    node = Node(texts=FrozenOrderedDict.of({"stryker": reported}))
    assert mutation_ran(given(npx, node), (A, B)) == Verdict(
        status=Passed(),
        survivors=FrozenOrderedDict.of({A.scope: 1, B.scope: 0}),
    )
    report = (npx.parent / "logs/stryker.json").as_posix()
    [call] = npx_calls(npx)
    assert call == (
        "--no-install stryker run node_modules/.cache/standards/stryker.config.mjs"
        " --concurrency 1"
    )
    config = generated_config(npx, "stryker.config.mjs")
    standard = (
        STANDARDS
        / "packages/typescript/src/standards_typescript/config/stryker.config.json"
    ).as_uri()
    assert (
        web_fixture(
            "test_typescript_language/mutation-logs-the-counts-and-survivors-and-passes-template.ts"
        ).replace("__VALUE__", standard)
        in config
    )
    assert 'mutate: [...["src/a.ts:1-4", "src/b.ts:1-1"], ...[]]' in config
    assert 'configFile: "node_modules/.cache/standards/vitest.config.ts"' in (
        config
    )
    assert f'jsonReporter: {{ fileName: "{report}" }}' in config
    assert '"StringLiteral"' in config
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "stryker printed" in log
    assert "src/a.ts::a: 1 killed, 1 survived, 1 untested" in log
    assert "src/b.ts::b: 1 killed, 0 survived, 0 untested" in log
    assert (
        "src/a.ts::a: EqualityOperator mutant survived: b !== 1 (line 1)" in log
    )


@pytest.mark.parametrize("incomplete", FrozenList("Timeout", "Unexpected"))
def test_mutation_keeps_incomplete_functions_retryable(
    npx: Path,
    incomplete: str,
) -> None:
    reported = stryker_report(
        FrozenOrderedDict.of({
            A.path.as_posix(): FrozenList(
                mutant("Survived", 1), mutant(incomplete, 4)
            ),
            B.path.as_posix(): FrozenList(mutant("Killed", 1)),
        }),
    )
    node = Node(texts=FrozenOrderedDict.of({"stryker": reported}))
    verdict = mutation_ran(given(npx, node), (A, B))
    assert verdict.status == Passed()
    assert FrozenList.of(verdict.unrun) == (A.scope,)
    assert verdict.survivors == FrozenOrderedDict.of({B.scope: 0})
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "src/a.ts::a: 0 killed, 1 survived, 0 untested" in log


def test_a_mutant_counts_for_the_innermost_function_that_holds_it(
    npx: Path,
) -> None:
    outer = definition(PurePosixPath("src/a.ts"), "outer", lines=(1, 9))
    inner = definition(PurePosixPath("src/a.ts"), "inner", lines=(3, 5))
    reported = stryker_report(
        FrozenOrderedDict.of({
            "src/a.ts": FrozenList(
                mutant("Survived", 4), mutant("Killed", 7), mutant("Killed", 12)
            ),
        }),
    )
    node = Node(texts=FrozenOrderedDict.of({"stryker": reported}))
    result = mutation_ran(given(npx, node), (outer, inner))
    assert isinstance(
        result.status,
        Passed,
    )
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "src/a.ts::outer: 1 killed, 0 survived, 0 untested" in log
    assert "src/a.ts::inner: 0 killed, 1 survived, 0 untested" in log
    assert mutation_ran(given(npx, node), ()) == Verdict(status=Passed())


@pytest.mark.parametrize(
    "kept",
    FrozenList("stryker.conf.json", ".stryker.config.mjs"),
)
def test_mutation_wraps_the_stryker_config_the_project_keeps(
    npx: Path,
    kept: str,
) -> None:
    write(npx, files=FrozenOrderedDict.of({kept: '{"testRunner": "vitest"}\n'}))
    node = Node(
        texts=FrozenOrderedDict.of({
            "stryker": stryker_report(FrozenOrderedDict())
        }),
    )
    assert mutation_ran(given(npx, node), (A,)) == Verdict(
        status=Passed(),
        survivors=FrozenOrderedDict.of({A.scope: 0}),
    )
    config = generated_config(npx, "stryker.config.mjs")
    assert (
        web_fixture(
            "test_typescript_language/mutation-wraps-the-stryker-config-the-project-keeps-template.ts"
        ).replace("__VALUE__", (npx / kept).resolve().as_uri())
        in config
    )
    assert ("configFile" in config) is kept.endswith(".json")


def test_mutation_accepts_a_function_without_a_test_import(npx: Path) -> None:
    assert mutation_ran(given(npx, Node()), (A,)) == Verdict(status=Passed())
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "src/a.ts::a: no test imports it" in log


@pytest.mark.parametrize(
    ("status", "reported"),
    FrozenList(
        (1, ""),
        (1, stryker_report(FrozenOrderedDict())),
        (2, stryker_report(FrozenOrderedDict())),
    ),
)
def test_mutation_fails_when_stryker_fails(
    npx: Path,
    status: int,
    reported: str,
) -> None:
    node = Node(
        texts=FrozenOrderedDict.of({"stryker": reported}),
        statuses=FrozenOrderedDict.of({"stryker": status}),
    )
    failed = mutation_ran(given(npx, node), (A,))
    assert isinstance(failed.status, Failed)
    calls = FrozenList.of(npx_calls(npx))
    assert len(calls) == 1
    malformed = Node(texts=FrozenOrderedDict.of({"stryker": "not json"}))
    verdict = mutation_ran(given(npx, malformed), (A,))
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings


def test_rule_scans_tsx_files_with_tsx_twins_of_the_rules(tools: Path) -> None:
    write(
        tools, files=FrozenOrderedDict.of({"src/a.ts": "", "src/view.tsx": ""})
    )
    node = Node()
    context = given(tools, node)
    assert ran(context, "rules", FrozenList()) == Verdict(status=Passed())
    scripts, tsx = calls(tools)
    standard = (
        STANDARDS / "packages/typescript/src/standards_typescript/config/rules"
    )
    twins = context.logs / "rules-tsx"
    assert f"--config {(standard / 'sgconfig.yml').as_posix()} " in scripts
    assert scripts.endswith("-- src/a.ts src/view.tsx")
    assert f"--config {(twins / 'sgconfig.yml').as_posix()} " in tsx
    assert tsx.endswith("-- src/view.tsx")
    rule = (twins / "rules/schema-any.yml").read_text(encoding="utf-8")
    assert "\nlanguage: tsx\n" in rule


EXAMPLES_PATH: Final = PurePosixPath(
    ".agents/skills/standards-typescript/examples.md"
)


def shaping(invocation: Invocation) -> Finished:
    asked = f"--stdin-filepath={EXAMPLES_PATH}" in invocation.argv
    assert isinstance(invocation.streams, SeparateStreams)
    told = (invocation.streams.stdin or b"").replace(b"\t", b"  ")
    return Finished(status=0 if asked else 2, stdout=told)


def test_skill_examples_take_the_shape_oxfmt_gives_them(tools: Path) -> None:
    given = nowhere(tools, shells.faked(shaping))
    shaped = (
        formatted_text(
            given,
            path=EXAMPLES_PATH,
            text="```ts\n\tx;\n```\n",
        )
        > runtime.run
    )
    assert shaped == Ok("```ts\n  x;\n```\n")


def test_skill_examples_wait_for_node(root: Path) -> None:
    given = nowhere(root, shells.faked(shaping, "node"))
    shaped = (
        formatted_text(given, path=EXAMPLES_PATH, text="x;\n") > runtime.run
    )
    assert shaped == Err(
        Malformed(message="node not installed; fix: install Node"),
    )


def test_partial_vitest_records_keep_defaults_and_require_external_keys() -> (
    None
):
    text = """{
        "tool": 4,
        "testResults": [{
            "name": "src/example.test.ts",
            "status": "failed",
            "ignored": 9,
            "assertionResults": [{
                "fullName": "fails without a message",
                "status": "failed",
                "other": 7,
                "location": {"line": 4, "column": 1}
            }]
        }]
    }"""
    root = PurePosixPath("project")
    match vitest_verdict(text, root=root, status=1):
        case Ok(verdict):
            [found] = verdict.findings
            assert found.message == "fails without a message"
            assert found.line == 4
        case _:
            pytest.fail("the report omitted an optional message")
    for malformed in (
        text.replace("fullName", "full_name"),
        text.replace('"fails without a message"', "false"),
        text.replace('"line": 4', '"line": "no"'),
    ):
        failed = vitest_verdict(malformed, root=root, status=1)
        assert isinstance(failed, Err)
        assert "testResults" in failed.error.message
        assert "assertionResults" in failed.error.message
