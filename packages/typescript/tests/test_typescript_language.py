import re
from dataclasses import field, replace
from fnmatch import fnmatchcase
from functools import partial
from itertools import pairwise
from json import dumps
from pathlib import Path, PurePosixPath
from re import fullmatch, search
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Failed, Finding, Passed, Skipped, Verdict
from checks.plan.declaration import (
    NO_TOOLS,
    Context,
    Definition,
    Finished,
    Invocation,
    Tools,
)
from checks.runtime.package import languages
from standards_testkit import shells, verdicts
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, STANDARDS, decode_json, entry, ok
from standards_testkit.runner import appended
from standards_testkit.shells import CALLS, calls, context
from standards_testkit.worktrees import repository, track, write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import Err, Ok
from std.schema import JsonValue, Malformed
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
)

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
WORKSPACE: Final = FrozenOrderedDict({
    "package.json": dumps(
        FrozenOrderedDict({
            "name": "root",
            "workspaces": FrozenList(("packages/*",)),
        }),
        default=dict,
    ),
    "packages/a/package.json": dumps(
        FrozenOrderedDict({"name": "a"}), default=dict
    ),
    "packages/a/src/x.ts": "export const x = 1;\n",
    "src/y.ts": "export const y = 1;\n",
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
    FrozenOrderedDict({
        "diagnostics": FrozenList((
            FrozenOrderedDict({
                "message": "Unexpected use of '&'.",
                "code": "eslint(no-bitwise)",
                "severity": "error",
                "filename": "./src/masked.ts",
                "labels": FrozenList((
                    FrozenOrderedDict({
                        "span": FrozenOrderedDict({
                            "offset": 9,
                            "length": 1,
                            "line": 2,
                            "column": 7,
                        })
                    }),
                )),
            }),
            FrozenOrderedDict({
                "message": "Parse error",
                "severity": "warning",
                "filename": "src/broken.ts",
            }),
        ))
    }),
    default=dict,
)
NO_ISSUES: Final = '{"issues": []}'
KNIP_REPORT: Final = dumps(
    FrozenOrderedDict({
        "issues": FrozenList((
            FrozenOrderedDict({
                "file": "src/a.ts",
                "owners": FrozenList((FrozenOrderedDict({"name": "@team"}),)),
                "files": FrozenList(),
                "exports": FrozenList((
                    FrozenOrderedDict({
                        "name": "lower",
                        "line": 3,
                        "col": 14,
                        "pos": 60,
                    }),
                    FrozenOrderedDict({
                        "name": "Shape",
                        "namespace": "shapes",
                        "line": 5,
                    }),
                )),
                "duplicates": FrozenList((
                    FrozenList((
                        FrozenOrderedDict({"name": "a", "line": 1}),
                        FrozenOrderedDict({"name": "b"}),
                    )),
                )),
            }),
            FrozenOrderedDict({
                "file": "package.json",
                "binaries": FrozenList((
                    FrozenOrderedDict({"name": "wasm-pack"}),
                )),
            }),
            FrozenOrderedDict({
                "file": "./src/dead.ts",
                "files": FrozenList((
                    FrozenOrderedDict({"name": "src/dead.ts"}),
                )),
            }),
        ))
    }),
    default=dict,
)
UNUSED_FINDINGS: Final = FrozenList((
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
))
HINTS_REPORTER: Final = (
    STANDARDS / "packages/typescript/config/knip-hints.config.mjs"
).as_posix()
HINTS: Final = dumps(
    FrozenList((
        FrozenOrderedDict({
            "type": "ignoreBinaries",
            "identifier": "cargo",
            "workspace": ".",
        }),
    )),
    default=dict,
)

OXLINT_NAME: Final = "oxlint.config.ts"
OXLINT_CONFIG: Final = (
    'import standard from "#standards/oxlint";\nexport default standard;\n'
)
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
DEFAULTS: Final = FrozenOrderedDict({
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
KNIP_CONFIGS: Final = FrozenOrderedDict({
    "knip.json": "knip",
    "knip-tests.json": "knip-tests",
})
STRYKER_REPORT: Final = re.compile(r'jsonReporter: \{ fileName: "([^"]*)"')


def after(argv: Sequence[str], flag: str) -> FrozenList[str]:
    return FrozenList(value for given, value in pairwise(argv) if given == flag)


@final
@record
class Node:
    texts: Mapping[str, str] = field(
        default_factory=FrozenOrderedDict[str, str]
    )
    statuses: Mapping[str, int] = field(
        default_factory=FrozenOrderedDict[str, int]
    )

    def text(self, key: str) -> str:
        return self.texts.get(key, DEFAULTS.get(key, ""))

    def said(self, key: str, printed: str | None = None) -> Finished:
        told = printed if printed is not None else self.text(key)
        return Finished(status=self.statuses.get(key, 0), stdout=told.encode())

    def wrote(self, path: str, key: str) -> None:
        if text := self.text(key):
            _ = Path(path).write_text(text, encoding="utf-8")

    def knip(self, argv: Sequence[str]) -> Finished:
        (_, _, report), (_, _, hints) = (
            output.partition("=") for output in after(argv, "--output-file")
        )
        (config,) = after(argv, "--config")
        self.wrote(report, KNIP_CONFIGS.get(Path(config).name, "knip-audit"))
        self.wrote(hints, "knip-hints")
        return self.said("knip", self.text("knip-text"))

    def npx(self, cwd: str, argv: Sequence[str]) -> Finished:
        if "vitest" in argv:
            (report,) = (
                given.removeprefix("--outputFile.json=")
                for given in argv
                if given.startswith("--outputFile.json=")
            )
            self.wrote(report, "vitest")
            return self.said("vitest", "vitest printed\n")
        (config,) = after(argv, "run")
        text = Path(cwd, config).read_text(encoding="utf-8")
        report = next(STRYKER_REPORT.finditer(text)).group(1)
        if "audit" in config:
            self.wrote(report, "stryker-audit")
            self.wrote(f"{report}.files.json", "stryker-scope")
            return self.said("stryker-audit", "stryker audited\n")
        self.wrote(report, "stryker")
        return self.said("stryker", "stryker printed\n")

    def run(self, folder: Path, invocation: Invocation) -> Finished:
        program, *argv = invocation.argv
        appended(f"{' '.join(invocation.argv)}\n", path=folder / CALLS)
        joined = " ".join(argv)
        if program == "npx":
            return self.npx(invocation.cwd, argv)
        if "knip.js" in joined:
            return self.knip(argv)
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
        environment=FrozenOrderedDict({"XDG_CACHE_HOME": cache}),
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return repository(tmp_path)


@pytest.fixture
def tools(root: Path) -> Path:
    tools_folder(given(root)).mkdir(parents=True)
    return root


def named(context: Context, name: str) -> Check:
    return next(found for found in checks(context) if found.name == name)


def ran(context: Context, check: str, selected: Sequence[str]) -> Verdict:
    return verdicts.ran(
        named(context, check),
        given=context,
        selected=selected,
        definitions=(A,),
    )


def definition(path: str, name: str, *, lines: tuple[int, int]) -> Definition:
    first, last = lines
    return Definition(
        scope=f"{path}::{name}",
        path=path,
        name=FrozenList((name,)),
        first=first,
        last=last,
    )


A: Final = definition("src/a.ts", "a", lines=(1, 4))
B: Final = definition("src/b.ts", "b", lines=(1, 1))


def mutation_ran(
    context: Context, definitions: Sequence[Definition]
) -> Verdict:
    sources = ok(mutable(context))
    return mutated(context, sources=sources, definitions=definitions)


def test_the_typescript_language_is_declared() -> None:
    loaded = languages().get("typescript")
    assert loaded is not None
    assert ok(loaded()) is LANGUAGE
    assert LANGUAGE.language == "typescript"


def test_the_language_declares_its_checks_in_order(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict({
            "tsconfig.json": "{}\n",
            "package.json": "{}\n",
            "src/a.ts": "",
        }),
    )
    declared = checks(context(root))
    assert FrozenList(found.name for found in declared) == ORDER
    tools = FrozenOrderedDict({
        found.name: found.tools for found in declared if found.tools
    })
    assert tools == FrozenOrderedDict({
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
    names = FrozenList(found.name for found in checks(context(root)))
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
    assert FrozenList(scoped) == (".", "packages/a")
    write(root, files=FrozenOrderedDict({".oxfmtrc.json": "{}\n"}))
    assert not LANGUAGE.packages(context(root))


def test_mutation_is_a_check_for_each_script_the_stryker_config_mutates(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict({
            **WORKSPACE,
            "packages/a/src/x.test.ts": 'import "./x.ts";\n',
            "main.ts": "export {};\n",
        }),
    )
    declared = ok(mutable(context(root)))
    assert declared == ("packages/a/src/x.ts", "src/y.ts")
    write(
        root,
        files=FrozenOrderedDict({"stryker.config.mjs": "export default {};\n"}),
    )
    assert ok(mutable(context(root))) == declared
    write(
        root,
        files=FrozenOrderedDict({
            "stryker.config.json": '{"mutate": ["src/**/*.ts"]}\n'
        }),
    )
    assert ok(mutable(context(root))) == ("src/y.ts",)
    write(
        root,
        files=FrozenOrderedDict({
            "stryker.config.json": '{"mutate": ["lib/**"]}\n'
        }),
    )
    assert named(context(root), "mutation").run == NO_SCRIPTS


def test_format_checks_the_selected_packages_with_the_standard_config(
    tools: Path,
) -> None:
    write(tools, files=WORKSPACE)
    node = Node(
        texts=FrozenOrderedDict({"oxfmt": UNFORMATTED}),
        statuses=FrozenOrderedDict({"oxfmt": 1}),
    )
    verdict = ran(given(tools, node), "format", FrozenList(("packages/a",)))
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert (finding.rule, finding.path) == (
        "oxfmt",
        PurePosixPath("packages/a/src/x.ts"),
    )
    (call,) = calls(tools)
    standard = (
        STANDARDS / "packages/typescript/config/.oxfmtrc.json"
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
        tools, files=FrozenOrderedDict({**WORKSPACE, ".oxfmtrc.jsonc": "{}\n"})
    )
    node = Node()
    assert ran(given(tools, node), "format", FrozenList()) == Verdict(
        status=Passed()
    )
    (call,) = calls(tools)
    assert "--config=" not in call
    assert "src/y.ts" in call.split()


def test_the_format_fix_runs_oxfmt_as_the_check_with_write(tools: Path) -> None:
    write(tools, files=WORKSPACE)
    found = given(tools, Node())
    assert ran(found, "format", FrozenList()) == Verdict(status=Passed())
    declared = named(found, "format")
    fixed = verdicts.ran(replace(declared, run=declared.fix), given=found)
    assert fixed == Verdict(status=Passed())
    checked, written = calls(tools)
    assert written == checked.replace(" --list-different ", " --write ")
    failing = given(
        tools,
        Node(
            texts=FrozenOrderedDict({"oxfmt": "broken\n"}),
            statuses=FrozenOrderedDict({"oxfmt": 2}),
        ),
    )
    failed = verdicts.ran(replace(declared, run=declared.fix), given=failing)
    assert failed == Verdict(status=Failed())


def test_format_passes_without_files_and_skips_without_node(
    tools: Path,
) -> None:
    node = Node()
    assert ran(given(tools, node), "format", FrozenList()) == Verdict(
        status=Passed()
    )
    assert not calls(tools)
    write(tools, files=FrozenOrderedDict({"a.ts": ""}))
    assert ran(nowhere(tools), "format", FrozenList()) == NO_NODE


def test_types_reports_the_errors_effect_tsgo_found(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict({"tsconfig.json": "{}\n", "src/y.ts": ""}),
    )
    node = Node(
        texts=FrozenOrderedDict({"tsgo": COMPILED}),
        statuses=FrozenOrderedDict({"tsgo": 2}),
    )
    verdict = ran(given(tools, node), "types", FrozenList())
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList((
            Finding(
                rule="TS2322",
                message="Type 'string' is not assignable to type 'number'.",
                path=PurePosixPath("src/y.ts"),
                line=1,
            ),
            Finding(rule="TS5083", message="Cannot read file 'missing.json'."),
        )),
    )
    (call,) = calls(tools)
    config = tools.parent / "logs/tsconfig.json"
    assert call.endswith(f" tsc@{PINS.TYPESCRIPT} -p {config.as_posix()}")
    real = tools.resolve().as_posix()
    merged = config.read_text(encoding="utf-8")
    assert decode_json(
        merged, schema=dict[str, JsonValue]
    ) == FrozenOrderedDict({
        "extends": [
            f"{real}/tsconfig.json",
            (
                STANDARDS / "packages/typescript/config/tsconfig.base.json"
            ).as_posix(),
        ],
        "compilerOptions": FrozenOrderedDict({
            "typeRoots": [f"{real}/node_modules/@types"]
        }),
    })
    assert ran(given(tools), "types", FrozenList()) == Verdict(status=Passed())


def test_each_check_that_needs_node_is_skipped_with_a_fix_without_it(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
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
        f"{NO_NODE.status.reason.text}; fix: {NO_NODE.status.reason.fix}"
    )


def test_exceptions_read_the_oxlint_configs_a_project_config_resolves_to(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"oxlint.config.ts": OXLINT_CONFIG}))
    node = Node(
        texts=FrozenOrderedDict({"printed": "oxlint said no\n"}),
        statuses=FrozenOrderedDict({"printed": 1}),
    )
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert verdict == Verdict(status=Failed())
    (printed,) = calls(tools)
    found = search(r" (\S+) (\S+) --config=\1 --print-config$", printed)
    assert found is not None
    virtual, generated = found.groups()
    assert virtual.startswith(f"{tools.resolve().as_posix()}/.standards-run.")
    inspection = tools.parent / "logs/oxlint.inspection.json.mjs"
    assert generated == inspection.as_posix()
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint said no" in log
    assert FrozenList(tools_folder(given(tools)).iterdir()) == ()


def test_exceptions_print_the_project_config_then_the_standard(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"oxlint.config.ts": OXLINT_CONFIG}))
    node = Node(texts=FrozenOrderedDict({"printed": "{}\n"}))
    _ = ran(given(tools, node), "exceptions", FrozenList())
    *_, prepared, standard = calls(tools)
    assert prepared.endswith(" --print-config")
    run = fullmatch(r"\S+ \S+ (\S+) \S+   --print-config -c \1", standard)
    assert run is not None
    assert run.group(1).endswith("/oxlint.config.ts")
    assert FrozenList(tools_folder(given(tools)).iterdir()) == ()


