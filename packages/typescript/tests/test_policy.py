from json import dumps
from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
from checks.rules.repository.policy import Policy, paths
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import entry, lines, load, posix_paths
from std.collections import FrozenList, FrozenOrderedDict

from standards_typescript.rules.drift import TYPESCRIPT
from tests.texts import policy_run
from tests.web_fixtures import web_fixture

STD: Final = "C:/standards"
UNTRACKED: Final = (
    "path matches no tracked file; fix: point the path at a tracked file,"
    " or remove the entry"
)
STALE: Final = "matches no drift; fix: remove the entry"


def test_policy_rejects_an_oxlint_exception_for_no_tracked_file() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.ts", rule="lint/eslint/no-bitwise")
        + entry("gone/*.ts", rule="lint/typescript/no-floating-promises"),
    })
    outcome = policy_run(
        Policy(
            configuration=TYPESCRIPT,
            standards=STD,
            files=posix_paths(("src/a.ts",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        (
            "exceptions.toml (gone/*.ts, lint/typescript/no-floating-promises):"
            f" {UNTRACKED}"
        ),
        "Found 1 issues",
    )


RESOLVED: Final = FrozenOrderedDict.of({
    "oxlint.config.ts": "/logs/project.json",
    "config/oxlint.config.ts": "/logs/standard.json",
})


def test_paths_list_the_resolved_configs() -> None:
    policy = Policy(
        configuration=TYPESCRIPT,
        standards=STD,
        files=posix_paths(("a.ts",)),
        resolved=RESOLVED,
    )
    found = paths(policy, exceptions=load(None))
    assert found[-2:] == (
        PurePosixPath("/logs/project.json"),
        PurePosixPath("/logs/standard.json"),
    )
    assert PurePosixPath("a.ts") in found


def test_policy_reports_drift_between_resolved_oxlint_configs() -> None:
    texts = FrozenOrderedDict.of({
        "oxlint.config.ts": (
            web_fixture(
                "test_policy/policy-reports-drift-between-resolved-oxlint-configs-oxlint-config.ts"
            )
        ),
        "/logs/project.json": '{"rules": {"no-bitwise": "warn"}}',
        "/logs/standard.json": '{"rules": {"no-bitwise": "deny"}}',
    })
    outcome = policy_run(
        Policy(
            configuration=TYPESCRIPT,
            standards=STD,
            files=FrozenList(),
            resolved=RESOLVED,
        ),
        texts,
    )
    first_line, *_ = lines(outcome)
    assert first_line == (
        "oxlint.config.ts: rules.eslint/no-bitwise is `warn`, weaker than"
        " `deny`; fix: set it to `deny`, or, if it can't apply, a"
        " `drift:rules.eslint/no-bitwise` exception with its reason"
    )


def test_a_resolved_config_s_file_may_hold_an_equals_sign() -> None:
    resolved = FrozenOrderedDict.of({"oxlint.config.ts": "/logs/a=b.json"})
    policy = Policy(
        configuration=TYPESCRIPT,
        standards=STD,
        files=FrozenList(),
        resolved=resolved,
    )
    *_, last_path = paths(policy, exceptions=load(None))
    assert last_path == PurePosixPath("/logs/a=b.json")


def test_policy_ignores_attributes_outside_rust() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.ts", rule="lint/style/noVar"),
        "a.ts": '#[expect(clippy::a, reason = "x")]\n',
    })
    outcome = policy_run(
        Policy(
            configuration=TYPESCRIPT,
            standards=STD,
            files=posix_paths(("a.ts",)),
        ),
        texts,
    )
    assert outcome == Outcome(
        lines=FrozenList(("All checks passed",)),
        status=0,
    )


KNIP_FILES: Final = ("src/a.ts", "src/cli.ts", "packages/core/src/main.ts")


def knip_findings(config: object, exceptions: str = "") -> FrozenList[str]:
    texts = FrozenOrderedDict.of({
        "knip.json": dumps(config, default=dict),
        "exceptions.toml": exceptions,
    })
    return lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(KNIP_FILES),
            ),
            texts,
        ),
    )


def test_a_knip_negation_fails_exceptions_naming_its_key_and_pattern() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "ignore": FrozenList(("!src/**",)),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({
                    "ignoreFiles": FrozenList(("!test/**",)),
                }),
            }),
        }),
    )
    first, second, _ = found
    assert first.startswith("knip.json: ignore negates `!src/**`")
    assert second.startswith(
        "knip.json: workspaces.packages/core.ignoreFiles negates `!test/**`",
    )
    assert_lines_name_the_fix(found[1:2])


