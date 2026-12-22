import re
from typing import Final
lazy from collections.abc import Iterable

from checks.base.catalog import RULE_FAMILY, Family, Rule, catalog
from checks.base.exceptions import (
    PURITY,
    STRUCTURE_CODES,
    UNUSED,
    RuleId,
    RuleKey,
    StructureKey,
    read_python_key,
)
from checks.base.globs import declared_globs
from checks.base.sides import Files
from std.collections import FrozenList, FrozenOrderedSet

GUARDED_VENDOR_CALLS: Final = "guarded-vendor-calls"
CLI_MAIN: Final = RuleId("cli-main")
DIRECT_IO: Final = RuleId("direct-io")
MCP_RUNTIME_ENTRY: Final = RuleId("mcp-runtime-entry")
NESTED_CALLS: Final = RuleId("nested-calls")
NESTED_EFFECT_RUN: Final = RuleId("nested-effect-run")
STD_CODECS: Final = RuleId("std-codecs")
RUN_TERMINAL: Final = RuleId("run-terminal")
RUN_ASYNC_ARGUMENT: Final = RuleId("run-async-argument")
THREAD_DISPATCH: Final = RuleId("asyncio-to-thread")
ACQUIRE_IN_WITH: Final = RuleId("acquire-in-with")
EFFECTS_ARE_COLLABORATORS: Final = RuleId("effects-are-collaborators")
SHELL_BOUNDARY: Final = RuleId("test-shell-boundary")
DIRECT_TEST_ENTROPY: Final = RuleId("deterministic-test-input")
HYPOTHESIS_PROFILE: Final = RuleId("hypothesis-profile-owned")
HYPOTHESIS_SEED: Final = RuleId("hypothesis-explicit-seed")
DETERMINISTIC_TEST_RULE_IDS: Final = FrozenOrderedSet((
    DIRECT_TEST_ENTROPY,
    HYPOTHESIS_PROFILE,
    HYPOTHESIS_SEED,
))
FAILURE_OVERLAP: Final = RuleId("failure-overlap")
BOOL_FIELD: Final = RuleId("bool-field")
BOOL_PARAMETER: Final = RuleId("bool-parameter")
BOOLEAN_RULE_IDS: Final = FrozenOrderedSet((BOOL_FIELD, BOOL_PARAMETER))
IMPORT_THE_NAME: Final = RuleId("import-the-name")
NO_COLLECTIONS_MODULE: Final = RuleId("no-collections-module")
NO_TRY_EXCEPT: Final = RuleId("no-try-except")
ENUM_MEMBER_SET: Final = RuleId("enum-member-set")
DISPATCH_ON_A_KIND_FIELD: Final = RuleId("dispatch-on-a-kind-field")
POSITIONAL_SINGLE_ARGUMENT: Final = RuleId("positional-single-argument")
LOGGED_MEASUREMENTS: Final = RuleId("telemetry-over-logging")
NO_REPORT_TABLES: Final = RuleId("no-report-tables")
HOST_FILESYSTEM_PATH: Final = RuleId("host-filesystem-path")
IDENTICAL_RECORD_BRANCHES: Final = RuleId("identical-record-branches")
MATCH_STRING_DISPATCH: Final = RuleId("match-string-dispatch")
MODULE_OBJECT_SENTINEL: Final = RuleId("module-object-sentinel")
RECORD_KEY_POLICY: Final = RuleId("record-key-policy")
DECODE_REPORT_RECORD: Final = RuleId("decode-report-record")
RECORD_FIELD_VALUE_TYPE: Final = RuleId("record-field-value-type")
RECORD_TAGGED_UNION_DISCRIMINATOR: Final = RuleId(
    "record-tagged-union-discriminator"
)
RETURN_THE_STREAM: Final = RuleId("return-the-stream")
SPECIALISE_THE_CALL: Final = RuleId("specialise-the-call")
LIMIT_DUPLICATES: Final = RuleId("limit-duplicates")
EAGER_NEXT_DEFAULT: Final = RuleId("eager-next-default")
IGNORED_COMPREHENSION: Final = RuleId("comprehension-used-but-ignored-result")
NESTED_FROZEN_CONVERSION: Final = RuleId("nested-frozen-collection-conversion")
CHAINED_DICT_GET: Final = RuleId("chained-dict-get")
WEB_LITERAL: Final = RuleId("web-literal-source")
COLLECTION_PIPELINE: Final = RuleId("collection-pipeline")
LOGGED_COMMAND: Final = RuleId("logged-command")
METADATA_PIPELINE: Final = RuleId("file-metadata-pipeline")
COMMAND_ENVIRONMENT: Final = RuleId("command-environment")
SCRATCH_DIRECTORY: Final = RuleId("scratch-directory")
DEPENDENT_COMMANDS: Final = RuleId("dependent-commands")
SHARED_CPU_RESERVATION: Final = RuleId("shared-cpu-reservation")
METRIC_EXPORT: Final = RuleId("metric-export")
VALIDATE_PARSED_VALUE: Final = RuleId("validate-parsed-value")
COPIED_RECORD_DEFAULTS: Final = RuleId("copied-record-defaults")
EXTERNAL_RECORD_DISPATCH: Final = RuleId("external-record-dispatch")
RECORD_AS_STREAM: Final = RuleId("record-as-stream")
ONE_SHOT_PIPELINE_INPUT: Final = RuleId("one-shot-pipeline-input")
SHADOWED_RECORD_VARIANT: Final = RuleId("shadowed-record-variant")
TOML_SCALAR_ORDER: Final = RuleId("toml-scalar-order")
PROTOBUF_INPUT: Final = RuleId("protobuf-input")
UTF8_JSON: Final = RuleId("utf8-json")
COMPOSE_FORWARDED_STEPS: Final = RuleId("compose-forwarded-steps")
RETRY_WITH_SCHEDULE: Final = RuleId("retry-with-schedule")
SYMBOL_RULE_IDS: Final = FrozenOrderedSet((
    MCP_RUNTIME_ENTRY,
    SHELL_BOUNDARY,
    CHAINED_DICT_GET,
    COLLECTION_PIPELINE,
    DEPENDENT_COMMANDS,
    COMMAND_ENVIRONMENT,
    LOGGED_COMMAND,
    METADATA_PIPELINE,
    SCRATCH_DIRECTORY,
    UTF8_JSON,
    PROTOBUF_INPUT,
    TOML_SCALAR_ORDER,
    COPIED_RECORD_DEFAULTS,
    EXTERNAL_RECORD_DISPATCH,
    RECORD_AS_STREAM,
    ONE_SHOT_PIPELINE_INPUT,
    SHADOWED_RECORD_VARIANT,
    VALIDATE_PARSED_VALUE,
    SHARED_CPU_RESERVATION,
    METRIC_EXPORT,
    COMPOSE_FORWARDED_STEPS,
    RETRY_WITH_SCHEDULE,
    WEB_LITERAL,
    DISPATCH_ON_A_KIND_FIELD,
    EAGER_NEXT_DEFAULT,
    LIMIT_DUPLICATES,
    ENUM_MEMBER_SET,
    IGNORED_COMPREHENSION,
    NESTED_FROZEN_CONVERSION,
    NESTED_CALLS,
    HOST_FILESYSTEM_PATH,
    NO_REPORT_TABLES,
    LOGGED_MEASUREMENTS,
    IDENTICAL_RECORD_BRANCHES,
    POSITIONAL_SINGLE_ARGUMENT,
    MATCH_STRING_DISPATCH,
    MODULE_OBJECT_SENTINEL,
    RECORD_FIELD_VALUE_TYPE,
    RECORD_KEY_POLICY,
    DECODE_REPORT_RECORD,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
    RETURN_THE_STREAM,
    SPECIALISE_THE_CALL,
))
IMMUTABILITY: Final = re.compile(r"IMM\d{3}")
IDENTIFIER: Final = r"[^\W\d]\w*"
STRUCTURE: Final = re.compile(
    rf"STR\d{{3}}(?::{IDENTIFIER}(?:\.{IDENTIFIER})*)?",
)
RUFF: Final = re.compile(r"(?!STR)[A-Z]+[0-9]*")
PYTEST_MODULES: Final = FrozenList(("**/test_*.py",))
PYTHON_CODE: Final = Files(
    files=declared_globs(("**/*.py", "**/*.pyw")),
    tests=declared_globs((*PYTEST_MODULES, "**/conftest.py")),
)