def test_exceptions_validate_the_inspection_when_oxlint_cannot_load(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"oxlint.config.ts": OXLINT_CONFIG}))
    write(
        tools.parent / "logs",
        files=FrozenOrderedDict({
            "oxlint.inspection.json": dumps(
                FrozenOrderedDict({"extendsStandard": False}), default=dict
            )
        }),
    )
    node = Node(statuses=FrozenOrderedDict({"printed": 1}))
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert isinstance(verdict.status, Failed)
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint.config.ts doesn't extend the standard's" in log


def test_exceptions_pass_the_resolved_configs_to_policy(tools: Path) -> None:
    write(tools, files=FrozenOrderedDict({"oxlint.config.ts": OXLINT_CONFIG}))
    write(
        tools.parent / "logs",
        files=FrozenOrderedDict({
            "oxlint.inspection.json": dumps(
                FrozenOrderedDict({"extendsStandard": False}), default=dict
            )
        }),
    )
    node = Node(texts=FrozenOrderedDict({"printed": "{}\n"}))
    verdict = ran(given(tools, node), "exceptions", FrozenList())
    assert isinstance(verdict.status, Failed)
    log = (tools.parent / "logs/exceptions.log").read_text(encoding="utf-8")
    assert "oxlint.config.ts doesn't extend the standard's" in log


