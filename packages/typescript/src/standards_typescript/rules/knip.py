from dataclasses import field, replace
from fnmatch import fnmatchcase
from json import dumps
from pathlib import PurePosixPath
from typing import Final, Literal, Protocol, assert_never, final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import (
    BINARIES,
    DEPENDENCIES,
    EXCEPTIONS,
    UNUSED,
    ExceptionEntry,
    Exceptions,
    Issue,
    RuleId,
    rule_covers,
    unused_by_name,
)
from checks.base.globs import Glob, InvalidGlob
from checks.base.guidance import Guided, Topic
from checks.base.package_json import (
    MANIFEST,
    MANIFEST_PATH,
    PACKAGE_MANIFEST,
    PackageManifest,
    load_package_json,
)
from checks.base.schema import (
    EMPTY_MAPPING,
    JSON_TABLE,
    FrozenJsonValue,
    Records,
    Schema,
    Wanted,
    decoded,
    recorded,
    sought,
)
from checks.base.sides import tests_of
from checks.base.stale import reported
from checks.base.values import Outcome, matches
from std.codec import json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

from standards_typescript.rules.catalog import TYPESCRIPT_CODE
from standards_typescript.rules.config import ConfigPurpose
from standards_typescript.rules.config_data import json_table
from standards_typescript.rules.jsonc import json_source

CONFIGS: Final = FrozenList((
    PurePosixPath("knip.json"),
    PurePosixPath("knip.jsonc"),
))
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(UNUSED): Guided(
        note=(
            "delete an export, file or dependency that no code outside tests"
            " uses, together with the tests that only exercise it"
        ),
        topic=Topic.MODULES,
    ),
})
FILES: Final = FrozenList((*CONFIGS, MANIFEST_PATH))
ROOT: Final = "."
CACHE: Final = "node_modules/.cache/standards"
type KnipMode = Literal["production", "tests"]
ENTRY: Final = "entry"
WORKSPACES: Final = "workspaces"
DECLARED: Final = FrozenOrderedSet[str](("$schema", ENTRY, WORKSPACES))
WILDCARDS: Final = "*?[{("
PRODUCTION: Final = "!"
REMOVE: Final = "remove it"
IGNORE_BINARIES: Final = "ignoreBinaries"
IGNORED: Final = FrozenOrderedDict[str, str]((
    (IGNORE_BINARIES, BINARIES),
    ("ignoreDependencies", DEPENDENCIES),
))


@final
@record
class Refusal:
    where: str
    pattern: str
    problem: str
    fix: str


@final
@record
class WorkspaceFields:
    entry: FrozenList[str] = FrozenList()


@final
@record
class KnipFields:
    entry: FrozenList[str] = FrozenList()
    workspaces: FrozenOrderedDict[str, WorkspaceFields] = field(
        default_factory=FrozenOrderedDict[str, WorkspaceFields],
    )
    ignore: FrozenList[str] = FrozenList()
    ignore_files: FrozenList[Glob | InvalidGlob] = FrozenList()


@final
@record
class Config:
    path: PurePosixPath
    table: FrozenOrderedDict[str, FrozenJsonValue]
    fields: KnipFields


KNIP_FIELDS: Final[Schema[KnipFields]] = Schema(name="KnipFields")


def config_wanted(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    records: Records,
) -> FrozenList[Wanted]:
    match configured_text(texts):
        case None:
            return FrozenList()
        case _, source:
            return table_wanted(
                Wanted(schema=JSON_TABLE, text=source),
                records=records,
            )


def table_wanted(table: Wanted, *, records: Records) -> FrozenList[Wanted]:
    match decoded(records, schema=table.schema, source=table.text):
        case Ok(raw):
            return FrozenList((
                table,
                Wanted(schema=KNIP_FIELDS, text=dumps(raw, default=dict)),
            ))
        case _:
            return FrozenList((table,))


def wanted(
    texts: OrderedMapping[PurePosixPath, str], *, records: Records
) -> FrozenList[Wanted]:
    return config_wanted(texts, records=records) + FrozenList(
        sought(
            PACKAGE_MANIFEST,
            texts.get(MANIFEST_PATH),
        )
    )


def configured_text(
    texts: OrderedMapping[PurePosixPath, str],
) -> tuple[PurePosixPath, str] | None:
    return next(
        (
            (path, json_source(source) if path.suffix == ".jsonc" else source)
            for path in CONFIGS
            if (source := texts.get(path)) is not None
        ),
        None,
    )