def python_rule_is_known(rule: str, *, defined: Iterable[RuleKey]) -> bool:
    match read_python_key(rule):
        case StructureKey(code=code):
            return code in STRUCTURE_CODES
        case RuleKey(rule_id=rule_id) if rule_id in {
            CLI_MAIN,
            FAILURE_OVERLAP,
            GUARDED_VENDOR_CALLS,
        }:
            return True
        case RuleKey() as key:
            return (
                key.rule_id
                in {
                    ACQUIRE_IN_WITH,
                    DIRECT_IO,
                    NESTED_EFFECT_RUN,
                    RUN_ASYNC_ARGUMENT,
                    RUN_TERMINAL,
                    STD_CODECS,
                    THREAD_DISPATCH,
                    EFFECTS_ARE_COLLABORATORS,
                    IMPORT_THE_NAME,
                    NO_COLLECTIONS_MODULE,
                }
                or key.rule_id in SYMBOL_RULE_IDS
                or key.rule_id in BOOLEAN_RULE_IDS
                or key.rule_id in DETERMINISTIC_TEST_RULE_IDS
                or key in defined
            )
        case _:
            return True


PYTHON_RULES: Final = catalog(
    "python",
    entries=(
        Family(
            kind="immutability",
            statement="Values are immutable once built.",
            pattern=IMMUTABILITY,
        ),
        Family(
            kind="purity",
            statement="The core performs no effects.",
            pattern=PURITY,
        ),
        Family(
            kind="structure",
            statement="A function and a file stay within their size.",
            pattern=STRUCTURE,
        ),
        Rule(kind=UNUSED, statement="No code is unused outside tests."),
        Rule(
            kind=GUARDED_VENDOR_CALLS,
            statement=(
                "A shell function declares the vendor exceptions it handles."
            ),
        ),
        Rule(
            kind=CLI_MAIN,
            statement="Each Python program starts in its package's __main__.py.",
        ),
        Rule(
            kind=FAILURE_OVERLAP,
            statement="A success type cannot contain the decorator's failure class.",
        ),
        RULE_FAMILY,
        Family(
            kind="ruff",
            statement="Code passes the standards' ruff rules.",
            pattern=RUFF,
        ),
    ),
    known=python_rule_is_known,
    named=PYTHON_CODE.files,
)