def test_the_standards_own_exceptions_run_policy_without_oxlint(
    tools: Path,
) -> None:
    node = Node()
    defaults = nowhere(
        STANDARDS / "packages/typescript/config",
        shells.faked(partial(node.run, tools.parent)),
    )
    own = replace(defaults, logs=str(tools.parent / "logs"))
    assert ran(own, "exceptions", FrozenList()) == Verdict(status=Passed())
    assert not calls(tools)


def test_the_standards_own_check_leaves_out_their_parts() -> None:
    own = context(STANDARDS / "packages/typescript/config")
    paths = project_paths(own)
    assert "tsconfig.base.json" in paths
    assert not any(path.startswith("fixtures/") for path in paths)
    assert not LANGUAGE.packages(own)


def test_lint_passes_a_project_without_scripts_without_node(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"README.md": "# Read me\n"}))
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed()
    )
    assert not calls(tools)


def test_lint_reports_the_problems_in_oxlint_json(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "src/masked.ts": "",
            "README.md": "# Read me\n",
        }),
    )
    node = Node(
        texts=FrozenOrderedDict({"oxlint": LINTED}),
        statuses=FrozenOrderedDict({"oxlint": 1}),
    )
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert verdict == Verdict(
        status=Failed(),
        findings=FrozenList((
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
        )),
    )
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert (
        "src/masked.ts:2:7: Unexpected use of '&'. [Error/eslint(no-bitwise)]"
        in log
    )
    assert "src/broken.ts: Parse error [Warning/oxlint]" in log
    (linted,) = (
        call for call in calls(tools) if "oxlint.config.mjs --config" in call
    )
    assert "--format=json src/masked.ts" in linted
    assert "--untyped" not in linted
    assert "README.md" not in linted
    generated = tools / "node_modules/.cache/standards/oxlint.config.mjs"
    assert "typeAware: false" in generated.read_text(encoding="utf-8")
    assert shells.recorded(tools, name="linted") == ("/tools/tsgolint",)
    assert FrozenList(tools_folder(given(tools)).iterdir()) == ()