def config_of(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    records: Records,
) -> Result[Config, Malformed]:
    match configured_text(texts):
        case None:
            return Ok(
                Config(
                    path=next(iter(CONFIGS)),
                    table=FrozenOrderedDict(),
                    fields=KnipFields(),
                ),
            )
        case path, source:
            return config_at(path, source=source, records=records)


def config_at(
    path: PurePosixPath,
    *,
    source: str,
    records: Records,
) -> Result[Config, Malformed]:
    raw = decoded(
        records, schema=JSON_TABLE, source=source, origin=path.as_posix()
    )
    match raw:
        case Err(error):
            return Err(error)
        case _:
            fields = decoded(
                records,
                schema=KNIP_FIELDS,
                source=dumps(raw.value, default=dict),
                origin=path.as_posix(),
            )
    match fields:
        case Err(error):
            return Err(error)
        case _:
            return Ok(
                Config(
                    path=path,
                    table=raw.value,
                    fields=fields.value,
                ),
            )


def patterns(value: str | Iterable[str]) -> FrozenList[str]:
    return FrozenList((value,) if isinstance(value, str) else value)


def shown(value: json.Value) -> Iterator[str]:
    match value:
        case str():
            yield value
        case list() | tuple():
            yield from (
                item if isinstance(item, str) else dumps(item, default=dict)
                for item in value
            )
        case _:
            yield dumps(value, default=dict)


def problem(
    key: str,
    *,
    pattern: str,
    named: str,
    files: Iterable[str],
) -> tuple[str, str] | None:
    if pattern.startswith("!"):
        return "negates", REMOVE
    if key != ENTRY:
        return "sets", REMOVE
    if any(char in pattern for char in WILDCARDS):
        return "has the wildcard", REMOVE
    if not pattern.endswith(PRODUCTION):
        return f"lacks `{PRODUCTION}` on", f"end it in `{PRODUCTION}`"
    path = f"{named}/{pattern.removeprefix('./').removesuffix(PRODUCTION)}"
    if not any(fnmatchcase(file, path.removeprefix("./")) for file in files):
        return "names the unlisted file", "name a file git lists, or remove it"
    return None


def workspace_refusals(
    where: str,
    *,
    workspaces: json.Value,
    files: OrderedSequence[str],
) -> Iterator[Refusal]:
    for name, workspace in json_table(workspaces).items():
        yield from scope_refusals(
            f"{where}.{name}.",
            scope=json_table(workspace),
            declared=FrozenOrderedSet((ENTRY,)),
            named=name,
            files=files,
        )


def scope_refusals[V: json.Value](
    where: str,
    *,
    scope: OrderedMapping[str, V],
    declared: OrderedSet[str],
    named: str,
    files: OrderedSequence[str],
) -> Iterator[Refusal]:
    for key, value in scope.items():
        if key == WORKSPACES and key in declared:
            yield from workspace_refusals(
                f"{where}{key}",
                workspaces=value,
                files=files,
            )
        elif key not in declared or key == ENTRY:
            yield from (
                Refusal(
                    where=f"{where}{key}",
                    pattern=pattern,
                    problem=described,
                    fix=fix,
                )
                for pattern in shown(value)
                if (
                    found := problem(
                        key,
                        pattern=pattern,
                        named=named,
                        files=files,
                    )
                )
                for described, fix in (found,)
            )


def refusals[V: json.Value](
    config: OrderedMapping[str, V],
    *,
    files: OrderedSequence[str],
) -> FrozenList[Refusal]:
    return FrozenList(
        scope_refusals(
            "",
            scope=config,
            declared=DECLARED,
            named=ROOT,
            files=files,
        ),
    )


def excepted(exceptions: Exceptions) -> Iterator[str]:
    return (
        str(entry.path)
        for entry in exceptions.entries
        if rule_covers(entry.rule, found=UNUSED) and entry.whole_path()
    )


def workspace_of(path: PurePosixPath) -> PurePosixPath:
    return path.parent


def manifests(
    exceptions: Exceptions,
) -> OrderedMapping[PurePosixPath, PurePosixPath]:
    return FrozenOrderedDict(
        (workspace_of(path), path)
        for entry in unused_by_name(exceptions.entries)
        if (path := PurePosixPath(str(entry.path))).name == MANIFEST
    )


def ignored_names(entry: ExceptionEntry, *, key: str) -> FrozenList[str]:
    return entry.binaries if key == IGNORE_BINARIES else entry.dependencies


