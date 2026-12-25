from pathlib import Path
from typing import Final
from zipfile import ZipFile
lazy from collections.abc import Iterable

from standards_testkit.helpers import STANDARDS
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from checks.base.pin_files import PIN_FILES
from checks.runtime.process import run


def verify_payload(
    wheels: OrderedSequence[Path],
    name: str,
    *,
    sources: Iterable[tuple[str, Path]],
) -> None:
    (wheel,) = (path for path in wheels if path.name.startswith(f"{name}-"))
    with ZipFile(wheel) as archive:
        for installed, original in sources:
            assert archive.read(installed) == original.read_bytes(), installed


def test_the_wheels_include_the_shipped_configuration(tmp_path: Path) -> None:
    built = run(
        "uv",
        "build",
        "--wheel",
        "--all-packages",
        "--out-dir",
        str(tmp_path),
        cwd=str(STANDARDS),
    )
    assert built.returncode == 0, built.stderr
    wheels = FrozenList(tmp_path.glob("*.whl"))
    verify_payload(
        wheels,
        "checks",
        sources=(
            ("checks/jscpd.json", STANDARDS / "checks/src/checks/jscpd.json"),
            *(
                (
                    f"checks/runtime/{name}",
                    STANDARDS / "checks/src/checks/runtime" / name,
                )
                for name in ("syntax.wasm.gz", "syntax.licenses.gz")
            ),
            *((f"checks/pins/{name}", STANDARDS / name) for name in PIN_FILES),
        ),
    )
    for language, paths in CONFIGS.items():
        name = f"standards_{language}"
        folder = STANDARDS / "packages" / language / "src" / name
        verify_payload(
            wheels,
            name,
            sources=((f"{name}/{path}", folder / path) for path in paths),
        )


CONFIGS: Final = FrozenOrderedDict.of({
    "cli": FrozenOrderedSet((
        "arguments.py",
        "declarations.py",
        "schema.py",
        "py.typed",
    )),
    "python": FrozenOrderedSet((
        "config/pyproject.toml",
        "config/rules/sgconfig.yml",
        "config/rules-core/sgconfig.yml",
    )),
    "rust": FrozenOrderedSet((
        "config/Cargo.fragment.toml",
        "config/resolved/main.rs",
        "config/resolved/enums.rs",
        "config/resolved/numeric.rs",
        "config/resolved/operations.rs",
        "config/resolved/ordinals.rs",
        "config/resolved/serialized.rs",
        "config/clippy.toml",
        "config/mutants.toml",
        "config/rustfmt.toml",
        "config/rules/sgconfig.yml",
        "config/rules/utils/in-test.yml",
        "config/rules-core/sgconfig.yml",
        "config/rules-core/rules/core-no-async.yml",
    )),
    "typescript": FrozenOrderedSet((
        "config/.oxfmtrc.json",
        "config/knip-hints.config.mjs",
        "config/oxlint.config.ts",
        "config/rules/sgconfig.yml",
        "config/shell/oxlint-run.config.mjs",
        "config/shell/package-version.ts",
        "config/fixtures/web-templates/vitest-profile.ts",
        "config/stryker.config.json",
        "config/tools/package.json",
        "config/tools/package-lock.json",
        "config/tsconfig.base.json",
        "config/vitest.config.ts",
        "config/vitest.fast-check.projects.ts",
        "config/vitest.fast-check.setup.ts",
        "config/vitest.setup.ts",
    )),
})
