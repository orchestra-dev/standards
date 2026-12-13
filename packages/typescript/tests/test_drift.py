from json import dumps
from pathlib import PurePosixPath
from re import search
from typing import Final
lazy from collections.abc import Mapping

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
from standards_testkit.drift import Drift, issues, refused
from standards_testkit.helpers import entry, load, ok
from standards_testkit.snapshots import Snapshots
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok
lazy from checks.base.exceptions import Exceptions, Issue

from standards_typescript.rules.config import OxlintConfig, OxlintInspection
from standards_typescript.rules.drift import (
    oxlint_validate,
    printed,
    typescript_drift,
    typescript_wanted,
    vitest_runs,
)
from tests.texts import DECODERS, refusal

snapshot: Final = Snapshots(decoders=DECODERS, want=typescript_wanted)


STANDARD_OXLINT_SOURCE: Final = """import cloudflare from "@cloudflare/oxlint-config";

export default defineConfig({ extends: [cloudflare] });
"""
EXTENDING: Final = """import standard from "#standards/oxlint";
import { defineConfig } from "oxlint";

export default defineConfig({
	extends: [standard],
	rules: { "react/jsx-max-depth": "error" },
});
"""
OX_PLUGINS: Final = ("typescript", "react", "jsx-a11y")
OX_RESTRICTED_GLOBALS: Final = FrozenList((
    "deny",
    FrozenOrderedDict({"name": "process", "message": "ambient"}),
    FrozenOrderedDict({"name": "fetch", "message": "boundary"}),
))
OX_RULES: Final = FrozenOrderedDict({
    "no-bitwise": "deny",
    "no-console": "warn",
    "typescript/no-explicit-any": FrozenList((
        "deny",
        FrozenOrderedDict({"fixToUnknown": False}),
    )),
    "react/rules-of-hooks": "deny",
    "jsx_a11y/alt-text": "deny",
    "no-magic-numbers": "deny",
    "no-restricted-globals": OX_RESTRICTED_GLOBALS,
    "no-restricted-imports": FrozenList((
        "deny",
        FrozenOrderedDict({
            "paths": FrozenList((
                FrozenOrderedDict({"name": "lodash", "message": "x"}),
                "fs",
            )),
        }),
    )),
})
OX_OVERRIDES: Final = FrozenList((
    FrozenOrderedDict({
        "files": FrozenList(("**/*.test.ts",)),
        "env": None,
        "globals": None,
        "plugins": None,
        "rules": FrozenOrderedDict({"no-magic-numbers": "allow"}),
    }),
))
STANDARD_OXLINT: Final[Mapping[str, object]] = FrozenOrderedDict({
    "plugins": OX_PLUGINS,
    "categories": FrozenOrderedDict({"correctness": "deny", "style": "deny"}),
    "rules": FrozenOrderedDict({**OX_RULES}),
    "overrides": OX_OVERRIDES,
    "options": FrozenOrderedDict({
        "typeAware": True,
        "respectEslintDisableDirectives": False,
    }),
    "ignorePatterns": FrozenList(),
})
STANDARD_TSCONFIG: Final = dumps(
    FrozenOrderedDict({
        "compilerOptions": FrozenOrderedDict({
            "strict": True,
            "noImplicitAny": True,
            "target": "x",
        }),
    }),
    default=dict,
)
STANDARD_STRYKER: Final = dumps(
    FrozenOrderedDict({"mutate": FrozenList(("src/**", "!src/**/*.test.ts"))}),
    default=dict,
)
TYPESCRIPT_STANDARDS: Final = FrozenOrderedDict({
    "packages/typescript/config/oxlint.config.ts": STANDARD_OXLINT_SOURCE,
    "packages/typescript/config/tsconfig.base.json": STANDARD_TSCONFIG,
    "packages/typescript/config/stryker.config.json": STANDARD_STRYKER,
    "packages/typescript/config/vitest.config.ts": (
        "const modes = {\n"
        "\tfast: { runs: 10 },\n"
        "\tfull: {runs:1000},\n"
        "\tmutation: { runs: 10, seed: 42 },\n"
        "} as const;\n"
    ),
})
KEPT_RUNS: Final = (
    "fast: { runs: 10 }, full: { runs: 1000 }, mutation: { runs: 10, seed: 42 }"
)
OXLINT: Final = "oxlint.config.ts"
OXLINT_CONFIG: Final = PurePosixPath(OXLINT)
NOT_EXTENDED: Final = Drift(
    OXLINT_CONFIG,
    "extends",
    (
        "oxlint.config.ts doesn't extend the standard's; fix: import it from"
        " `#standards/oxlint` and list it in `extends`"
    ),
)


