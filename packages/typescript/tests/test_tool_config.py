from json import dumps
from pathlib import PurePosixPath, PureWindowsPath
from re import search
from typing import Final

from checks.base.values import Outcome
from standards_testkit.helpers import entry, excepted, lines, ok
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.result import Err
from std.schema import Malformed

from standards_typescript.languages import payloads
from standards_typescript.languages.typescript import (
    oxlint_templates,
    stryker_templates,
)
from standards_typescript.rules import tool_config
from standards_typescript.rules.config import ConfigPurpose, OxlintAnalysis
from standards_typescript.rules.tool_config import (
    OXLINT_AUDIT,
    OXLINT_AUDIT_IMPORTS,
    OXLINT_IMPORTS,
    OxlintSetup,
    StrykerConfig,
    StrykerFields,
    StrykerSetup,
    file_url,
    oxlint_config,
    oxlint_inspected,
    stryker_config,
)
from tests.texts import (
    layer_maps,
    mutation_exclusions,
    oxlint_read,
    refusal,
    stryker_config_of,
)
from tests.web_fixtures import web_fixture


def oxlint(texts: OrderedMapping[str, str], setup: OxlintSetup) -> Outcome:
    return ok(
        oxlint_config(
            setup,
            read=oxlint_read(texts),
            templates=oxlint_templates(),
            exceptions=excepted(texts),
        ),
    )


OXLINT_CONFIG: Final = web_fixture("test_tool_config/oxlint-config.ts")


def test_oxlint_config_extends_the_config_with_an_override_per_exception() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/b.ts", rule="lint/eslint/no-bitwise")
        + entry("src/c.ts", rule="mutation")
        + entry("**/*.test.ts", rule="lint/typescript/no-floating-promises"),
    })
    outcome = oxlint(
        texts,
        OxlintSetup(config="/std/oxlint.config.ts", cwd="/work"),
    )
    written = "node_modules/.cache/standards/oxlint.config.mjs"
    assert lines(outcome) == (written,)
    assert outcome.writes == FrozenOrderedDict.of({written: OXLINT_CONFIG})


def test_oxlint_config_turns_off_a_scoped_plugins_rule() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("a.ts", rule="lint/@nkzw/no-instanceof")
        + entry("b.ts", rule="lint/@scope/plugin/a-rule"),
    })
    outcome = oxlint(
        texts,
        OxlintSetup(config="/std/oxlint.config.ts", cwd="/work"),
    )
    (config,) = outcome.writes.values()
    assert (
        '{ files: ["a.ts"], rules: { "@nkzw/no-instanceof": "off" } },'
        in config
    )
    assert (
        '{ files: ["b.ts"], rules: { "@scope/plugin/a-rule": "off" } },'
        in config
    )


def test_oxlint_config_uses_project_relative_globs_on_windows() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("*.ts", rule="lint/eslint/no-var"),
    })
    outcome = oxlint(
        texts,
        OxlintSetup(config="conf/oxlint.config.ts", cwd="C:\\work"),
    )
    (config,) = outcome.writes.values()
    assert (
        web_fixture(
            "test_tool_config/oxlint-config-uses-project-relative-globs-on-windows.ts"
        )
        in config
    )
    assert '{ files: ["*.ts"], rules: { "eslint/no-var": "off" } },' in config


def test_oxlint_config_imports_the_config_by_an_escaped_file_url() -> None:
    outcome = oxlint(
        FrozenOrderedDict(),
        OxlintSetup(config="my std/oxlint.config.ts", cwd="/work"),
    )
    (config,) = outcome.writes.values()
    assert (
        web_fixture(
            "test_tool_config/oxlint-config-imports-the-config-by-an-escaped-file-url.ts"
        )
        in config
    )


def test_oxlint_config_imports_the_standard_named() -> None:
    setup = OxlintSetup(
        config="/run/p/oxlint.config.ts",
        cwd="/work",
        standard="/run/oxlint.config.ts",
    )
    outcome = oxlint(FrozenOrderedDict(), setup)
    (config,) = outcome.writes.values()
    imports = web_fixture(
        "test_tool_config/oxlint-config-imports-the-standard-named-imports.ts"
    )
    assert config.startswith(imports)


def test_oxlint_config_untyped_turns_type_aware_rules_off() -> None:
    outcome = oxlint(
        FrozenOrderedDict(),
        OxlintSetup(
            config="/std/oxlint.config.ts",
            cwd="/work",
            analysis=OxlintAnalysis.SYNTAX,
        ),
    )
    (config,) = outcome.writes.values()
    assert config == (
        web_fixture(
            "test_tool_config/oxlint-config-untyped-turns-type-aware-rules-off.ts"
        )
    )