def named_items(
    exceptions: Exceptions,
) -> OrderedMapping[PurePosixPath, FrozenOrderedDict[str, FrozenList[str]]]:
    return FrozenOrderedDict(
        (
            workspace,
            FrozenOrderedDict(
                (
                    key,
                    FrozenList(
                        FrozenOrderedSet(
                            name
                            for entry in unused_by_name(exceptions.entries)
                            if workspace_of(PurePosixPath(str(entry.path)))
                            == workspace
                            for name in ignored_names(entry, key=key)
                        ),
                    ),
                )
                for key in IGNORED
            ),
        )
        for workspace in manifests(exceptions)
    )


def depth(pattern: str) -> int:
    return len(pattern.split("/"))


def covering(
    workspaces: OrderedMapping[str, json.Value],
    *,
    workspace: PurePosixPath,
) -> OrderedMapping[str, json.Value]:
    exact = workspace.as_posix()
    if exact in workspaces:
        return json_table(workspaces.get(exact))
    keys = sorted(
        (key for key in workspaces if matches(workspace, glob=key)),
        key=depth,
    )
    return next(
        (json_table(workspaces.get(key)) for key in reversed(keys)),
        FrozenOrderedDict[str, json.Value](),
    )


def with_names(
    workspaces: OrderedMapping[str, json.Value],
    *,
    items: OrderedMapping[
        PurePosixPath, FrozenOrderedDict[str, FrozenList[str]]
    ],
) -> FrozenOrderedDict[str, json.Value]:
    return FrozenOrderedDict.of({
        **workspaces,
        **{
            workspace.as_posix(): FrozenOrderedDict.of({
                **covering(workspaces, workspace=workspace),
                **{key: FrozenList(names) for key, names in ignores.items()},
            })
            for workspace, ignores in items.items()
        },
    })


def ignored(
    config: Config,
    *,
    exceptions: Exceptions,
) -> FrozenOrderedDict[str, json.Value]:
    return FrozenOrderedDict.of({
        **config.table,
        "ignore": FrozenList((*config.fields.ignore, *excepted(exceptions))),
    })


def tests_config(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    exceptions: Exceptions,
    records: Records,
) -> Result[FrozenOrderedDict[str, json.Value], Malformed]:
    match found := config_of(texts, records=records):
        case Err(error):
            return Err(error)
        case _:
            config = ignored(found.value, exceptions=exceptions)
    items = named_items(exceptions)
    if not items:
        return Ok(config)
    if WORKSPACES in config:
        return Ok(
            FrozenOrderedDict.of({
                **config,
                WORKSPACES: with_names(
                    json_table(config.get(WORKSPACES)),
                    items=items,
                ),
            }),
        )
    root = (
        FrozenOrderedDict.of({ENTRY: config.get(ENTRY)})
        if ENTRY in config
        else EMPTY_MAPPING
    )
    rest = FrozenOrderedDict(
        (key, value) for key, value in config.items() if key != ENTRY
    )
    return Ok(
        rest
        | FrozenOrderedDict.of({
            WORKSPACES: with_names(
                FrozenOrderedDict.of({ROOT: root}),
                items=items,
            ),
        }),
    )


def listed(manifest: PackageManifest) -> Iterator[str]:
    return (
        pattern.removeprefix("./")
        for pattern in manifest.workspaces
        if not pattern.startswith("!")
    )


def declared_entries(
    config: KnipFields,
    *,
    manifest: PackageManifest,
) -> FrozenOrderedDict[str, json.Value]:
    workspaces = config.workspaces
    root = workspaces.get(ROOT, WorkspaceFields())
    return FrozenOrderedDict.of({
        **{
            pattern: FrozenOrderedDict.of({ENTRY: FrozenList()})
            for pattern in listed(manifest)
        },
        **{
            name: FrozenOrderedDict.of({ENTRY: workspace.entry})
            for name, workspace in workspaces.items()
        },
        ROOT: FrozenOrderedDict.of({ENTRY: config.entry + root.entry}),
    })