def validated(
    inspection: OxlintInspection,
    *,
    exceptions: Exceptions,
) -> Outcome:
    return ok(oxlint_validate(Ok(inspection), exceptions=exceptions))


def oxlint_drift_of(
    source: str,
    project: Mapping[str, object],
    *,
    extends: bool = True,
) -> FrozenList[Issue]:
    files = FrozenOrderedDict({OXLINT: source, "vitest.config.ts": KEPT_RUNS})
    resolved = FrozenOrderedDict({
        OXLINT: dumps(FrozenOrderedDict({**project}), default=dict),
        f"{OXLINT}#inspection": dumps(
            FrozenOrderedDict({"extendsStandard": extends}),
            default=dict,
        ),
        "packages/typescript/config/oxlint.config.ts": dumps(
            FrozenOrderedDict({**STANDARD_OXLINT}),
            default=dict,
        ),
    })
    return ok(
        typescript_drift(snapshot(files, TYPESCRIPT_STANDARDS, (), resolved)),
    )


def test_typescript_project_matching_the_standard_has_no_drift() -> None:
    project = FrozenOrderedDict({
        OXLINT: EXTENDING,
        "tsconfig.json": dumps(
            FrozenOrderedDict({
                "compilerOptions": FrozenOrderedDict({"noImplicitAny": True}),
            }),
            default=dict,
        ),
        "stryker.config.json": STANDARD_STRYKER,
        "knip.json": dumps(
            FrozenOrderedDict({"entry": FrozenList(("src/cli.ts!",))}),
            default=dict,
        ),
        "vitest.config.ts": KEPT_RUNS,
    })
    resolved = FrozenOrderedDict({
        OXLINT: dumps(FrozenOrderedDict({**STANDARD_OXLINT}), default=dict),
        "packages/typescript/config/oxlint.config.ts": dumps(
            FrozenOrderedDict({**STANDARD_OXLINT}),
            default=dict,
        ),
    })
    files = (*project, "src/cli.ts")
    found = typescript_drift(
        snapshot(project, TYPESCRIPT_STANDARDS, files, resolved),
    )
    assert ok(found) == ()


def test_an_oxlint_config_that_only_adds_or_raises_rules_has_no_drift() -> None:
    raised = FrozenOrderedDict({**STANDARD_OXLINT}) | FrozenOrderedDict({
        "plugins": FrozenList((*OX_PLUGINS, "promise")),
        "categories": FrozenOrderedDict({
            "correctness": "deny",
            "style": "deny",
            "perf": "deny",
        }),
        "rules": FrozenOrderedDict({**OX_RULES})
        | FrozenOrderedDict({
            "no-console": "deny",
            "react/jsx-max-depth": FrozenList((
                "deny",
                FrozenOrderedDict({"max": 3}),
            )),
            "nursery-rule": "allow",
            "no-restricted-globals": FrozenList((
                *OX_RESTRICTED_GLOBALS,
                FrozenOrderedDict({"name": "window", "message": "x"}),
            )),
        }),
        "overrides": FrozenList((
            *OX_OVERRIDES,
            FrozenOrderedDict({
                "files": FrozenList(("src/**",)),
                "rules": FrozenOrderedDict({
                    "no-console": "deny",
                    "nursery-rule": "allow",
                }),
            }),
        )),
    })
    assert oxlint_drift_of(EXTENDING, raised) == ()