def test_stryker_config_wraps_a_config_to_write_a_json_report() -> None:
    setup = StrykerSetup(
        config=PurePosixPath("stryker.json"),
        vitest="v.ts",
        cwd="/w",
        layer_maps=FrozenOrderedDict.of(
            layer_maps(FrozenOrderedDict.of({"layers.json": "[]"}))
        ),
        mutate=FrozenList(("packages/b/x.ts:2-5",)),
    )
    outcome = ok(
        stryker_config(
            setup, report="logs/stryker.json", templates=stryker_templates()
        )
    )
    written = "node_modules/.cache/standards/stryker.config.mjs"
    assert lines(outcome) == (written,)
    assert outcome.writes == FrozenOrderedDict.of({
        written: (
            'import config from "file:///w/stryker.json" with { type: "json" };\n'
            f"{STRYKER_PREAMBLE}"
            "  ? { ...config, mutate:"
            ' [...["packages/b/x.ts:2-5"], ...[]],'
            ' ...(config?.testRunner === "vitest"'
            ' ? { vitest: { ...config.vitest, configFile: "v.ts" } }'
            " : {}),"
            f"{ENFORCED}"
            " reporters: [...new Set([...(config?.reporters ??"
            ' schema.properties.reporters.default), "json"])],'
            ' jsonReporter: { fileName: "logs/stryker.json" } }\n'
            "  : config;\n"
        ),
    })


def test_stryker_wraps_a_kept_vitest_config_to_apply_the_property_profile() -> (
    None
):
    setup = StrykerSetup(
        config=PurePosixPath("stryker.config.mjs"),
        vitest="node_modules/.cache/standards/vitest.fast-check.config.ts",
        profiled_vitest="vitest.config.mts",
        cwd="/w",
    )
    outcome = ok(
        stryker_config(
            setup, report="logs/stryker.json", templates=stryker_templates()
        )
    )
    (wrapper,) = outcome.writes.values()
    assert (
        'configFile: "node_modules/.cache/standards/vitest.fast-check.config.ts"'
        in wrapper
    )
    assert (
        'resolve("/w", configuredVitest) !== resolve("/w", "vitest.config.mts")'
        in wrapper
    )
    assert "remove Stryker vitest.configFile" in wrapper


ENFORCED: Final = (
    " inPlace: false,"
    " allowEmpty: true,"
    " thresholds: { ...config?.thresholds, break: null },"
    " mutator: { ...config?.mutator, excludedMutations:"
    ' [...(config?.mutator?.excludedMutations ?? []), ...["StringLiteral"]] },'
)
STRYKER_PREAMBLE: Final = web_fixture("test_tool_config/stryker-preamble.ts")


LAYER_MAP: Final = dumps(
    FrozenList((
        FrozenOrderedDict.of({
            "layer": "shell",
            "folder": "packages/shell",
            "path": "packages/shell/main.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "core",
            "folder": "packages/core",
            "path": "packages/core/src/index.ts",
        }),
        FrozenOrderedDict.of({
            "layer": "ui",
            "folder": "packages/ui",
            "path": "packages/ui/src/view.tsx",
        }),
        FrozenOrderedDict.of({
            "layer": "ui",
            "folder": "packages/ui",
            "path": "packages/ui/src/my view.tsx",
        }),
    )),
    default=dict,
)
OUTER: Final = (
    "!packages/shell/main.ts",
    "!packages/ui/src/view.tsx",
    "!packages/ui/src/my view.tsx",
)


def test_mutation_skips_the_shell_and_ui() -> None:
    layers = FrozenOrderedDict.of({"layers.json": LAYER_MAP})
    assert ok(mutation_exclusions(layers)) == OUTER
    assert ok(mutation_exclusions(FrozenOrderedDict())) == ()


def test_mutation_rejects_an_invalid_layer_map() -> None:
    layers = FrozenOrderedDict.of({
        "layers.json": '[{"layer": "Shell", "folder": ".", "path": "src/main.ts"}]',
    })
    assert refusal(mutation_exclusions(layers)).startswith("layers.json:")


def test_a_stryker_config_rejects_non_string_globs() -> None:
    assert search(
        r"^stryker\.json: .*mutate",
        refusal(
            stryker_config_of(
                dumps(
                    FrozenOrderedDict.of({"mutate": FrozenList(("src/**", 3))}),
                    default=dict,
                ),
                path=PurePosixPath("stryker.json"),
            ),
        ),
    )


def test_a_missing_stryker_config_reads_as_empty() -> None:
    assert ok(stryker_config_of(None)) == StrykerConfig(
        fields=StrykerFields(),
        mutate=FrozenList(),
        vitest=FrozenOrderedDict(),
    )