def test_lint_fails_naming_what_oxlint_printed_when_it_is_no_report(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"a.ts": ""}))
    printed = "Failed to parse the configuration\n"
    node = Node(
        texts=FrozenOrderedDict({"oxlint": printed}),
        statuses=FrozenOrderedDict({"oxlint": 1}),
    )
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Failed()
    )
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert "Failed to parse the configuration" in log


def test_type_aware_lint_runs_tsgolint_through_the_checks_script(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({"tsconfig.json": "{}\n", "src/a.ts": ""}),
    )
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed()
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
        files=FrozenOrderedDict({
            "tsconfig.json": "{}\n",
            "packages/a/tsconfig.json": "{}\n",
            "packages/a/src/a.ts": "",
        }),
    )
    node = Node()
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed()
    )
    scoped = FrozenList(call for call in calls(tools) if "effect-tsgo" in call)
    assert FrozenList(flag for *_, flag in map(str.split, scoped)) == (
        "--listFilesOnly",
        "--showConfig",
    )


def test_lint_reports_an_exception_no_lint_problem_matches(tools: Path) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "src/a.ts": "",
            "exceptions.toml": entry("src/a.ts", rule="lint/eslint/no-bitwise"),
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(texts=FrozenOrderedDict({"files": "src/a.ts\n"}))
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.rule == "stale-exception"
    assert finding.path == PurePosixPath("exceptions.toml")
    assert "src/a.ts, lint/eslint/no-bitwise" in finding.message
    log = (tools.parent / "logs/lint.log").read_text(encoding="utf-8")
    assert "exceptions.toml (src/a.ts, lint/eslint/no-bitwise)" in log


def ends(call: str, *argv: str) -> bool:
    return call.endswith(f" {' '.join(argv)}")


def knip_calls(project: Path) -> FrozenList[str]:
    return FrozenList(call for call in calls(project) if "knip.js" in call)


def test_unused_reports_the_issues_in_knip_json(tools: Path) -> None:
    write(
        tools, files=FrozenOrderedDict({"package.json": "{}\n", "src/a.ts": ""})
    )
    printed = "Unused exports (2)\nlower  src/a.ts:3:14\n"
    node = Node(
        texts=FrozenOrderedDict({"knip": KNIP_REPORT, "knip-text": printed}),
        statuses=FrozenOrderedDict({"knip": 1}),
    )
    verdict = ran(given(tools, node), "unused", FrozenList())
    assert verdict == Verdict(status=Failed(), findings=UNUSED_FINDINGS)
    (call,) = knip_calls(tools)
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
        written.read_text(encoding="utf-8"), schema=dict[str, JsonValue]
    )
    assert config.get("includeEntryExports") is True
    assert "stryker" not in dumps(config, default=dict)
    log = (tools.parent / "logs/unused.log").read_text(encoding="utf-8")
    assert "lower  src/a.ts:3:14" in log
    assert ran(given(tools), "unused", FrozenList()) == Verdict(status=Passed())


def test_unused_fails_naming_what_knip_printed_without_a_report(
    tools: Path,
) -> None:
    write(tools, files=FrozenOrderedDict({"package.json": "{}\n"}))
    printed = "ERROR: Unable to load the config\n"
    node = Node(
        texts=FrozenOrderedDict({"knip-text": printed}),
        statuses=FrozenOrderedDict({"knip": 2}),
    )
    assert ran(given(tools, node), "unused", FrozenList()) == Verdict(
        status=Failed()
    )
    log = (tools.parent / "logs/unused.log").read_text(encoding="utf-8")
    assert "Unable to load the config" in log
    silent = Node(
        texts=FrozenOrderedDict({"knip": ""}),
        statuses=FrozenOrderedDict({"knip": 1}),
    )
    assert ran(given(tools, silent), "unused", FrozenList()) == Verdict(
        status=Failed()
    )
    malformed = Node(texts=FrozenOrderedDict({"knip": "not json"}))
    verdict = ran(given(tools, malformed), "unused", FrozenList())
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings


