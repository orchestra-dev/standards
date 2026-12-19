from pathlib import PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList, FrozenOrderedSet

from standards_typescript.rules.vitest_setup import declared

CONFIG: Final = PurePosixPath("vitest.config.ts")


@pytest.mark.parametrize(
    "source",
    FrozenList((
        'export default { test: { setupFiles: "./tests/recording.ts" } };',
        'export default { test: { "setupFiles": ["tests/recording.ts"] } };',
        'import { defineConfig } from "vitest/config"; export default defineConfig(() => ({ test: { setupFiles: ["./tests/recording.ts"] } }));',
        'import { defineConfig as configure } from "vitest/config"; export default configure(() => { return { test: { setupFiles: [new URL("tests/recording.ts", import.meta.url).href] } }; });',
        'export default { test: { projects: [{ root: "./tests", test: { setupFiles: "./recording.ts" } }] } };',
        'export default { root: "./tests", test: { setupFiles: "./recording.ts" } };',
        'export default { root: "./other", test: { setupFiles: new URL("tests/recording.ts", import.meta.url).href } };',
        'export default { test: { setupFiles: ["tests/recording.ts"].map((file) => new URL(file, import.meta.url).href) } };',
        'export default { test: { setupFiles: ["tests/recording.ts"].map(file => new URL(file, import.meta.url).href) } };',
    )),
)
def test_configured_paths_identify_the_setup_file(source: str) -> None:
    assert declared(CONFIG, text=source) == FrozenOrderedSet((
        PurePosixPath("tests/recording.ts"),
    ))


@pytest.mark.parametrize(
    "source",
    FrozenList((
        'const other = { test: { setupFiles: ["tests/recording.ts"] } }; export default {};',
        'export default { setupFiles: ["tests/recording.ts"] };',
        "export default { test: { setupFiles: [process.env.LIBRARIAN_VITEST_SETUP] } };",
        'export default { test: { setupFiles: ["tests/**/recording.ts"] } };',
        'export default { test: { setupFiles: ["../recording.ts"] } };',
        'export default { root: workDir(), test: { setupFiles: "tests/recording.ts" } };',
        'export default { test: { setupFiles: ["tests/recording.ts"], ...options } };',
        'export default { test: { projects: ["./tests/vitest.config.ts"] } };',
        'import { defineConfig } from "vitest/config"; export default defineConfig(() => { if (development) { return {}; } return { test: { setupFiles: "tests/recording.ts" } }; });',
        'import { defineConfig } from "other"; export default defineConfig({ test: { setupFiles: "tests/recording.ts" } });',
        'export default { test: { setupFiles: ["tests/recording.ts"].map((file) => new URL(other, import.meta.url).href) } };',
        "export default { test: { setupFiles: files.map((file) => new URL(file, import.meta.url).href) } };",
        'export default { test: { setupFiles: ["tests/recording.ts"].map(async file => new URL(file, import.meta.url).href) } };',
        'export default { test: { setupFiles: ["tests/recording.ts"].map((file) => { file = other; return new URL(file, import.meta.url).href; }) } };',
    )),
)
def test_ambiguous_configuration_grants_no_setup_role(source: str) -> None:
    assert declared(CONFIG, text=source) == FrozenOrderedSet()