def test_a_stryker_config_reads_its_globs_and_vitest() -> None:
    text = dumps(
        FrozenOrderedDict.of({
            "mutate": FrozenList(("src/**",)),
            "vitest": FrozenOrderedDict.of({"configFile": "v.ts"}),
        }),
        default=dict,
    )
    config = ok(stryker_config_of(text))
    assert config == StrykerConfig(
        fields=ok(payloads.decode_stryker(text)),
        mutate=FrozenList(("src/**",)),
        vitest=FrozenOrderedDict.of({"configFile": "v.ts"}),
    )


def test_a_malformed_stryker_config_is_named_by_its_default_path() -> None:
    assert refusal(
        tool_config.stryker_config_of(Err(Malformed(message="bad"))),
    ).startswith("stryker.config.json: ")


def test_a_file_url_escapes_all_but_a_windows_drive() -> None:
    assert (
        file_url(PureWindowsPath("C:/my std/a:b.ts"))
        == "file:///C:/my%20std/a%3Ab.ts"
    )
    assert (
        file_url(PurePosixPath("/my std/a:b.ts")) == "file:///my%20std/a%3Ab.ts"
    )


def test_the_oxlint_inspection_imports_the_helper_beside_the_standard() -> None:
    setup = OxlintSetup(
        config="/p/oxlint.config.ts",
        cwd="/work",
        standard="/run/std/oxlint.config.ts",
    )
    outcome = oxlint_inspected(
        setup,
        inspection=PurePosixPath("/logs/inspection.json"),
        templates=oxlint_templates(),
    )
    wrapper = "/logs/inspection.json.mjs"
    assert lines(outcome) == (wrapper,)
    assert outcome.writes == FrozenOrderedDict.of({
        wrapper: (
            web_fixture(
                "test_tool_config/the-oxlint-inspection-imports-the-helper-beside-the-standard.ts"
            )
        ),
    })


UI_TEXTS: Final = FrozenOrderedDict.of({
    "package.json": dumps(
        FrozenOrderedDict.of({
            "name": "p",
            "standards": FrozenOrderedDict.of({"layer": "ui"}),
        }),
        default=dict,
    ),
    "exceptions.toml": entry(
        "src/a.tsx",
        rule="lint/eslint/no-restricted-globals",
    )
    + entry("src/b.tsx", rule="lint/eslint/no-bitwise")
    + entry("src/c.tsx", rule="lint/eslint/no-restricted-imports"),
})
UI_SETUP: Final = OxlintSetup(
    config="/std/oxlint.config.ts",
    cwd="/work",
    files=FrozenList((PurePosixPath("src/main.tsx"),)),
)
LAYER_HEAD: Final = """import config from "file:///std/oxlint.config.ts";
import standard from "file:///std/oxlint.config.ts";

export default {
	categories: { correctness: "off" },
	ignorePatterns: config.ignorePatterns,
	options: { respectEslintDisableDirectives: config.options?.respectEslintDisableDirectives ?? standard.options?.respectEslintDisableDirectives },
"""
LAYER_RULES_OFF: Final = (
    (
        '\t\t{ files: ["src/a.tsx"], rules: { "eslint/no-restricted-globals": "off" } },'
    ),
    (
        '\t\t{ files: ["src/c.tsx"], rules: { "eslint/no-restricted-imports": "off" } },'
    ),
)


def layer_overrides(*, purpose: ConfigPurpose) -> FrozenList[str]:
    read = oxlint_read(UI_TEXTS)
    outcome = ok(
        oxlint_config(
            UI_SETUP,
            read=read,
            templates=oxlint_templates(),
            exceptions=excepted(UI_TEXTS),
            purpose=purpose,
        ),
    )
    written = (
        OXLINT_AUDIT_IMPORTS
        if purpose is ConfigPurpose.AUDIT
        else OXLINT_IMPORTS
    )
    assert lines(outcome) == (
        OXLINT_AUDIT
        if purpose is ConfigPurpose.AUDIT
        else tool_config.OXLINT_CONFIG,
        written,
    )
    head, _, overrides = outcome.writes.get(written, "").partition(
        "\toverrides: [\n",
    )
    assert head == LAYER_HEAD
    *found, end, close = overrides.splitlines()
    assert (end, close) == ("\t],", "};")
    return FrozenList(found)


def test_a_ui_mount_may_reach_the_document_and_layer_exceptions_hold() -> None:
    _, _, mount, *excepted_rules = layer_overrides(purpose=ConfigPurpose.CHECK)
    assert '{"files": ["src/main.tsx"]' in mount
    assert '"name": "document"' not in mount
    assert FrozenList(excepted_rules) == LAYER_RULES_OFF


def test_an_oxlint_audit_writes_its_own_configs_without_exceptions() -> None:
    found = layer_overrides(purpose=ConfigPurpose.AUDIT)
    assert len(found) == 3
    assert all('"off" }' not in line for line in found)