def test_a_knip_project_fails_exceptions_naming_its_pattern() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "project": FrozenList(("src/index.ts!",)),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({"project": "lib/**!"}),
            }),
        }),
    )
    first, second, _ = found
    assert first.startswith("knip.json: project sets `src/index.ts!`")
    assert second.startswith(
        "knip.json: workspaces.packages/core.project sets `lib/**!`",
    )


def test_a_knip_entry_with_a_wildcard_fails_exceptions_naming_it() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "entry": FrozenList(("src/**/*.ts!", "src/cli.ts!")),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({
                    "entry": FrozenList(("src/main.{ts,tsx}",)),
                }),
            }),
        }),
    )
    first, second, _ = found
    assert first.startswith("knip.json: entry has the wildcard `src/**/*.ts!`")
    workspace = "knip.json: workspaces.packages/core.entry"
    assert second.startswith(
        f"{workspace} has the wildcard `src/main.{{ts,tsx}}`",
    )


DEAD_ENTRY: Final = (
    "knip.json: entry lacks `!` on `src/dead.ts`, which takes files out"
    " of the dead-code checks; fix: end it in `!`"
)


def test_a_knip_entry_without_a_production_suffix_fails_exceptions() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "entry": FrozenList(("src/dead.ts", "src/cli.ts!")),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({"entry": "src/main.ts"}),
            }),
        }),
    )
    first, second, _ = found
    assert first.startswith(DEAD_ENTRY)
    assert second.startswith(
        "knip.json: workspaces.packages/core.entry lacks `!` on `src/main.ts`",
    )


def test_a_knip_production_entry_naming_one_file_passes_exceptions() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "entry": FrozenList(("src/cli.ts!",)),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({
                    "entry": "src/main.ts!"
                }),
            }),
        }),
    )
    assert found == ("All checks passed",)


def test_a_knip_entry_naming_no_listed_file_fails_exceptions_naming_it() -> (
    None
):
    found = knip_findings(
        FrozenOrderedDict.of({
            "entry": FrozenList(("src/hidden.ts!",)),
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({"entry": "src/cli.ts!"}),
            }),
        }),
    )
    first, second, _ = found
    assert first.startswith(
        "knip.json: entry names the unlisted file `src/hidden.ts!`",
    )
    workspace = "knip.json: workspaces.packages/core.entry"
    assert second.startswith(
        f"{workspace} names the unlisted file `src/cli.ts!`",
    )


def test_a_pnpm_workspace_fails_exceptions_naming_it() -> None:
    texts = FrozenOrderedDict.of({"knip.json": "{}", "exceptions.toml": ""})
    files = (*KNIP_FILES, "pnpm-workspace.yaml")
    found = lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(files),
            ),
            texts,
        ),
    )
    first, _ = found
    assert first.startswith("pnpm-workspace.yaml: declares pnpm workspaces")


def test_an_unused_exception_no_longer_allows_a_knip_negation() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({"project": FrozenList(("!src/**!",))}),
        entry("src/**", rule="unused"),
    )
    first, *_ = found
    assert first.startswith("knip.json: project negates `!src/**!`")


def test_a_workspace_knip_ignore_fails_exceptions_naming_it() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({
                    "ignore": FrozenList(("src/generated/**",)),
                }),
            }),
        }),
    )
    first, _ = found
    assert first.startswith(
        "knip.json: workspaces.packages/core.ignore sets `src/generated/**`",
    )


def test_a_knip_rule_turning_an_issue_type_off_fails_exceptions() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "rules": FrozenOrderedDict.of({"exports": "off"})
        }),
    )
    first, _ = found
    assert first.startswith('knip.json: rules sets `{"exports": "off"}`')


def test_every_knip_key_but_entry_fails_exceptions() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({
            "$schema": "https://unpkg.com/knip@6/schema.json",
            "ignoreDependencies": FrozenList(("left-pad",)),
            "ignoreExportsUsedInFile": True,
            "vitest": False,
            "workspaces": FrozenOrderedDict.of({
                "packages/core": FrozenOrderedDict.of({
                    "entry": "src/main.ts!",
                    "paths": EMPTY_MAPPING,
                }),
            }),
        }),
    )
    assert [
        prefix
        for prefix, _, _ in (line.partition(" sets ") for line in found[:-1])
    ] == [
        "knip.json: ignoreDependencies",
        "knip.json: ignoreExportsUsedInFile",
        "knip.json: vitest",
        "knip.json: workspaces.packages/core.paths",
    ]


