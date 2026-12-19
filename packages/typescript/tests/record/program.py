import sys
from os import link
from pathlib import Path
from shutil import copytree, ignore_patterns, rmtree
from tempfile import mkdtemp
from typing import Final
lazy from collections.abc import Callable, Iterable, Iterator

from checks.runtime.process import SUBPROCESSES, run
from standards_testkit.catalogued import Recorded
from standards_testkit.helpers import decode_json, ok
from standards_testkit.recordings import (
    Recorder,
    RuleReports,
    ast_grep,
    check_run,
    checked_status,
    record,
)
from std.codec import as_value, json
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.pins import PinName

from standards_typescript.languages import typescript
from standards_typescript.rules.staleness import lint_rules
from tests.behaviours import BEHAVIOURS
from tests.cases import CASES, EXAMPLE, RECORDED, SCANS, laid

COMMAND: Final = (
    "(cd packages/typescript && uv run --frozen -q python -m tests.record)"
)
KNIP: Final = FrozenList(("KNIP",))
OUTPUTS: Final[FrozenOrderedDict[str, FrozenList[PinName]]] = (
    FrozenOrderedDict.of({
        **FrozenOrderedDict(
            (name, typescript.LINT_TOOLS)
            for name in (
                "oxlint.json",
                "oxlint-imports.json",
                "oxlint-audit.json",
                "oxlint-audit-files",
                "oxlint-audit-imports.json",
                "oxlint-audit-import-files",
                "oxlint-rules.json",
                "oxlint.project.json",
                "oxlint.standard.json",
                "oxlint.inspection.json",
            )
        ),
        **FrozenOrderedDict(
            (name, KNIP)
            for name in (
                "knip.json",
                "knip-tests.json",
                "knip-tests.hints.json",
                "knip-audit.json",
                "knip-tests-audit.json",
            )
        ),
        "oxfmt.txt": FrozenList(("OXFMT",)),
        "effect-tsgo.txt": FrozenList(("TYPESCRIPT", "EFFECT_TSGO")),
        **FrozenOrderedDict(
            (scan, FrozenList(("AST_GREP",))) for scan in SCANS
        ),
    })
)

WRITERS: Final = FrozenOrderedDict.of({
    "oxlint.inspection.json": "oxlint.inspection.json.mjs",
})


def oxlint_items(
    report: Recorded,
    rule: str,
) -> Iterator[typescript.OxlintItem]:
    decoded = decode_json(report.text, schema=typescript.OxlintReport)
    items = decoded.get("diagnostics")
    checked_status(
        report,
        expected=1
        if any(item.get("severity") == "error" for item in items)
        else 0,
    )
    for item in items:
        rules = FrozenList(
            lint_rules(typescript.lint_diagnostic(item), rules=(rule,))
        )
        if not rules:
            message = "Oxlint reported a failure without a rule code"
            raise ValueError(message)
        if rule in rules:
            yield item


def oxlint(reports: Iterable[Recorded], rule: str) -> Recorded:
    items = FrozenList(
        item for report in reports for item in oxlint_items(report, rule)
    )
    result = typescript.OxlintReport(diagnostics=items)
    return Recorded(
        text=ok(
            as_value[json.Value](result, schema=typescript.OxlintReport)
            >> json.encode
        ),
        status=1
        if any(item.get("severity") == "error" for item in items)
        else 0,
    )


PROJECTIONS: Final = FrozenOrderedDict.of({
    "lint": RuleReports(
        names=FrozenList(("oxlint.json", "oxlint-imports.json")), select=oxlint
    ),
    "rules": RuleReports(names=SCANS, select=ast_grep),
})


def installed(scratch: Path) -> Path:
    template = scratch / "template"
    _ = copytree(EXAMPLE, template, ignore=ignore_patterns("node_modules"))
    done = run(
        "npm",
        "ci",
        "--no-audit",
        "--no-fund",
        "--loglevel=error",
        cwd=str(template),
    )
    if done.returncode:
        raise RuntimeError(done.stderr)
    return template / "node_modules"


def preparing(modules: Path) -> Callable[[Path], None]:
    def prepare(project: Path) -> None:
        _ = copytree(
            modules,
            project / "node_modules",
            symlinks=True,
            copy_function=link,
        )

    return prepare


def main() -> int:
    _, *chosen = sys.argv
    scratch = Path(mkdtemp(prefix="recorded."))
    recorder = Recorder(
        laid=laid,
        folder=RECORDED,
        outputs=OUTPUTS,
        projections=PROJECTIONS,
        prepare=preparing(installed(scratch)),
        writers=WRITERS,
        tools=SUBPROCESSES,
    )
    cases = FrozenList(
        case
        for case in (*CASES, *BEHAVIOURS.values())
        if not chosen or case.record in chosen
    )
    names = record(
        recorder,
        cases=cases,
        scratch=scratch,
        run_check=check_run("typescript"),
    )
    _ = sys.stdout.write(f"recorded {len(names)} cases in {RECORDED}\n")
    rmtree(scratch)
    return 0