def test_an_oxlint_config_that_weakens_every_check() -> None:
    weak = FrozenOrderedDict({
        "plugins": FrozenList(("typescript",)),
        "categories": FrozenOrderedDict({"style": "warn"}),
        "rules": FrozenOrderedDict({
            "no-bitwise": "warn",
            "no-console": "warn",
            "typescript/no-explicit-any": FrozenList((
                "allow",
                FrozenOrderedDict({"fixToUnknown": False}),
            )),
            "no-magic-numbers": "deny",
            "no-restricted-globals": FrozenList(("deny", "process")),
            "no-restricted-imports": FrozenList((
                "deny",
                FrozenOrderedDict({"paths": FrozenList(("fs",))}),
            )),
        }),
        "overrides": FrozenList((
            *OX_OVERRIDES,
            FrozenOrderedDict({
                "files": FrozenList(("src/**", "lib/**")),
                "rules": FrozenOrderedDict({"no-bitwise": "allow"}),
            }),
            FrozenOrderedDict({
                "files": FrozenList(("x/**",)),
                "rules": FrozenOrderedDict({"no-bitwise": "deny"}),
            }),
        )),
        "options": FrozenOrderedDict({
            "typeAware": False,
            "respectEslintDisableDirectives": False,
        }),
        "ignorePatterns": FrozenList(("gen/**",)),
    })
    restricted = "rules.eslint/no-restricted"
    assert oxlint_drift_of(
        STANDARD_OXLINT_SOURCE + "\n",
        weak,
        extends=False,
    ) == issues(
        NOT_EXTENDED,
        Drift(
            OXLINT_CONFIG,
            "categories.correctness",
            "categories.correctness is `off`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            "categories.style",
            "categories.style is `warn`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            "rules.eslint/no-bitwise",
            "rules.eslint/no-bitwise is `warn`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            "rules.typescript/no-explicit-any",
            "rules.typescript/no-explicit-any is `allow`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            "rules.react-hooks/rules-of-hooks",
            "rules.react-hooks/rules-of-hooks is `off`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            "rules.jsx-a11y/alt-text",
            "rules.jsx-a11y/alt-text is `off`, weaker than `deny`; fix: set it to `deny`",
        ),
        Drift(
            OXLINT_CONFIG,
            f"{restricted}-globals:fetch",
            f"{restricted}-globals lacks `fetch`; fix: add `fetch` to {restricted}-globals",
        ),
        Drift(
            OXLINT_CONFIG,
            f"{restricted}-imports:lodash",
            f"{restricted}-imports lacks `lodash`; fix: add `lodash` to {restricted}-imports",
        ),
        Drift(
            OXLINT_CONFIG,
            "overrides.src/**,lib/**.eslint/no-bitwise",
            "override for src/**,lib/** sets eslint/no-bitwise to `allow`; fix: remove eslint/no-bitwise from that override",
        ),
        Drift(
            OXLINT_CONFIG,
            "options.typeAware",
            "options.typeAware is `false`, not `true`; fix: set it to `true`",
        ),
        Drift(
            OXLINT_CONFIG,
            "ignorePatterns:gen/**",
            "ignorePatterns adds `gen/**`; fix: remove `gen/**` from ignorePatterns",
        ),
    )


def resolved_drift(
    standard: Mapping[str, object],
    project: Mapping[str, object],
) -> FrozenList[Issue]:
    files = FrozenOrderedDict({
        OXLINT: EXTENDING,
        "vitest.config.ts": KEPT_RUNS,
    })
    resolved = FrozenOrderedDict({
        OXLINT: dumps(FrozenOrderedDict({**project}), default=dict),
        "packages/typescript/config/oxlint.config.ts": dumps(
            FrozenOrderedDict({**standard}),
            default=dict,
        ),
    })
    return ok(
        typescript_drift(snapshot(files, TYPESCRIPT_STANDARDS, (), resolved)),
    )


def test_an_oxlint_config_weakening_a_scoped_plugins_rule() -> None:
    found = resolved_drift(
        FrozenOrderedDict({
            "rules": FrozenOrderedDict({"@nkzw/no-instanceof": "deny"}),
        }),
        FrozenOrderedDict({
            "rules": FrozenOrderedDict({"@nkzw/no-instanceof": "allow"}),
        }),
    )
    assert found == issues(
        Drift(
            OXLINT_CONFIG,
            "rules.@nkzw/no-instanceof",
            "rules.@nkzw/no-instanceof is `allow`, weaker than `deny`; fix: set it to `deny`",
        ),
    )


