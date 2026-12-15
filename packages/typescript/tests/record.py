import sys
from os import link
from pathlib import Path
from shutil import copytree, ignore_patterns, rmtree
from tempfile import mkdtemp
from typing import Final
lazy from collections.abc import Callable

from checks.runtime.process import SUBPROCESSES, run
from standards_testkit.recordings import Recorder, check_run, record
from standards_typescript.languages import typescript
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.collections import ReadableSequence
lazy from checks.base.pins import PinName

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


def main(chosen: ReadableSequence[str]) -> int:
    scratch = Path(mkdtemp(prefix="recorded."))
    recorder = Recorder(
        laid=laid,
        folder=RECORDED,
        outputs=OUTPUTS,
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