def test_a_named_unused_exception_on_a_typescript_path_fails_exceptions() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/*", rule="unused") + 'names = ["kept"]\n',
    })
    found = lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(KNIP_FILES),
            ),
            texts,
        ),
    )
    first, *_ = found
    assert first.startswith("exceptions.toml (src/*, unused): names items")
    assert "src/a.ts" in first


MANIFESTS: Final = ("package.json", "packages/web/package.json")


def listed_findings(pattern: str, binaries: str) -> FrozenList[str]:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry(pattern, rule="unused")
        + f"binaries = {binaries}\n",
    })
    return lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(MANIFESTS),
            ),
            texts,
        ),
    )


def test_binaries_on_one_package_json_pass_exceptions() -> None:
    found = listed_findings("packages/web/package.json", '["wasm-pack"]')
    assert found == ("All checks passed",)


def test_binaries_on_a_package_json_pattern_fail() -> None:
    found = listed_findings("**/package.json", '["wasm-pack"]')
    first, *_ = found
    assert first == (
        "exceptions.toml (**/package.json, unused): lists a package.json's"
        " binaries and dependencies, which knip ignores in one workspace,"
        " and its path covers `package.json`, `packages/web/package.json`;"
        " fix: point the path at one package.json"
    )


def test_a_binary_knip_would_read_as_a_pattern_fails_exceptions() -> None:
    found = listed_findings("package.json", '["wasm-*"]')
    first, *_ = found
    assert first == (
        "exceptions.toml (package.json, unused): lists `wasm-*`, which knip"
        " reads as a pattern; fix: name the binary or dependency exactly"
    )


def test_names_on_a_package_json_fail_exceptions() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("package.json", rule="unused")
        + 'names = ["cargo"]\n',
    })
    first, *_ = lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(MANIFESTS),
            ),
            texts,
        ),
    )
    assert first.startswith(
        "exceptions.toml (package.json, unused): names items",
    )


def test_a_tracked_file_git_ignores_fails_exceptions_naming_it() -> None:
    files = FrozenList(("src/dead.ts",))
    policy = Policy(
        configuration=TYPESCRIPT,
        standards=STD,
        files=posix_paths(files),
        ignored=files,
    )
    outcome = policy_run(
        policy,
        FrozenOrderedDict.of({
            "src/dead.ts": web_fixture(
                "test_policy/a-tracked-file-git-ignores-fails-exceptions-naming-it-dead.ts"
            )
        }),
    )
    assert lines(outcome) == (
        (
            "src/dead.ts: git ignores this tracked file, which hides it from"
            " the checks; fix: stop ignoring it, or remove it from git"
        ),
        "Found 1 issues",
    )


def test_a_drift_exception_no_longer_allows_a_knip_ignore() -> None:
    found = knip_findings(
        FrozenOrderedDict.of({"ignore": FrozenList(("src/a.ts",))}),
        entry("knip.json", rule="drift:ignore:src/a.ts"),
    )
    assert found == (
        f"exceptions.toml (knip.json, drift:ignore:src/a.ts): {STALE}",
        (
            "knip.json: ignore sets `src/a.ts`, which takes files out of the"
            " dead-code checks; fix: remove it, or, if they must stay out, an"
            " `unused` exception for them with its reason"
        ),
        "Found 2 issues",
    )
    assert_lines_name_the_fix(found[1:2])


def test_a_drift_exception_no_longer_allows_a_pnpm_workspace() -> None:
    texts = FrozenOrderedDict.of({
        "knip.json": "{}",
        "exceptions.toml": entry("**", rule="drift:pnpm-workspace.yaml"),
    })
    files = (*KNIP_FILES, "pnpm-workspace.yaml")
    found = lines(
        policy_run(
            Policy(
                configuration=TYPESCRIPT,
                standards=STD,
                files=posix_paths(files),
            ),
            texts,
        ),
    )
    first, second, _ = found
    assert first == (
        f"exceptions.toml (**, drift:pnpm-workspace.yaml): {STALE}"
    )
    assert second.startswith("pnpm-workspace.yaml: declares pnpm workspaces")


@pytest.mark.parametrize("rule", FrozenList(("comment", "record-format")))
def test_clean_source_reports_its_stale_policy_exception(rule: str) -> None:
    outcome = policy_run(
        Policy(
            configuration=TYPESCRIPT,
            standards=STD,
            files=posix_paths(("a.ts",)),
        ),
        FrozenOrderedDict.of({
            "exceptions.toml": entry("a.ts", rule=rule),
            "a.ts": web_fixture(
                "test_policy/clean-source-reports-its-stale-policy-exception-a.ts"
            ),
        }),
    )
    assert outcome.lines == (
        f"exceptions.toml (a.ts, {rule}): matches no finding; fix: remove the entry",
        "Found 1 issues",
    )
