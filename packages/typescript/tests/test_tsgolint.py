from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from standards_testkit.helpers import ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.values import Outcome

from standards_typescript.languages.tsgolint import (
    CompilerOptions,
    HeadlessPayload,
    MergedConfig,
    ResolvedConfig,
    Rule,
    RulesPayload,
    headless_of,
    merged_of,
    resolved_files,
)
from standards_typescript.rules.tsgolint import Overlay, overlay


def merged() -> MergedConfig:
    return MergedConfig(
        extends=("/p/./tsconfig.json", "/s/base.json"),
        compilerOptions=CompilerOptions(
            typeRoots=FrozenList(("/p/node_modules/@types",)),
        ),
    )


ORIGINAL: Final = "/p/tsconfig.standards-original.json"
ROOT_FILES: Final = ("src/a.ts", "/p/pkg/src/b.ts", "/p/top.ts", "/q/z.ts")


OVERRIDES: Final = FrozenOrderedDict.of({"/p/x.ts": "x"})
CONFIGS: Final = (
    RulesPayload(
        file_paths=FrozenList((*ROOT_FILES, "other/c.ts")),
        rules=FrozenList((Rule(name="r"),)),
    ),
    RulesPayload(file_paths=FrozenList(("other/d.ts",)), rules=FrozenList()),
    RulesPayload(file_paths=FrozenList(("/p/top.ts",)), rules=FrozenList()),
)


def headless(
    configs: Iterable[RulesPayload] = CONFIGS,
    overrides: OrderedMapping[str, str] | None = OVERRIDES,
) -> HeadlessPayload:
    return HeadlessPayload(
        version=2,
        configs=FrozenList(configs),
        source_overrides=FrozenOrderedDict(overrides.items())
        if overrides is not None
        else None,
        report_syntactic=True,
        report_semantic=False,
    )


MERGED: Final = merged()
PAYLOAD: Final = headless()


def given(resolved: Result[ResolvedConfig, Malformed]) -> Overlay:
    return Overlay(
        merged_path=PurePosixPath("/m/./merged.json"),
        merged=Ok(MERGED) >> merged_of,
        original='{"include": ["src"]}',
        included="/p/src/a.ts\n/p/pkg/src/b.ts\n/p/./top.ts\n/q/z.ts\n",
        resolved=resolved_files(resolved),
        cwd=PurePosixPath("/p"),
    )


def applied(
    resolved: Result[ResolvedConfig, Malformed],
    *,
    payload: HeadlessPayload,
) -> Result[Outcome, Malformed]:
    program = Ok(headless_of(payload))
    return overlay(given(resolved), headless=program)


def test_the_overlay_scopes_the_root_program_apart_from_the_rest() -> None:
    extended = FrozenOrderedDict.of({
        **MERGED,
        "extends": FrozenList((ORIGINAL, "/s/base.json")),
    })
    overrides = FrozenOrderedDict.of({
        "/p/x.ts": "x",
        "/p/tsconfig.json": dumps(extended, default=dict),
        ORIGINAL: '{"include": ["src"]}',
    })
    redirect = dumps(
        FrozenOrderedDict.of({
            "files": FrozenList(),
            "references": FrozenList((
                FrozenOrderedDict.of({"path": "/p/tsconfig.json"}),
            )),
        }),
        default=dict,
    )
    files = FrozenList((
        "/p/src/a.ts",
        "/p/env.d.ts",
        "/p/pkg/src/b.ts",
        "/p/top.ts",
    ))
    root = dumps(
        FrozenOrderedDict.of({
            **PAYLOAD,
            "configs": FrozenList((
                FrozenOrderedDict.of({
                    "file_paths": FrozenList(ROOT_FILES),
                    "rules": FrozenList((FrozenOrderedDict.of({"name": "r"}),)),
                }),
                FrozenOrderedDict.of({
                    "file_paths": FrozenList(("/p/top.ts",)),
                    "rules": FrozenList(),
                }),
            )),
            "source_overrides": FrozenOrderedDict.of({
                **overrides,
                "/p/src/tsconfig.json": redirect,
                "/p/pkg/src/tsconfig.json": redirect,
                "/p/tsconfig.json": dumps(
                    FrozenOrderedDict.of({
                        **extended,
                        "include": FrozenList(),
                        "files": FrozenList((*files, "/q/z.ts")),
                    }),
                    default=dict,
                ),
            }),
        }),
        default=dict,
    )
    other = dumps(
        FrozenOrderedDict.of({
            **PAYLOAD,
            "configs": FrozenList((
                FrozenOrderedDict.of({
                    "file_paths": FrozenList(("other/c.ts",)),
                    "rules": FrozenList((FrozenOrderedDict.of({"name": "r"}),)),
                }),
                FrozenOrderedDict.of({
                    "file_paths": FrozenList(("other/d.ts",)),
                    "rules": FrozenList(),
                }),
            )),
            "source_overrides": overrides,
        }),
        default=dict,
    )
    resolved: ResolvedConfig = ResolvedConfig(
        files=FrozenList(("../p/src/a.ts", "../p/env.d.ts")),
    )
    resolved_config = Ok(resolved)
    assert ok(
        applied(resolved_config, payload=PAYLOAD),
    ).lines == (root, other)


def test_a_root_program_without_declared_files_lists_only_the_linted() -> None:
    payload = headless(
        (
            RulesPayload(
                file_paths=FrozenList(("/p/top.ts",)), rules=FrozenList()
            ),
        ),
        overrides=None,
    )
    extended = FrozenOrderedDict.of({
        **MERGED,
        "extends": FrozenList((ORIGINAL, "/s/base.json")),
    })
    resolved_config = Ok(ResolvedConfig())
    assert ok(
        applied(resolved_config, payload=payload),
    ).lines == (
        dumps(
            FrozenOrderedDict.of({
                **payload,
                "source_overrides": FrozenOrderedDict.of({
                    "/p/tsconfig.json": dumps(
                        FrozenOrderedDict.of({
                            **extended,
                            "include": [],
                            "files": ["/p/top.ts"],
                        }),
                        default=dict,
                    ),
                    ORIGINAL: '{"include": ["src"]}',
                }),
            }),
            default=dict,
        ),
    )


def test_an_overlay_without_a_resolved_root_config_is_refused() -> None:
    resolved_config = Err(Malformed(message="bad"))
    found = applied(resolved_config, payload=PAYLOAD)
    assert found == Err(Malformed(message="bad"))


def test_an_overlay_without_root_files_leaves_the_resolved_config_unread() -> (
    None
):
    payload = headless(
        (
            RulesPayload(
                file_paths=FrozenList(("other/d.ts",)), rules=FrozenList()
            ),
        ),
        overrides=None,
    )
    resolved_config = Err(Malformed(message="bad"))
    assert ok(
        applied(resolved_config, payload=payload),
    ).lines == (
        dumps(
            FrozenOrderedDict.of({
                **payload,
                "source_overrides": FrozenOrderedDict.of({
                    "/p/tsconfig.json": dumps(
                        FrozenOrderedDict.of({
                            **MERGED,
                            "extends": [ORIGINAL, "/s/base.json"],
                        }),
                        default=dict,
                    ),
                    ORIGINAL: '{"include": ["src"]}',
                }),
            }),
            default=dict,
        ),
    )
