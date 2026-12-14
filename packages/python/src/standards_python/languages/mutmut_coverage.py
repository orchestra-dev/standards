import json
lazy from pathlib import Path

lazy from checks.base.mutation import MutationPlan

from standards_python.languages.mutmut_coverage_runner import VERSION, Coverage


def mutation_coverage(plan: MutationPlan, *, path: Path) -> str | None:
    if not plan.coverage:
        return None
    document: Coverage = {
        "version": VERSION,
        "tests": {
            key: list(tests)
            for key, tests in plan.coverage.items()
            if key not in plan.kept
        },
    }
    _ = path.write_text(json.dumps(document), encoding="utf-8")
    return str(path.resolve())
