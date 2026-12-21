from json import dumps
from pathlib import PurePosixPath
from typing import Final, Literal
lazy from collections.abc import Iterable

import pytest
from checks.base.mutation import Tally
from checks.base.values import Outcome
from checks.plan.declaration import Definition
from librarian.core.verification import ScopeName
from standards_testkit.helpers import entry, excepted, load, ok
from std.codec import JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.result import Result
from std.schema import Malformed
lazy from checks.base.exceptions import Exceptions

from standards_typescript.languages.typescript import lint_audit
from standards_typescript.rules import layering, mutation, staleness
from standards_typescript.rules.reports import (
    Line,
    StrykerFile,
    StrykerLocation,
    StrykerMutant,
)
from tests.texts import audit, refusal, stale_knip
lazy from standards_typescript.rules.staleness import LintAudit

PATH: Final = "src/a.ts"
GLOB: Final = "src/*.ts"
EXCEPTIONS: Final = "exceptions.toml"
MAIN: Final = "main.json"
IMPORTS: Final = "imports.json"
MAIN_FILES: Final = "main-files"
IMPORT_FILES: Final = "import-files"


def audited(
    texts: OrderedMapping[str, str],
    *,
    reports: Literal["main", "main-and-imports"],
) -> LintAudit:
    main = audit(texts.get(MAIN, ""), texts.get(MAIN_FILES, ""))
    imports = (
        audit(texts.get(IMPORTS, ""), texts.get(IMPORT_FILES, ""))
        if reports == "main-and-imports"
        else None
    )
    return lint_audit(main, imports=imports, rules=texts.get("rules.json"))


def lint_result(
    texts: OrderedMapping[str, str],
    *files: str,
    reports: Literal["main", "main-and-imports"] = "main",
) -> Result[Outcome, Malformed]:
    audit = audited(texts, reports=reports)
    paths = FrozenList(map(PurePosixPath, files))
    return staleness.lint(
        audit,
        files=paths,
        exceptions=excepted(texts),
    )


def linted(
    texts: OrderedMapping[str, str],
    *files: str,
    reports: Literal["main", "main-and-imports"] = "main",
) -> Outcome:
    return ok(lint_result(texts, *files, reports=reports))


def stale_unused(reports: Iterable[str], exceptions: Exceptions) -> Outcome:
    return ok(stale_knip(reports, exceptions))


def oxlint_report(*diagnostics: OrderedMapping[str, str]) -> str:
    return dumps(
        FrozenOrderedDict.of({"diagnostics": diagnostics}), default=dict
    )


def test_lint_and_purity_exceptions_each_need_a_matching_diagnostic() -> None:
    rules = entry(PATH, rule="lint/eslint/no-debugger") + entry(
        GLOB,
        rule="purity:some-package",
    )
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: rules,
        MAIN: oxlint_report(
            FrozenOrderedDict.of({
                "filename": PATH,
                "severity": "error",
                "code": "eslint(no-debugger)",
                "message": "debugger",
            }),
        ),
        IMPORTS: oxlint_report(
            FrozenOrderedDict.of({
                "filename": PATH,
                "severity": "error",
                "code": "eslint(no-restricted-imports)",
                "message": "'some-package/fn' import is restricted from being used by a pattern.",
                "help": "the core imports only core packages, Effect's modules that hold data or describe effects, and HTTP API and RPC definitions; another module takes a purity:<module> exception",
            }),
        ),
        MAIN_FILES: PATH,
        IMPORT_FILES: PATH,
    })
    assert linted(texts, PATH, reports="main-and-imports").status == 0
    outcome = linted(
        FrozenOrderedDict.of({**texts, MAIN: oxlint_report()}),
        PATH,
        reports="main-and-imports",
    )
    assert outcome.status == 1
    assert outcome.lines == (
        "exceptions.toml (src/a.ts, lint/eslint/no-debugger): matches no finding; fix: remove the entry",
        "Found 1 issues",
    )


def test_lint_audit_does_not_use_ignored_or_unparsed_files_as_evidence() -> (
    None
):
    skipped = "src/skipped.ts"
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(GLOB, rule="lint/eslint/no-debugger"),
        MAIN_FILES: PATH,
        MAIN: oxlint_report(),
    })
    assert linted(texts, PATH, skipped).status == 0
    syntax_error = oxlint_report(
        FrozenOrderedDict.of({
            "filename": PATH,
            "severity": "error",
            "message": "syntax error",
        }),
    )
    assert (
        linted(FrozenOrderedDict.of({**texts, MAIN: syntax_error}), PATH).status
        == 0
    )


def test_an_incomplete_lint_report_fails_without_reporting_staleness() -> None:
    found = lint_result(
        FrozenOrderedDict.of({
            EXCEPTIONS: entry(PATH, rule="lint/eslint/no-debugger"),
            MAIN_FILES: PATH,
            MAIN: "{}",
        }),
        PATH,
    )
    assert refusal(found)