@pytest.mark.parametrize("kept", FrozenList((False, True)))
def test_knip_reads_the_fallback_stryker_config_when_the_project_has_none(
    tools: Path, *, kept: bool
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "package.json": "{}\n",
            "node_modules/@stryker-mutator/core/package.json": "{}\n",
            **(
                FrozenOrderedDict({".stryker.conf.mjs": "export default {};\n"})
                if kept
                else EMPTY_MAPPING
            ),
        }),
    )
    assert ran(given(tools), "unused", FrozenList()) == Verdict(status=Passed())
    written = tools / "node_modules/.cache/standards/knip.json"
    config = decode_json(
        written.read_text(encoding="utf-8"), schema=dict[str, JsonValue]
    )
    fallback = tools / "node_modules/.cache/standards/stryker-fallback.json"
    assert fallback.is_file() is not kept
    if kept:
        assert "stryker" not in dumps(config, default=dict)
        return
    workspaces = config.get("workspaces")
    assert isinstance(workspaces, dict)
    assert workspaces.get(".") == FrozenOrderedDict({
        "entry": [],
        "stryker": FrozenOrderedDict({
            "config": ["node_modules/.cache/standards/stryker-fallback.json"]
        }),
    })
    standard = STANDARDS / "packages/typescript/config/stryker.config.json"
    assert fallback.read_bytes() == standard.read_bytes()


def test_unused_tests_reports_knip_issues_and_names_no_finding_matches(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "package.json": "{}\n",
            "exceptions.toml": entry(
                "package.json", rule="unused", reason="a Rust tool"
            )
            + 'binaries = ["cargo"]\n',
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(
        texts=FrozenOrderedDict({
            "knip-tests": KNIP_REPORT,
            "knip-hints": HINTS,
        }),
        statuses=FrozenOrderedDict({"knip": 1}),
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
        status=Failed(), findings=FrozenList((*UNUSED_FINDINGS, stale))
    )
    (call,) = knip_calls(tools)
    assert "--production" not in call
    assert call.endswith(
        " --config node_modules/.cache/standards/knip-tests.json"
    )
    written = tools / "node_modules/.cache/standards/knip-tests.json"
    config = decode_json(
        written.read_text(encoding="utf-8"), schema=dict[str, JsonValue]
    )
    assert config.get("workspaces") == FrozenOrderedDict({
        ".": FrozenOrderedDict({
            "ignoreBinaries": ["cargo"],
            "ignoreDependencies": [],
        })
    })
    log = (tools.parent / "logs/unused-tests.log").read_text(encoding="utf-8")
    assert "exceptions.toml (package.json): unused name `cargo`" in log


def test_unused_tests_audits_an_unused_exception_against_both_reports(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "package.json": "{}\n",
            "src/a.ts": "",
            "exceptions.toml": entry("src/*.ts", rule="unused"),
        }),
    )
    track(tools / "exceptions.toml")
    node = Node()
    verdict = ran(given(tools, node), "unused-tests", FrozenList())
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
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
        files=FrozenOrderedDict({
            "exceptions.toml": entry("src/a.ts", rule="unused")
        }),
    )
    audited = Node(texts=FrozenOrderedDict({"knip-audit": KNIP_REPORT}))
    assert ran(given(tools, audited), "unused-tests", FrozenList()) == Verdict(
        status=Passed()
    )


def test_unused_tests_fails_on_a_name_matching_no_finding_alone(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "package.json": "{}\n",
            "exceptions.toml": entry(
                "package.json", rule="unused", reason="a Rust tool"
            )
            + 'binaries = ["cargo"]\n',
        }),
    )
    track(tools / "exceptions.toml")
    node = Node(texts=FrozenOrderedDict({"knip-hints": HINTS}))
    verdict = ran(given(tools, node), "unused-tests", FrozenList())
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.rule == "stale-exception"
    assert "unused name `cargo` matches no finding" in finding.message


def diagnosed(finding: Finding) -> str:
    return dumps(
        FrozenOrderedDict({
            "diagnostics": FrozenList((
                FrozenOrderedDict({
                    "message": finding.message,
                    "code": finding.rule,
                    "severity": "error",
                    "filename": str(finding.path),
                    "labels": FrozenList((
                        FrozenOrderedDict({
                            "span": FrozenOrderedDict({"line": 1, "column": 1})
                        }),
                    )),
                }),
            ))
        }),
        default=dict,
    )