def production_config(
    texts: OrderedMapping[PurePosixPath, str],
    *,
    exceptions: Exceptions,
    records: Records,
) -> Result[FrozenOrderedDict[str, json.Value], Malformed]:
    found = config_of(texts, records=records)
    match found:
        case Err(error):
            return Err(error)
        case _:
            manifest = load_package_json(
                recorded(
                    records,
                    schema=PACKAGE_MANIFEST,
                    source=texts.get(MANIFEST_PATH),
                ),
            )
    match manifest:
        case Err(error):
            return Err(error)
        case _:
            config = found.value
    return Ok(
        FrozenOrderedDict.of({
            **{
                key: value
                for key, value in ignored(config, exceptions=exceptions).items()
                if key != ENTRY
            },
            WORKSPACES: with_names(
                declared_entries(config.fields, manifest=manifest.value),
                items=named_items(exceptions),
            ),
            "includeEntryExports": True,
            "ignoreFiles": FrozenList((
                *(
                    str(glob)
                    for glob in config.fields.ignore_files
                    if isinstance(glob, Glob)
                ),
                *tests_of(TYPESCRIPT_CODE),
            )),
        }),
    )


class Configure(Protocol):
    @staticmethod
    def __call__(
        texts: OrderedMapping[PurePosixPath, str],
        /,
        *,
        exceptions: Exceptions,
        records: Records,
    ) -> Result[OrderedMapping[str, json.Value], Malformed]: ...


def written_path(mode: KnipMode, *, purpose: ConfigPurpose) -> str:
    suffix = "-audit" if purpose is ConfigPurpose.AUDIT else ""
    match mode:
        case "production":
            return f"{CACHE}/knip{suffix}.json"
        case "tests":
            return f"{CACHE}/knip-tests{suffix}.json"
        case _:
            assert_never(mode)


def configure(mode: KnipMode) -> Configure:
    match mode:
        case "production":
            return production_config
        case "tests":
            return tests_config
        case _:
            assert_never(mode)


def with_fallback_stryker(
    config: OrderedMapping[str, json.Value],
    *,
    paths: OrderedSequence[PurePosixPath],
) -> OrderedMapping[str, json.Value]:
    if not paths:
        return config
    plugin: json.Value = FrozenOrderedDict.of({
        "config": FrozenList(path.as_posix() for path in paths)
    })
    if WORKSPACES not in config:
        return FrozenOrderedDict.of({**config, "stryker": plugin})
    workspaces = json_table(config.get(WORKSPACES))
    root = json_table(workspaces.get(ROOT))
    return FrozenOrderedDict.of({
        **config,
        WORKSPACES: FrozenOrderedDict.of({
            **workspaces,
            ROOT: FrozenOrderedDict.of({**root, "stryker": plugin}),
        }),
    })


@final
@record
class KnipSetup:
    mode: KnipMode
    fallbacks: FrozenList[PurePosixPath] = FrozenList()
    purpose: ConfigPurpose = ConfigPurpose.CHECK


def run(
    setup: KnipSetup,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    records: Records,
) -> Result[Outcome, Malformed]:
    purpose = setup.purpose
    written = written_path(setup.mode, purpose=purpose)
    match configured := configure(setup.mode)(
        texts,
        exceptions=(
            replace(exceptions, entries=FrozenList())
            if purpose is ConfigPurpose.AUDIT
            else exceptions
        ),
        records=records,
    ):
        case Err(error):
            return Err(error)
        case _:
            config = with_fallback_stryker(
                configured.value, paths=setup.fallbacks
            )
    return Ok(
        Outcome(
            lines=FrozenList((written,)),
            writes=FrozenOrderedDict.of({written: dumps(config, default=dict)}),
        ),
    )


@final
@record
class KnipHint:
    type: str
    identifier: str
    workspace: str | None = None


@final
@record
class IgnoredHint:
    name: str
    workspace: str
    listed_in: str


def ignored_hints(hints: Iterable[KnipHint]) -> Iterator[IgnoredHint]:
    return (
        IgnoredHint(
            name=hint.identifier,
            workspace=hint.workspace or ROOT,
            listed_in=listed_in,
        )
        for hint in hints
        if (listed_in := IGNORED.get(hint.type)) is not None
    )


def stale(
    hints: Result[Iterable[KnipHint], Malformed],
    *,
    exceptions: Exceptions,
) -> Result[Outcome, Malformed]:
    match hints:
        case Err(error):
            return Err(error)
        case _:
            paths = manifests(exceptions)

    def issue(hint: IgnoredHint) -> Issue:
        workspace = PurePosixPath(hint.workspace)
        located = paths.get(workspace, workspace)
        return Issue(
            location=f"{EXCEPTIONS} ({located})",
            message=(
                f"unused name `{hint.name}` matches no finding; fix: remove it"
                f" from `{hint.listed_in}`"
            ),
            entry=located.as_posix(),
        )

    issues = FrozenList(
        map(issue, FrozenOrderedSet(ignored_hints(hints.value)))
    )
    return Ok(reported((), stale=issues) if issues else Outcome())