def test_knip_uses_findings_from_both_modes_for_a_broad_exception() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(GLOB, rule="unused") + entry(PATH, rule="unused"),
        MAIN: '{"issues":[]}',
        IMPORTS: dumps(
            FrozenOrderedDict.of({
                "issues": FrozenList((
                    FrozenOrderedDict.of({
                        "file": PATH,
                        "exports": FrozenList((
                            FrozenOrderedDict.of({"name": "f"}),
                        )),
                    }),
                )),
            }),
            default=dict,
        ),
    })
    reports = (texts.get(MAIN, ""), texts.get(IMPORTS, ""))
    assert stale_unused(reports, excepted(texts)).status == 0
    stale = stale_unused(
        (texts.get(MAIN, ""), texts.get(MAIN, "")),
        excepted(texts),
    )
    assert stale.status == 1
    assert stale.lines == (
        "exceptions.toml (src/*.ts, unused): matches no finding; fix: remove the entry",
        "exceptions.toml (src/a.ts, unused): matches no finding; fix: remove the entry",
        "Found 2 issues",
    )
    assert stale_unused(reports, load("")).status == 0


def test_untyped_lint_leaves_a_type_aware_exception_unjudged() -> None:
    rule = "lint/typescript/no-floating-promises"
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(PATH, rule=rule),
        MAIN: oxlint_report(),
        MAIN_FILES: PATH,
        "rules.json": '[{"scope":"typescript","value":"no-floating-promises","type_aware":true}]',
    })
    assert linted(texts, PATH).status == 0
    typed = FrozenOrderedDict.of({
        key: text for key, text in texts.items() if key != "rules.json"
    })
    assert linted(typed, PATH).status == 1


def stale_lint(pattern: str, rule: str) -> str:
    return f"exceptions.toml ({pattern}, {rule}): matches no finding; fix: remove the entry"


LAYER_RULES: Final = (
    "eslint(no-restricted-imports)",
    "eslint(no-restricted-globals)",
    "eslint(no-restricted-properties)",
)


def test_only_a_layer_exception_is_kept_live_by_the_imports_audit() -> None:
    codes = (*LAYER_RULES, "eslint(no-debugger)")
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: "".join(
            entry(PATH, rule=f"lint/{plugin}/{name.removesuffix(')')}")
            for plugin, name in (code.split("(") for code in codes)
        ),
        MAIN: oxlint_report(),
        MAIN_FILES: PATH,
        IMPORTS: oxlint_report(
            *(
                FrozenOrderedDict.of({
                    "filename": PATH,
                    "severity": "error",
                    "code": code,
                    "message": "m",
                })
                for code in codes
            ),
        ),
        IMPORT_FILES: PATH,
    })
    debugger = stale_lint(PATH, "lint/eslint/no-debugger")
    assert linted(texts, PATH, reports="main-and-imports").lines == (
        debugger,
        "Found 1 issues",
    )
    unchecked = FrozenOrderedDict.of({
        **texts,
        IMPORTS: oxlint_report(),
        IMPORT_FILES: "",
    })
    assert linted(unchecked, PATH, reports="main-and-imports").lines == (
        debugger,
        "Found 1 issues",
    )
    checked = FrozenOrderedDict.of({**unchecked, IMPORT_FILES: PATH})
    assert linted(checked, PATH, reports="main-and-imports").lines == (
        debugger,
        *(
            stale_lint(PATH, f"lint/eslint/{rule}")
            for rule in (
                "no-restricted-imports",
                "no-restricted-globals",
                "no-restricted-properties",
            )
        ),
        "Found 4 issues",
    )


def test_knip_counts_only_an_issue_listing_something_besides_owners() -> None:
    texts = FrozenOrderedDict.of({EXCEPTIONS: entry(PATH, rule="unused")})
    issues = FrozenList[OrderedMapping[str, JsonValue]]((
        FrozenOrderedDict.of({
            "file": PATH,
            "owners": FrozenList((FrozenOrderedDict.of({"name": "team"}),)),
        }),
        FrozenOrderedDict.of({"file": PATH, "exports": FrozenList()}),
    ))
    for issue in issues:
        report = dumps(
            FrozenOrderedDict.of({"issues": FrozenList((issue,))}),
            default=dict,
        )
        assert stale_unused((report,), excepted(texts)).lines == (
            stale_lint(PATH, "unused"),
            "Found 1 issues",
        )
    live = dumps(
        FrozenOrderedDict.of({
            "issues": FrozenList((
                FrozenOrderedDict.of({
                    "file": f"./{PATH}",
                    "owners": FrozenList(),
                    "types": FrozenList((FrozenOrderedDict.of({"name": "T"}),)),
                }),
            )),
        }),
        default=dict,
    )
    assert stale_unused((live,), excepted(texts)).status == 0


def restricted(module: str, code: str = "eslint(no-restricted-imports)") -> str:
    return oxlint_report(
        FrozenOrderedDict.of({
            "filename": PATH,
            "severity": "error",
            "code": code,
            "message": f"'{module}' import is restricted from being used.",
            "help": layering.CORE,
        }),
    )


PURITY: Final = "purity:some-package"