def test_a_rule_the_standard_warns_on_is_weakened_by_leaving_it_out() -> None:
    standard = FrozenOrderedDict({
        "rules": FrozenOrderedDict({
            "no-console": "warn",
            "no-debugger": "off",
        }),
    })
    assert resolved_drift(
        standard,
        FrozenOrderedDict({"rules": EMPTY_MAPPING}),
    ) == issues(
        Drift(
            OXLINT_CONFIG,
            "rules.eslint/no-console",
            "rules.eslint/no-console is `off`, weaker than `warn`; fix: set it to `warn`",
        ),
    )


def test_an_override_turning_off_a_rule_the_standard_warns_on() -> None:
    standard = FrozenOrderedDict({
        "rules": FrozenOrderedDict({"no-console": "warn"}),
    })
    project = standard | FrozenOrderedDict({
        "overrides": FrozenList((
            FrozenOrderedDict({
                "files": FrozenList(("src/**",)),
                "rules": FrozenOrderedDict({"no-console": "off"}),
            }),
        )),
    })
    assert resolved_drift(standard, project) == issues(
        Drift(
            OXLINT_CONFIG,
            "overrides.src/**.eslint/no-console",
            "override for src/** sets eslint/no-console to `off`; fix: remove eslint/no-console from that override",
        ),
    )


def test_a_malformed_override_glob_is_refused() -> None:
    project = FrozenOrderedDict({
        "overrides": FrozenList((
            FrozenOrderedDict({
                "files": FrozenList(("./src/**",)),
                "rules": EMPTY_MAPPING,
            }),
        )),
    })
    assert resolved_drift(EMPTY_MAPPING, project) == refused((
        OXLINT_CONFIG.as_posix(),
        "overrides[0].files has `./src/**`, which has an empty, `.` or `..` segment; fix: write it as a relative glob",
    ))


def test_the_standard_s_own_ignore_patterns_are_no_drift() -> None:
    config = FrozenOrderedDict({"ignorePatterns": FrozenList(("dist/**",))})
    assert resolved_drift(config, config) == ()


@pytest.mark.parametrize(
    ("rule", "expected"),
    FrozenList((
        ("no-bitwise", "eslint/no-bitwise"),
        ("jsx_a11y/alt-text", "jsx-a11y/alt-text"),
        ("react/rules-of-hooks", "react-hooks/rules-of-hooks"),
        ("react/jsx-max-depth", "react/jsx-max-depth"),
        ("local/exhaustive-deps", "local/exhaustive-deps"),
        ("jsx_a11y/local/alt-text", "jsx_a11y/local/alt-text"),
    )),
)
def test_a_rule_is_named_as_oxlint_prints_it(rule: str, expected: str) -> None:
    assert printed(rule) == expected


def test_the_standard_oxlint_config_itself_has_no_drift() -> None:
    assert oxlint_drift_of(STANDARD_OXLINT_SOURCE, STANDARD_OXLINT) == ()


def test_an_oxlint_config_importing_the_standard_must_extend_it() -> None:
    source = (
        'import standard from "#standards/oxlint";\n'
        'import other from "./other.ts";\n\n'
        "export default { extends: [other], rules: standard.rules };\n"
    )
    assert oxlint_drift_of(source, STANDARD_OXLINT, extends=False) == issues(
        NOT_EXTENDED,
    )


def test_an_unresolved_oxlint_config_has_no_evidence_of_drift() -> None:
    project = FrozenOrderedDict({
        OXLINT: "export default {};\n",
        "vitest.config.ts": KEPT_RUNS,
    })
    found = typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS))
    assert ok(found) == ()


def test_a_project_without_a_vitest_config_runs_the_standard_s() -> None:
    assert (
        ok(typescript_drift(snapshot(EMPTY_MAPPING, TYPESCRIPT_STANDARDS)))
        == ()
    )