def test_lint_reports_the_layer_imports_the_import_config_finds(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "package.json": dumps(
                FrozenOrderedDict({"workspaces": FrozenList(("packages/*",))}),
                default=dict,
            ),
            "packages/core/package.json": dumps(
                FrozenOrderedDict({
                    "name": "core",
                    "standards": FrozenOrderedDict({"layer": "core"}),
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
        texts=FrozenOrderedDict({"oxlint-imports": imported}),
        statuses=FrozenOrderedDict({"oxlint-imports": 1}),
    )
    verdict = ran(given(tools, node), "lint", FrozenList())
    assert verdict == Verdict(
        status=Failed(), findings=FrozenList((restricted,))
    )
    main, imports = (call for call in calls(tools) if " --format=json " in call)
    assert main.endswith(" --format=json packages/core/src/a.ts")
    assert imports.endswith(
        " --format=json --no-error-on-unmatched-pattern packages/core/src/a.ts"
    )


def test_lint_passes_an_exception_the_audit_report_finds_a_problem_for(
    tools: Path,
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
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
    texts = FrozenOrderedDict({
        "files": "src/a.ts\n",
        "oxlint-audit": diagnosed(found),
    })
    node = Node(texts=texts, statuses=FrozenOrderedDict({"oxlint-audit": 1}))
    assert ran(given(tools, node), "lint", FrozenList()) == Verdict(
        status=Passed()
    )
    crashed = Node(texts=texts, statuses=FrozenOrderedDict({"oxlint-audit": 2}))
    assert isinstance(
        ran(given(tools, crashed), "lint", FrozenList()).status, Failed
    )


@pytest.mark.parametrize("kept", FrozenList((False, True)))
def test_lint_extends_the_project_oxlint_config_when_it_keeps_one(
    tools: Path, *, kept: bool
) -> None:
    write(
        tools,
        files=FrozenOrderedDict({
            "src/a.ts": "",
            **(
                FrozenOrderedDict({OXLINT_NAME: OXLINT_CONFIG})
                if kept
                else EMPTY_MAPPING
            ),
        }),
    )
    assert ran(given(tools), "lint", FrozenList()) == Verdict(status=Passed())
    generated = tools / "node_modules/.cache/standards/oxlint.config.mjs"
    project = (tools / OXLINT_NAME).resolve().as_uri()
    assert (project in generated.read_text(encoding="utf-8")) is kept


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
TEST_FINDINGS: Final = FrozenList((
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
))


def mutant(status: str, line: int, **fields: str) -> JsonValue:
    return FrozenOrderedDict({
        "id": str(line),
        "mutatorName": "EqualityOperator",
        "status": status,
        "location": FrozenOrderedDict({
            "start": FrozenOrderedDict({"line": line, "column": 1}),
            "end": FrozenOrderedDict({"line": line, "column": 9}),
        }),
        **fields,
    })


def stryker_report(files: Mapping[str, Sequence[JsonValue]]) -> str:
    return dumps(
        FrozenOrderedDict({
            "schemaVersion": "2",
            "thresholds": FrozenOrderedDict({"high": 100, "low": 100}),
            "files": FrozenOrderedDict({
                path: FrozenOrderedDict({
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
        files=FrozenOrderedDict({
            "package.json": "{}\n",
            "node_modules/vitest/package.json": "{}\n",
            "node_modules/@stryker-mutator/core/package.json": "{}\n",
            "src/a.ts": "export const a = (b: number) => b === 1;\n",
        }),
    )
    return tools


def npx_calls(project: Path) -> FrozenList[str]:
    return FrozenList(
        call.removeprefix("npx ")
        for call in calls(project)
        if call.startswith("npx ")
    )


def test_the_tests_report_the_failures_in_vitest_json(npx: Path) -> None:
    check = "test"
    root = npx.resolve().as_posix()
    reported = VITEST_REPORT.replace("{root}", root)
    node = Node(
        texts=FrozenOrderedDict({"vitest": reported}),
        statuses=FrozenOrderedDict({"vitest": 1}),
    )
    verdict = ran(given(npx, node), check, FrozenList())
    assert verdict == Verdict(status=Failed(), findings=TEST_FINDINGS)
    report = (npx.parent / f"logs/{check}.json").as_posix()
    assert npx_calls(npx) == (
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
        standard = STANDARDS / "packages/typescript/config" / name
        assert copied.read_bytes() == standard.read_bytes()
    log = (npx.parent / f"logs/{check}.log").read_text(encoding="utf-8")
    assert "vitest printed" in log
    empty = Node(texts=FrozenOrderedDict({"vitest": '{"testResults": []}'}))
    assert ran(given(npx, empty), check, FrozenList()) == Verdict(
        status=Passed()
    )
    _ = ran(
        given(npx, Node(texts=FrozenOrderedDict({"vitest": reported}))),
        check,
        FrozenList(),
    )
    crashed = Node(statuses=FrozenOrderedDict({"vitest": 1}))
    assert ran(given(npx, crashed), check, FrozenList()) == Verdict(
        status=Failed()
    )


@pytest.mark.parametrize(
    "kept", FrozenList(("vitest.config.mts", "vite.config.ts"))
)
def test_the_tests_run_on_a_vitest_config_the_project_keeps(
    npx: Path, kept: str
) -> None:
    write(npx, files=FrozenOrderedDict({kept: "export default {};\n"}))
    node = Node()
    assert ran(given(npx, node), "test", FrozenList()) == Verdict(
        status=Passed()
    )
    (call,) = npx_calls(npx)
    assert "--config" not in call
    assert not (npx / "node_modules/.cache/standards").exists()


def test_the_tests_fail_naming_a_vitest_report_they_cannot_read(
    npx: Path,
) -> None:
    node = Node(
        texts=FrozenOrderedDict({"vitest": '{"testResults": 3}'}),
        statuses=FrozenOrderedDict({"vitest": 1}),
    )
    verdict = ran(given(npx, node), "test", FrozenList())
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings
    log = (npx.parent / "logs/test.log").read_text(encoding="utf-8")
    assert "test: " in log
    crashed = Node(statuses=FrozenOrderedDict({"vitest": 1}))
    assert ran(given(npx, crashed), "test", FrozenList()) == Verdict(
        status=Failed()
    )


def test_mutation_is_declared_skipped_without_a_package_manifest(
    npx: Path,
) -> None:
    (npx / "package.json").unlink()
    node = Node()
    assert named(given(npx, node), "mutation").run == NO_MANIFEST
    assert isinstance(NO_MANIFEST.status, Skipped)
    assert NO_MANIFEST.status.reason.fix is None
    assert not npx_calls(npx)


def test_tests_and_mutation_skip_naming_the_fix_without_their_tools(
    npx: Path,
) -> None:
    removed = npx / "node_modules"
    for path in sorted(removed.rglob("*"), reverse=True):
        _ = path.unlink() if path.is_file() else path.rmdir()
    expected = FrozenOrderedDict({"test": NO_VITEST, "mutation": NO_STRYKER})
    node = Node()
    for check, skipped in expected.items():
        assert ran(given(npx, node), check, FrozenList()) == skipped
        assert isinstance(skipped.status, Skipped)
        assert_names_the_fix(
            f"{skipped.status.reason.text}; fix: {skipped.status.reason.fix}"
        )
    assert not npx_calls(npx)
    write(
        npx,
        files=FrozenOrderedDict({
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


def test_mutation_reports_the_mutants_the_stryker_report_shows(
    npx: Path,
) -> None:
    root = npx.resolve().as_posix()
    reported = stryker_report(
        FrozenOrderedDict({
            f"{root}/src/a.ts": FrozenList((
                mutant("Survived", 1, replacement="b !== 1"),
                mutant("NoCoverage", 2),
                mutant("Killed", 3),
                mutant("Timeout", 4),
            )),
            "src/b.ts": FrozenList((mutant("Killed", 1),)),
        })
    )
    node = Node(texts=FrozenOrderedDict({"stryker": reported}))
    survivors = FrozenList((
        Finding(
            rule="stryker/Survived",
            message="EqualityOperator mutant survived: b !== 1 (line 1)",
            path=PurePosixPath("src/a.ts"),
            line=1,
        ),
        Finding(
            rule="stryker/NoCoverage",
            message="EqualityOperator mutant ran under no test (line 2)",
            path=PurePosixPath("src/a.ts"),
            line=1,
        ),
    ))
    assert mutation_ran(given(npx, node), (A, B)) == Verdict(
        status=Failed(),
        findings=survivors,
        passed=FrozenList((B.scope,)),
        owned=FrozenOrderedDict({A.scope: survivors, B.scope: FrozenList()}),
    )
    report = (npx.parent / "logs/stryker.json").as_posix()
    (call,) = npx_calls(npx)
    assert call == (
        "--no-install stryker run node_modules/.cache/standards/stryker.config.mjs"
        " --concurrency 1"
    )
    config = generated_config(npx, "stryker.config.mjs")
    standard = (
        STANDARDS / "packages/typescript/config/stryker.config.json"
    ).as_uri()
    assert f'import config from "{standard}"' in config
    assert 'mutate: [...["src/a.ts:1-4", "src/b.ts:1-1"], ...[]]' in config
    assert 'configFile: "node_modules/.cache/standards/vitest.config.ts"' in (
        config
    )
    assert f'jsonReporter: {{ fileName: "{report}" }}' in config
    assert '"StringLiteral"' in config
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "stryker printed" in log
    scored = (
        "src/a.ts::a: kill score 50% (2 of 4 counted mutants killed) is below"
        " 80%"
    )
    assert scored in log


def test_a_mutant_counts_for_the_innermost_function_that_holds_it(
    npx: Path,
) -> None:
    outer = definition("src/a.ts", "outer", lines=(1, 9))
    inner = definition("src/a.ts", "inner", lines=(3, 5))
    reported = stryker_report(
        FrozenOrderedDict({
            "src/a.ts": FrozenList((
                mutant("Survived", 4),
                mutant("Killed", 7),
                mutant("Killed", 12),
            ))
        })
    )
    node = Node(texts=FrozenOrderedDict({"stryker": reported}))
    verdict = mutation_ran(given(npx, node), (outer, inner))
    assert verdict.passed == (outer.scope,)
    (found,) = verdict.findings
    assert found.line == inner.first
    alone = mutation_ran(given(npx, node), (outer,))
    assert alone.passed == ()
    (held,) = alone.findings
    assert held.line == outer.first


def test_mutation_passes_a_function_at_its_kill_score(npx: Path) -> None:
    survived = mutant("Survived", 5)
    killed = FrozenList(mutant("Killed", line) for line in range(1, 5))
    node = Node(
        texts=FrozenOrderedDict({
            "stryker": stryker_report(
                FrozenOrderedDict({"src/a.ts": FrozenList((*killed, survived))})
            )
        })
    )
    whole = definition("src/a.ts", "a", lines=(1, 5))
    assert mutation_ran(given(npx, node), (whole,)) == Verdict(
        status=Passed(),
        passed=FrozenList((whole.scope,)),
        owned=FrozenOrderedDict({whole.scope: FrozenList()}),
    )
    assert mutation_ran(given(npx, node), ()) == Verdict(status=Passed())


@pytest.mark.parametrize(
    "kept", FrozenList(("stryker.conf.json", ".stryker.config.mjs"))
)
def test_mutation_wraps_the_stryker_config_the_project_keeps(
    npx: Path, kept: str
) -> None:
    write(npx, files=FrozenOrderedDict({kept: '{"testRunner": "vitest"}\n'}))
    node = Node(
        texts=FrozenOrderedDict({"stryker": stryker_report(EMPTY_MAPPING)})
    )
    assert mutation_ran(given(npx, node), (A,)) == Verdict(
        status=Passed(),
        passed=FrozenList((A.scope,)),
        owned=FrozenOrderedDict({A.scope: FrozenList()}),
    )
    config = generated_config(npx, "stryker.config.mjs")
    assert f'import config from "{(npx / kept).resolve().as_uri()}"' in config
    assert ("configFile" in config) is kept.endswith(".json")


@pytest.mark.parametrize(
    ("status", "reported"),
    FrozenList(((1, ""), (2, stryker_report(EMPTY_MAPPING)))),
)
def test_mutation_fails_without_a_report_and_audits_nothing(
    npx: Path, status: int, reported: str
) -> None:
    write(
        npx,
        files=FrozenOrderedDict({
            "exceptions.toml": entry("src/a.ts", rule="mutation")
        }),
    )
    track(npx / "exceptions.toml")
    node = Node(
        texts=FrozenOrderedDict({"stryker": reported}),
        statuses=FrozenOrderedDict({"stryker": status}),
    )
    assert mutation_ran(given(npx, node), (A,)) == Verdict(status=Failed())
    assert len(npx_calls(npx)) == 1
    malformed = Node(texts=FrozenOrderedDict({"stryker": "not json"}))
    verdict = mutation_ran(given(npx, malformed), (A,))
    assert isinstance(verdict.status, Failed)
    assert not verdict.findings


def assert_audited(npx: Path) -> None:
    _, audit = npx_calls(npx)
    assert audit == (
        "--no-install stryker run node_modules/.cache/standards/stryker.audit.mjs"
        " --logLevel info --fileLogLevel off --concurrency 1"
    )
    scope = npx / "node_modules/.cache/standards/stryker-scope.config.mjs"
    standard = (
        STANDARDS / "packages/typescript/config/shell/stryker-scope.config.mjs"
    )
    assert scope.read_bytes() == standard.read_bytes()
    report = (npx.parent / "logs/stryker-audit.json").as_posix()
    config = generated_config(npx, "stryker.audit.mjs")
    assert f'jsonReporter: {{ fileName: "{report}" }}' in config
    assert 'mutate: [...["src/a.ts"], ...[]]' in config


@pytest.mark.parametrize("live", FrozenList((True, False)))
def test_mutation_audits_an_exception_against_every_mutant_of_its_file(
    npx: Path, *, live: bool
) -> None:
    write(
        npx,
        files=FrozenOrderedDict({
            "exceptions.toml": entry("src/a.ts", rule="mutation")
        }),
    )
    track(npx / "exceptions.toml")
    audited = stryker_report(
        FrozenOrderedDict({
            "src/a.ts": FrozenList((
                mutant("Survived" if live else "Killed", 1),
            ))
        })
    )
    node = Node(
        texts=FrozenOrderedDict({
            "stryker": stryker_report(EMPTY_MAPPING),
            "stryker-audit": audited,
            "stryker-scope": '["src/a.ts"]',
        })
    )
    verdict = mutation_ran(given(npx, node), (A,))
    assert_audited(npx)
    if live:
        assert verdict == Verdict(
            status=Passed(),
            passed=FrozenList((A.scope,)),
            owned=FrozenOrderedDict({A.scope: FrozenList()}),
        )
        return
    assert isinstance(verdict.status, Failed)
    (finding,) = verdict.findings
    assert finding.rule == "stale-exception"
    assert finding.message.startswith("(src/a.ts, mutation)")
    assert verdict.passed == ()


def test_mutation_fails_naming_what_an_audit_without_a_report_printed(
    npx: Path,
) -> None:
    write(
        npx,
        files=FrozenOrderedDict({
            "exceptions.toml": entry("src/a.ts", rule="mutation")
        }),
    )
    track(npx / "exceptions.toml")
    node = Node(
        texts=FrozenOrderedDict({"stryker": stryker_report(EMPTY_MAPPING)}),
        statuses=FrozenOrderedDict({"stryker-audit": 1}),
    )
    assert mutation_ran(given(npx, node), (A,)) == Verdict(status=Failed())
    log = (npx.parent / "logs/mutation.log").read_text(encoding="utf-8")
    assert "stryker audited" in log


def test_mutation_audits_only_the_excepted_files_it_mutates(npx: Path) -> None:
    write(
        npx,
        files=FrozenOrderedDict({
            "src/b.ts": "export const b = 1;\n",
            "exceptions.toml": entry("src/a.ts", rule="mutation"),
        }),
    )
    track(npx / "exceptions.toml")
    reported = stryker_report(
        FrozenOrderedDict({"src/b.ts": FrozenList((mutant("Survived", 1),))})
    )
    node = Node(
        texts=FrozenOrderedDict({"stryker": reported}),
        statuses=FrozenOrderedDict({"stryker": 1}),
    )
    verdict = mutation_ran(given(npx, node), (B,))
    assert (verdict.status, verdict.passed) == (Failed(), ())
    assert len(npx_calls(npx)) == 1
    config = generated_config(npx, "stryker.config.mjs")
    assert 'mutate: [...["src/b.ts:1-1"], ...["!src/a.ts"]]' in config


def test_rule_scans_tsx_files_with_tsx_twins_of_the_rules(tools: Path) -> None:
    write(tools, files=FrozenOrderedDict({"src/a.ts": "", "src/view.tsx": ""}))
    node = Node()
    context = given(tools, node)
    assert ran(context, "rules", FrozenList()) == Verdict(status=Passed())
    scripts, tsx = calls(tools)
    standard = STANDARDS / "packages/typescript/config/rules"
    twins = Path(context.logs, "rules-tsx")
    assert f"--config {(standard / 'sgconfig.yml').as_posix()} " in scripts
    assert scripts.endswith("-- src/a.ts src/view.tsx")
    assert f"--config {(twins / 'sgconfig.yml').as_posix()} " in tsx
    assert tsx.endswith("-- src/view.tsx")
    rule = (twins / "rules/schema-any.yml").read_text(encoding="utf-8")
    assert "\nlanguage: tsx\n" in rule


EXAMPLES_PATH: Final = ".agents/skills/standards-typescript/examples.md"


def shaping(invocation: Invocation) -> Finished:
    asked = f"--stdin-filepath={EXAMPLES_PATH}" in invocation.argv
    told = (invocation.stdin or b"").replace(b"\t", b"  ")
    return Finished(status=0 if asked else 2, stdout=told)


def test_skill_examples_take_the_shape_oxfmt_gives_them(tools: Path) -> None:
    given = nowhere(tools, shells.faked(shaping))
    shaped = formatted_text(
        given, path=EXAMPLES_PATH, text="```ts\n\tx;\n```\n"
    )
    assert shaped == Ok("```ts\n  x;\n```\n")


def test_skill_examples_wait_for_node(root: Path) -> None:
    given = nowhere(root, shells.faked(shaping, "node"))
    shaped = formatted_text(given, path=EXAMPLES_PATH, text="x;\n")
    assert shaped == Err(
        Malformed(message="node not installed; fix: install Node")
    )