def test_a_core_import_diagnostic_keeps_its_purity_exception_live() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(GLOB, rule=PURITY),
        MAIN: restricted("some-package/fn"),
        MAIN_FILES: PATH,
    })
    assert linted(texts, PATH).status == 0
    stale = (stale_lint(GLOB, PURITY), "Found 1 issues")
    local = "purity:./local"
    assert linted(
        FrozenOrderedDict.of({
            **texts,
            EXCEPTIONS: entry(GLOB, rule=local),
            MAIN: restricted("./local"),
        }),
        PATH,
    ).lines == (stale_lint(GLOB, local), "Found 1 issues")
    for report in (
        restricted("other-package"),
        restricted("some-package", "eslint(no-debugger)"),
        oxlint_report(
            FrozenOrderedDict.of({
                "filename": PATH,
                "severity": "error",
                "code": "eslint(no-restricted-imports)",
                "message": "'some-package' import is restricted.",
            }),
        ),
    ):
        assert (
            linted(FrozenOrderedDict.of({**texts, MAIN: report}), PATH).lines
            == stale
        )


def test_a_restricted_import_judges_only_purity_exceptions() -> None:
    rule = "lint/eslint/no-restricted-imports"
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(PATH, rule=rule) + entry(PATH, rule="purity:other"),
        MAIN: oxlint_report(),
        MAIN_FILES: PATH,
        IMPORTS: restricted("some-package"),
        IMPORT_FILES: PATH,
    })
    assert linted(texts, PATH, reports="main-and-imports").lines == (
        stale_lint(PATH, "purity:other"),
        "Found 1 issues",
    )


def test_a_diagnostic_without_a_code_skips_only_its_own_file() -> None:
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(PATH, rule="lint/eslint/no-debugger"),
        MAIN: oxlint_report(
            FrozenOrderedDict.of({
                "filename": "src/b.ts",
                "severity": "error",
                "message": "syntax error",
            }),
            FrozenOrderedDict.of({
                "filename": PATH,
                "severity": "error",
                "code": "eslint(no-debugger)",
                "message": "d",
            }),
        ),
        MAIN_FILES: f"{PATH}\nsrc/b.ts",
    })
    assert linted(texts, PATH).status == 0


def test_an_unaudited_file_leaves_a_standard_exception_unjudged() -> None:
    skipped = "src/skipped.ts"
    texts = FrozenOrderedDict.of({
        EXCEPTIONS: entry(skipped, rule="lint/eslint/no-debugger"),
        MAIN: oxlint_report(),
        MAIN_FILES: PATH,
        IMPORTS: oxlint_report(),
        IMPORT_FILES: f"{PATH}\n{skipped}",
    })
    assert linted(texts, PATH, skipped, reports="main-and-imports").status == 0


def definition(name: str, *, lines: tuple[int, int]) -> Definition:
    first, last = lines
    return Definition(
        scope=ScopeName(f"src/x.ts::{name}"),
        path=PurePosixPath("src/x.ts"),
        name=FrozenList((name,)),
        first=first,
        last=last,
    )


def stryker_file(*statuses: tuple[str, int]) -> StrykerFile:
    return StrykerFile(
        mutants=FrozenList(
            StrykerMutant(
                mutator_name="EqualityOperator",
                status=status,
                location=StrykerLocation(start=Line(line=line)),
            )
            for status, line in statuses
        ),
    )


def test_each_definition_scores_the_mutants_inside_it() -> None:
    outer, inner = (
        definition("outer", lines=(1, 9)),
        definition("inner", lines=(3, 5)),
    )
    files = FrozenOrderedDict.of({
        PurePosixPath("/w/src/x.ts"): stryker_file(
            ("Killed", 1),
            ("Killed", 2),
            ("Survived", 4),
            ("Killed", 8),
        ),
    })
    mutants = mutation.function_mutants(
        files,
        root=PurePosixPath("/w"),
        definitions=FrozenList((outer, inner)),
    )
    assert FrozenList(each.tally for each in mutants) == (
        Tally(killed=3),
        Tally(survived=1),
    )
    outcome = mutation.scored(mutants, status=0)
    assert outcome.status == 0
    assert outcome.lines == (
        "src/x.ts::outer: 3 killed, 0 survived, 0 untested",
        "src/x.ts::inner: 0 killed, 1 survived, 0 untested",
        "src/x.ts::inner: EqualityOperator mutant survived (line 4)",
    )
    assert outcome.findings == ()
    assert mutation.scored(mutants, status=1).status == 1


@pytest.mark.parametrize(
    ("path", "expected"),
    FrozenList((
        (PurePosixPath("src/a.ts"), "mutated"),
        (PurePosixPath("lib/b/c.ts"), "mutated"),
        (PurePosixPath("src/a.test.ts"), "skipped"),
        (PurePosixPath("main.ts"), "skipped"),
    )),
)
def test_a_script_is_mutated_when_a_glob_and_no_negation_match_it(
    path: PurePosixPath,
    *,
    expected: Literal["mutated", "skipped"],
) -> None:
    globs = FrozenList(("{src,lib}/**/*.ts", "!**/*.test.ts"))
    assert mutation.mutated_by(path, globs=globs) is (expected == "mutated")