def test_a_vite_config_without_the_modes_runs_fewer_cases() -> None:
    project = FrozenOrderedDict({
        "vite.config.ts": "export default { test: {} };\n",
    })
    found = ok(typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS)))
    assert found == issues(
        Drift(
            PurePosixPath("vite.config.ts"),
            "arbitrary.fast",
            "arbitrary `fast` runs fewer than 10 cases; fix: set its runs to at least 10",
        ),
        Drift(
            PurePosixPath("vite.config.ts"),
            "arbitrary.full",
            "arbitrary `full` runs fewer than 1000 cases; fix: set its runs to at least 1000",
        ),
        Drift(
            PurePosixPath("vite.config.ts"),
            "arbitrary.mutation",
            "arbitrary `mutation` runs fewer than 10 cases; fix: set its runs to at least 10",
        ),
    )


def test_typescript_project_that_weakens_every_check() -> None:
    project = FrozenOrderedDict({
        "tsconfig.json": dumps(
            FrozenOrderedDict({
                "compilerOptions": FrozenOrderedDict({
                    "strict": False,
                    "noImplicitAny": False,
                    "target": False,
                }),
            }),
            default=dict,
        ),
        "stryker.config.json": dumps(
            FrozenOrderedDict({
                "mutate": FrozenList((
                    "src/**",
                    "!src/**/*.test.ts",
                    "!src/skip.ts",
                    "lib/**",
                )),
            }),
            default=dict,
        ),
        "knip.jsonc": dumps(
            FrozenOrderedDict({
                "ignore": FrozenList(("dist/**", "gen/**")),
                "ignoreDependencies": "lodash",
                "other": FrozenList(("x",)),
            }),
            default=dict,
        ),
        "vitest.config.ts": (
            "fast: { runs: 9 }, full: { runs: 5000 }, mutation: { runs: 10 }"
        ),
    })
    found = ok(typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS)))
    assert found == issues(
        Drift(
            PurePosixPath("tsconfig.json"),
            "compilerOptions.strict",
            "compilerOptions.strict is false; fix: set it to true",
        ),
        Drift(
            PurePosixPath("tsconfig.json"),
            "compilerOptions.noImplicitAny",
            "compilerOptions.noImplicitAny is false; fix: set it to true",
        ),
        Drift(
            PurePosixPath("stryker.config.json"),
            "mutate:!src/skip.ts",
            "mutate adds `!src/skip.ts`; fix: remove `!src/skip.ts` from mutate",
        ),
        Drift(
            PurePosixPath("vitest.config.ts"),
            "arbitrary.fast",
            "arbitrary `fast` runs fewer than 10 cases; fix: set its runs to at least 10",
        ),
    ) + refused(
        (
            "knip.jsonc",
            "ignore sets `dist/**`, which takes files out of the dead-code checks; fix: remove it, or, if they must stay out, an `unused` exception for them with its reason",
        ),
        (
            "knip.jsonc",
            "ignore sets `gen/**`, which takes files out of the dead-code checks; fix: remove it, or, if they must stay out, an `unused` exception for them with its reason",
        ),
        (
            "knip.jsonc",
            "ignoreDependencies sets `lodash`, which takes files out of the dead-code checks; fix: remove it, or, if they must stay out, an `unused` exception for them with its reason",
        ),
        (
            "knip.jsonc",
            "other sets `x`, which takes files out of the dead-code checks; fix: remove it, or, if they must stay out, an `unused` exception for them with its reason",
        ),
    )


def test_typescript_strict_off_without_a_standard_flag() -> None:
    standards = FrozenOrderedDict({**TYPESCRIPT_STANDARDS}) | FrozenOrderedDict({
        "packages/typescript/config/tsconfig.base.json": dumps(
            FrozenOrderedDict({"compilerOptions": EMPTY_MAPPING}),
            default=dict,
        ),
    })
    project = FrozenOrderedDict({
        "tsconfig.json": dumps(
            FrozenOrderedDict({
                "compilerOptions": FrozenOrderedDict({"strict": False}),
            }),
            default=dict,
        ),
        "vitest.config.ts": KEPT_RUNS,
    })
    assert ok(typescript_drift(snapshot(project, standards))) == issues(
        Drift(
            PurePosixPath("tsconfig.json"),
            "compilerOptions.strict",
            "compilerOptions.strict is false; fix: set it to true",
        ),
    )


def test_compiler_flags_in_a_commented_tsconfig_are_checked() -> None:
    project = FrozenOrderedDict({
        "tsconfig.json": '{// settings\n"compilerOptions":{"strict":false,},}',
    })
    found = typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS))
    assert ok(found) == issues(
        Drift(
            PurePosixPath("tsconfig.json"),
            "compilerOptions.strict",
            "compilerOptions.strict is false; fix: set it to true",
        ),
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        (
            "fast: { runs: 12 }, full: {runs:3, seed: 1}",
            FrozenOrderedDict({"fast": 12, "full": 3}),
        ),
        ("mutation: { seed: 42, runs: 4 }", FrozenOrderedDict({"mutation": 4})),
        ("fast: { seed: 4 }, full: 3", EMPTY_MAPPING),
        ("", EMPTY_MAPPING),
    )),
)
def test_vitest_runs(text: str, expected: Mapping[str, int]) -> None:
    assert vitest_runs(text) == expected


def test_typescript_knip_json_is_checked() -> None:
    project = FrozenOrderedDict({
        "knip.json": dumps(
            FrozenOrderedDict({"ignore": FrozenList(("gen/**",))}),
            default=dict,
        ),
        "vitest.config.ts": KEPT_RUNS,
    })
    found = typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS))
    assert ok(found) == refused((
        "knip.json",
        "ignore sets `gen/**`, which takes files out of the dead-code checks; fix: remove it, or, if they must stay out, an `unused` exception for them with its reason",
    ))


def test_a_stryker_config_that_mutates_in_place_is_refused() -> None:
    project = FrozenOrderedDict({
        "stryker.config.json": dumps(
            FrozenOrderedDict({"inPlace": True}),
            default=dict,
        ),
        "vitest.config.ts": KEPT_RUNS,
    })
    found = typescript_drift(snapshot(project, TYPESCRIPT_STANDARDS))
    assert ok(found) == refused((
        "stryker.config.json",
        "inPlace is true, so Stryker writes its mutants over the part's sources in the worktree; fix: remove inPlace, so Stryker mutates a copy in its sandbox",
    ))


@pytest.mark.parametrize(
    ("stage", "config", "setting"),
    FrozenList((
        (
            "project",
            FrozenOrderedDict({
                "rules": FrozenOrderedDict({"no-console": "mistyped"}),
            }),
            "rules.no-console",
        ),
        (
            "standard",
            FrozenOrderedDict({
                "categories": FrozenOrderedDict({"style": "mistyped"}),
            }),
            "categories.style",
        ),
        (
            "project",
            FrozenOrderedDict({
                "overrides": FrozenList((
                    FrozenOrderedDict({
                        "files": FrozenList(("src/**",)),
                        "rules": FrozenOrderedDict({
                            "no-console": FrozenList(("mistyped",)),
                        }),
                    }),
                )),
            }),
            r"overrides\[0\].rules.no-console",
        ),
    )),
)
def test_oxlint_rejects_an_unknown_severity_naming_its_setting(
    stage: str,
    config: Mapping[str, object],
    setting: str,
) -> None:
    inspection = FrozenOrderedDict({
        "extendsStandard": True,
        stage: FrozenList((config,)),
    })
    resolved = FrozenOrderedDict({
        f"{OXLINT}#inspection": dumps(inspection, default=dict),
    })
    path = (
        OXLINT if stage == "project" else f"packages/typescript/config/{OXLINT}"
    )
    found = typescript_drift(
        snapshot(
            FrozenOrderedDict({OXLINT: EXTENDING}),
            TYPESCRIPT_STANDARDS,
            (),
            resolved,
        ),
    )
    assert search(f"^{path}: {setting}", refusal(found))


def test_a_pnpm_workspace_is_refused() -> None:
    files = ("package.json", "pnpm-workspace.yaml")
    found = typescript_drift(
        snapshot(EMPTY_MAPPING, TYPESCRIPT_STANDARDS, files),
    )
    assert ok(found) == refused((
        "pnpm-workspace.yaml",
        (
            "declares pnpm workspaces, which knip reads in place of package.json's,"
            " though the standard is npm-only; fix: remove it, and list the"
            " workspaces in package.json"
        ),
    ))


def test_a_strict_flag_that_is_no_boolean_is_refused() -> None:
    standards = FrozenOrderedDict({**TYPESCRIPT_STANDARDS}) | FrozenOrderedDict({
        "packages/typescript/config/tsconfig.base.json": dumps(
            FrozenOrderedDict({"compilerOptions": EMPTY_MAPPING}),
            default=dict,
        ),
    })
    project = FrozenOrderedDict({
        "tsconfig.json": dumps(
            FrozenOrderedDict({
                "compilerOptions": FrozenOrderedDict({"strict": 1}),
            }),
            default=dict,
        ),
    })
    assert (
        refusal(typescript_drift(snapshot(project, standards)))
        == "tsconfig.json: compilerOptions.strict must be a boolean"
    )


def test_an_oxlint_config_without_a_resolved_standard_is_held_to_none() -> None:
    files = FrozenOrderedDict({
        OXLINT: EXTENDING,
        "vitest.config.ts": KEPT_RUNS,
    })
    resolved = FrozenOrderedDict({
        OXLINT: dumps(
            FrozenOrderedDict({
                "rules": FrozenOrderedDict({"no-console": "allow"}),
            }),
            default=dict,
        ),
    })
    found = typescript_drift(
        snapshot(files, TYPESCRIPT_STANDARDS, (), resolved),
    )
    assert ok(found) == ()


@pytest.mark.parametrize(
    "side",
    FrozenList((OXLINT, f"packages/typescript/config/{OXLINT}")),
)
def test_a_resolved_oxlint_config_with_an_unknown_severity_is_named(
    side: str,
) -> None:
    files = FrozenOrderedDict({
        OXLINT: EXTENDING,
        "vitest.config.ts": KEPT_RUNS,
    })
    resolved = FrozenOrderedDict({
        OXLINT: "{}",
        f"packages/typescript/config/{OXLINT}": "{}",
    }) | FrozenOrderedDict({
        side: dumps(
            FrozenOrderedDict({
                "rules": FrozenOrderedDict({"no-console": "loud"}),
            }),
            default=dict,
        ),
    })
    found = typescript_drift(
        snapshot(files, TYPESCRIPT_STANDARDS, (), resolved),
    )
    assert refusal(found).startswith(f"{side}: rules.no-console")


EXTENDS: Final = (
    "oxlint.config.ts: oxlint.config.ts doesn't extend the standard's; fix:"
)


def test_oxlint_validate_fails_a_config_that_extends_no_standard() -> None:
    outcome = validated(
        OxlintInspection(extends_standard=False),
        exceptions=load(None),
    )
    assert outcome.status == 1
    (line,) = outcome.lines
    assert line.startswith(EXTENDS)


def test_oxlint_validate_passes_an_excepted_or_extending_config() -> None:
    excepted = load(entry("oxlint.config.ts", rule="drift:extends"))
    clean = Outcome(lines=FrozenList(), status=0)
    assert (
        validated(OxlintInspection(extends_standard=False), exceptions=excepted)
        == clean
    )
    assert (
        validated(
            OxlintInspection(extends_standard=True),
            exceptions=load(None),
        )
        == clean
    )


def test_oxlint_validate_names_the_standard_config_holding_a_bad_severity() -> (
    None
):
    bad = OxlintConfig(categories=FrozenOrderedDict({"style": "loud"}))
    inspection = OxlintInspection(extends_standard=True, standard=(bad,))
    assert refusal(
        oxlint_validate(Ok(inspection), exceptions=load(None)),
    ).startswith(
        "packages/typescript/config/oxlint.config.ts: categories.style",
    )


def test_oxlint_validate_holds_only_to_an_exception_for_its_rule_and_file() -> (
    None
):
    unextended = OxlintInspection(extends_standard=False)
    for exceptions in (
        entry("oxlint.config.ts", rule="drift:other"),
        entry("other.config.ts", rule="drift:extends"),
    ):
        outcome = validated(unextended, exceptions=load(exceptions))
        assert outcome.status == 1
