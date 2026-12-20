from datetime import date, datetime, time
from pathlib import PurePosixPath
from typing import Annotated, Final, Literal, NewType, NotRequired, TypedDict
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base.globs import parse_glob
from checks.base.schema import (
    EMPTY_MAPPING,
    FrozenJsonValue,
    FrozenToml,
    FrozenTomlValue,
    TomlScalar,
)
from checks.base.values import posix
from checks.runtime import schemas
from checks.runtime.decoder import decode_fields
from pydantic import Field, with_config
from std.codec import JsonValue, Toml, TomlValue
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.result import Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from checks.base.globs import Glob, InvalidGlob
lazy from checks.base.schema import Records
lazy from checks.runtime.schemas import Decode, Decoders

from standards_rust.rules.cargo import (
    ARTIFACT,
    CARGO_RECORD,
    COMPILER_MESSAGE,
    Artifact,
    CargoRecord,
    CompilerMessage,
    Diagnostic,
    DiagnosticCode,
    DiagnosticSpan,
    DiagnosticTarget,
    PrimarySpan,
    SecondarySpan,
    StandardsMetadata,
)
from standards_rust.rules.cargo_commands import PROPTEST_GATE
from standards_rust.rules.clippy import (
    BAN_KEYS,
    CLIPPY,
    ClippyBan,
    ClippyConfig,
)
from standards_rust.rules.config import (
    CARGO_CONFIG,
    CARGO_MANIFEST,
    MUTANTS_CONFIG,
    NEXTEST_CONFIG,
    BuildScript,
    CargoConfig,
    CargoInheritance,
    CargoLints,
    CargoManifest,
    CargoPackageTable,
    CargoTarget,
    CargoWorkspace,
    Dependencies,
    Dependency,
    FromWorkspace,
    LintLevel,
    LintSetting,
    LocalDependency,
    MutantsConfig,
    NextestConfig,
    NextestProfile,
    OrdinaryTarget,
    ProcMacroTarget,
    Publish,
    PublishPolicy,
    RetryDeclaration,
    TargetDiscovery,
    WorkspaceDependency,
)
from standards_rust.rules.evidence import (
    FilterMatch,
    Mutant,
    MutationReport,
    NextestList,
    Position,
    Span,
    Summary,
    TestSuite,
    Trial,
)
from standards_rust.rules.public_items import (
    PUBLIC_DOCUMENT,
    EnumInner,
    Identifier,
    ImplBlock,
    PublicDocument,
    PublicEntry,
    PublicInner,
    PublicSpan,
    StructInner,
    TraitInner,
)
from standards_rust.rules.rust_paths import RustPath, rust_path
from standards_rust.rules.rustdoc import (
    RUSTDOC_DOCUMENT,
    RUSTDOC_ENVELOPE,
    AsyncItem,
    DocumentedItem,
    Effect,
    ExplicitImplementation,
    FunctionPointer,
    GeneratedImplementation,
    Implementation,
    ItemId,
    Reference,
    RustdocDocument,
    RustdocEnvelope,
    SynchronousItem,
    TraitBound,
    TraitObject,
)

AUTOMATIC: Final = FrozenList((
    "autolib",
    "autobins",
    "autoexamples",
    "autotests",
    "autobenches",
))


class LintOptions(TypedDict, extra_items=TomlValue):
    level: LintLevel
    priority: NotRequired[int]


type Lint = LintLevel | LintOptions
EMPTY_LINTS: Final = FrozenOrderedDict[str, Lint]()


class LintsFields(TypedDict, total=False, extra_items=TomlValue):
    rust: FrozenOrderedDict[str, Lint]
    clippy: FrozenOrderedDict[str, Lint]
    workspace: bool


CargoDependencyPath = NewType("CargoDependencyPath", str)


class DependencySpec(TypedDict, total=False, extra_items=TomlValue):
    path: CargoDependencyPath
    workspace: bool


type DependencyTable = FrozenOrderedDict[str, str | DependencySpec]
EMPTY_DEPENDENCIES: Final[DependencyTable] = FrozenOrderedDict()


class Inherited(TypedDict, extra_items=TomlValue):
    workspace: bool


class StandardsFields(TypedDict, total=False, extra_items=TomlValue):
    layer: FrozenJsonValue


class MetadataFields(TypedDict, total=False, extra_items=TomlValue):
    standards: StandardsFields


class PackageFields(TypedDict, total=False, extra_items=TomlValue):
    name: str
    publish: bool | FrozenList[str] | Inherited
    build: bool | str
    autolib: bool
    autobins: bool
    autoexamples: bool
    autotests: bool
    autobenches: bool
    metadata: MetadataFields


TargetFields: Final = TypedDict(
    "TargetFields",
    {
        "name": str,
        "path": str,
        "crate-type": FrozenList[str],
        "proc-macro": bool,
    },
    total=False,
    extra_items=TomlValue,
)


PlatformFields: Final = TypedDict(
    "PlatformFields",
    {
        "dependencies": DependencyTable,
        "dev-dependencies": DependencyTable,
        "build-dependencies": DependencyTable,
    },
    total=False,
    extra_items=TomlValue,
)


class SharedPackageFields(TypedDict, total=False, extra_items=TomlValue):
    publish: bool | FrozenList[str]


class WorkspaceFields(TypedDict, total=False, extra_items=TomlValue):
    lints: LintsFields
    members: FrozenList[str]
    dependencies: DependencyTable
    package: SharedPackageFields


ManifestDocument: Final = TypedDict(
    "ManifestDocument",
    {
        "lints": LintsFields,
        "workspace": WorkspaceFields,
        "package": PackageFields,
        "lib": TargetFields,
        "bin": FrozenList[TargetFields],
        "example": FrozenList[TargetFields],
        "test": FrozenList[TargetFields],
        "bench": FrozenList[TargetFields],
        "dependencies": DependencyTable,
        "dev-dependencies": DependencyTable,
        "build-dependencies": DependencyTable,
        "target": FrozenOrderedDict[str, PlatformFields],
    },
    total=False,
    extra_items=TomlValue,
)


def lint_setting(lint: Lint) -> LintSetting:
    match lint:
        case str():
            return LintSetting(level=lint)
        case _:
            return LintSetting(
                level=lint.get("level"),
                priority=lint.get("priority", 0),
            )


def lint_section(
    section: OrderedMapping[str, Lint],
) -> Iterator[tuple[str, LintSetting]]:
    return ((name, lint_setting(lint)) for name, lint in section.items())


def lints_table(fields: LintsFields) -> CargoLints:
    rust = fields.get("rust", EMPTY_LINTS)
    clippy = fields.get("clippy", EMPTY_LINTS)
    return CargoLints(
        rust=FrozenOrderedDict(lint_section(rust)),
        clippy=FrozenOrderedDict(lint_section(clippy)),
        inheritance=CargoInheritance.WORKSPACE
        if fields.get("workspace", False)
        else CargoInheritance.LOCAL,
    )


def dependency(spec: str | DependencySpec) -> Dependency:
    match spec:
        case str():
            return LocalDependency()
        case _:
            path = spec.get("path")
            variant = (
                WorkspaceDependency
                if spec.get("workspace", False)
                else LocalDependency
            )
            return variant(path=PurePosixPath(path) if path else None)


def dependency_table(
    table: OrderedMapping[str, str | DependencySpec],
) -> Dependencies:
    return FrozenOrderedDict(
        (name, dependency(spec)) for name, spec in table.items()
    )


def cargo_target(fields: TargetFields) -> CargoTarget:
    path = fields.get("path")
    variant = (
        ProcMacroTarget if fields.get("proc-macro", False) else OrdinaryTarget
    )
    crate_types = fields.get("crate-type", ())
    return variant(
        name=fields.get("name"),
        path=PurePosixPath(path) if path is not None else None,
        crate_types=FrozenList(crate_types),
    )


def package_publication(fields: PackageFields) -> Publish | FromWorkspace:
    match fields.get("publish", True):
        case {}:
            return FromWorkspace()
        case True:
            return PublishPolicy.UNRESTRICTED
        case False:
            return PublishPolicy.DISABLED
        case registries:
            return FrozenList(registries)


def workspace_publication(fields: SharedPackageFields) -> Publish:
    match fields.get("publish", True):
        case True:
            return PublishPolicy.UNRESTRICTED
        case False:
            return PublishPolicy.DISABLED
        case registries:
            return FrozenList(registries)


def standards_metadata(fields: PackageFields) -> StandardsMetadata | None:
    metadata = fields.get("metadata", MetadataFields())
    if "standards" not in metadata:
        return None
    standards = metadata.get("standards", StandardsFields())
    return StandardsMetadata(layer=standards.get("layer"))


def build_setting(fields: PackageFields) -> BuildScript | PurePosixPath | None:
    match fields.get("build"):
        case True:
            return BuildScript.DEFAULT
        case False:
            return BuildScript.DISABLED
        case str(path):
            return PurePosixPath(path)
        case None:
            return None


def package_table(fields: PackageFields) -> CargoPackageTable:
    return CargoPackageTable(
        name=fields.get("name"),
        publish=package_publication(fields),
        build=build_setting(fields),
        automatic=FrozenOrderedDict(
            (
                key,
                TargetDiscovery.AUTOMATIC
                if value
                else TargetDiscovery.EXPLICIT,
            )
            for key in AUTOMATIC
            if isinstance(value := fields.get(key), bool)
        ),
        standards=standards_metadata(fields),
    )


def cargo_workspace(fields: WorkspaceFields) -> CargoWorkspace:
    shared = fields.get("package", SharedPackageFields())
    return CargoWorkspace(
        lints=lints_table(lints)
        if (lints := fields.get("lints")) is not None
        else None,
        members=FrozenList(fields.get("members", ())),
        dependencies=dependency_table(
            fields.get("dependencies", EMPTY_DEPENDENCIES),
        ),
        publish=workspace_publication(shared),
    )


def dependency_tables(document: ManifestDocument) -> Iterator[Dependencies]:
    platforms = document.get("target", EMPTY_MAPPING).values()
    return (
        dependency_table(found)
        for table in (document, *platforms)
        for found in (
            table.get("dependencies", EMPTY_DEPENDENCIES),
            table.get("dev-dependencies", EMPTY_DEPENDENCIES),
            table.get("build-dependencies", EMPTY_DEPENDENCIES),
        )
    )


def target_tables(
    document: ManifestDocument,
) -> Iterator[tuple[str, FrozenList[CargoTarget]]]:
    groups = (
        ("bin", document.get("bin", ())),
        ("example", document.get("example", ())),
        ("test", document.get("test", ())),
        ("bench", document.get("bench", ())),
    )
    return (
        (kind, FrozenList(map(cargo_target, targets)))
        for kind, targets in groups
    )


def cargo_manifest(document: ManifestDocument) -> CargoManifest:
    workspace = document.get("workspace")
    package = document.get("package")
    library = document.get("lib")
    return CargoManifest(
        lints=lints_table(lints)
        if (lints := document.get("lints")) is not None
        else None,
        workspace=cargo_workspace(workspace) if workspace is not None else None,
        package=package_table(package) if package is not None else None,
        lib=cargo_target(library) if library is not None else None,
        targets=FrozenOrderedDict(target_tables(document)),
        dependencies=FrozenList(dependency_tables(document)),
    )


class EnvValue(TypedDict, extra_items=TomlValue):
    value: str | int
    force: NotRequired[bool]


class EnvFields(TypedDict, total=False, extra_items=TomlValue):
    PROPTEST_CASES: str | int | EnvValue
    PROPTEST_RNG_SEED: str | int | EnvValue
    PROPTEST_RNG_ALGORITHM: str | EnvValue
    PROPTEST_DISABLE_FAILURE_PERSISTENCE: str | EnvValue


@with_config(strict=True)
class CargoConfigDocument(TypedDict, total=False, extra_items=TomlValue):
    env: EnvFields


def cargo_config(document: CargoConfigDocument) -> CargoConfig:
    env = document.get("env", EnvFields())
    setting = env.get("PROPTEST_CASES")
    return CargoConfig(
        proptest_cases=setting.get("value")
        if isinstance(setting, dict)
        else setting,
        forced_proptest_settings=FrozenList(
            key
            for key in PROPTEST_GATE
            if isinstance(value := env.get(key), dict)
            and value.get("force") is True
        ),
    )


GlobPattern = NewType("GlobPattern", str)


@with_config(strict=True)
class MutantsDocument(TypedDict, total=False, extra_items=TomlValue):
    exclude_globs: FrozenList[GlobPattern]
    exclude_re: FrozenList[str]
    examine_globs: FrozenList[GlobPattern]
    examine_re: FrozenList[str]


def parsed_globs(expressions: Iterable[str]) -> FrozenList[Glob | InvalidGlob]:
    return FrozenList(map(parse_glob, expressions))


def mutants_config(document: MutantsDocument) -> MutantsConfig:
    return MutantsConfig(
        exclude_globs=parsed_globs(document.get("exclude_globs", ())),
        exclude_re=FrozenList(document.get("exclude_re", ())),
        examine_globs=parsed_globs(document.get("examine_globs", ())),
        examine_re=FrozenList(document.get("examine_re", ())),
    )


class NextestOverride(TypedDict, total=False, extra_items=TomlValue):
    retries: TomlValue


class NextestProfileFields(TypedDict, total=False, extra_items=TomlValue):
    retries: TomlValue
    overrides: FrozenList[NextestOverride]


@with_config(strict=True)
class NextestDocument(TypedDict, total=False, extra_items=TomlValue):
    profile: FrozenOrderedDict[str, NextestProfileFields]
    retries: TomlValue


def nextest_profile(fields: NextestProfileFields) -> NextestProfile:
    return NextestProfile(
        retries=RetryDeclaration.PRESENT
        if "retries" in fields
        else RetryDeclaration.ABSENT,
        overrides=FrozenList(
            RetryDeclaration.PRESENT
            if "retries" in entry
            else RetryDeclaration.ABSENT
            for entry in fields.get("overrides", ())
        ),
    )


def nextest_config(document: NextestDocument) -> NextestConfig:
    profiles = document.get("profile", EMPTY_MAPPING)
    return NextestConfig(
        retries=RetryDeclaration.PRESENT
        if "retries" in document
        else RetryDeclaration.ABSENT,
        profiles=FrozenList(
            nextest_profile(fields) for fields in profiles.values()
        ),
    )


class RustdocSpan(TypedDict, total=False, extra_items=JsonValue):
    filename: str
    begin: FrozenList[JsonValue]


class RustdocPath(TypedDict, total=False, extra_items=JsonValue):
    path: FrozenList[JsonValue]


class TypeOwner(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue


class TypeAlias(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue
    type: JsonValue


RustdocTraitPath = NewType("RustdocTraitPath", str)


class TraitReference(TypedDict, total=False, extra_items=JsonValue):
    id: int | str
    path: RustdocTraitPath
    args: JsonValue


class BoundPayload(TypedDict, extra_items=JsonValue):
    trait: TraitReference


class ObjectPayload(TypedDict, extra_items=JsonValue):
    traits: FrozenList[BoundPayload]


class ImplementationPayload(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue
    trait: TraitReference | None
    items: FrozenList[int | str]
    is_synthetic: bool
    blanket_impl: JsonValue


class Signature(TypedDict, total=False, extra_items=JsonValue):
    inputs: JsonValue


class FunctionHeader(TypedDict, total=False, extra_items=JsonValue):
    is_async: bool


class Function(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue
    sig: Signature
    header: FunctionHeader


class RustdocInner(TypedDict, total=False, extra_items=JsonValue):
    function: Function
    struct_field: JsonValue
    struct: TypeOwner
    enum: TypeOwner
    union: TypeOwner
    trait: TypeOwner
    type_alias: TypeAlias
    impl: ImplementationPayload


class RustdocItem(TypedDict, extra_items=JsonValue):
    crate_id: int
    inner: RustdocInner
    name: NotRequired[str | None]
    span: NotRequired[RustdocSpan | None]


class RustdocEnvelopePayload(TypedDict, total=False, extra_items=JsonValue):
    format_version: int | None


def rustdoc_envelope(payload: RustdocEnvelopePayload) -> RustdocEnvelope:
    return RustdocEnvelope(format_version=payload.get("format_version"))


RustdocPathId = NewType("RustdocPathId", str)


class RustdocPayload(TypedDict, extra_items=JsonValue):
    index: FrozenOrderedDict[str, RustdocItem]
    paths: FrozenOrderedDict[RustdocPathId, RustdocPath]


UNKNOWN_TRAIT: Final = RustdocTraitPath("<unknown trait>")


def reference(trait: TraitReference) -> Reference:
    return Reference(
        id=ItemId(text=str(trait.get("id"))),
        path=rust_path(trait.get("path", UNKNOWN_TRAIT)),
    )


def trait_object(found: ObjectPayload) -> Effect:
    return TraitObject(
        traits=FrozenList(
            reference(bound.get("trait")) for bound in found.get("traits")
        ),
    )


def trait_bound(found: BoundPayload) -> Effect:
    return TraitBound(trait=reference(found.get("trait")))


@do
def object_effect(value: JsonValue) -> Steps[Effect, Malformed]:
    fields = yield from decode_fields(value, ObjectPayload)
    return trait_object(fields)


@do
def bound_effect(value: JsonValue) -> Steps[Effect, Malformed]:
    fields = yield from decode_fields(value, BoundPayload)
    return trait_bound(fields)


def effects(
    node: JsonValue | FrozenJsonValue,
) -> Iterator[Result[Effect, Malformed]]:
    match node:
        case list() | tuple() | FrozenList():
            for value in node:
                yield from effects(value)
        case dict() | FrozenOrderedDict():
            match node:
                case {"dyn_trait": payload}:
                    yield object_effect(payload)
                case {"function_pointer": _}:
                    yield Ok(FunctionPointer())
                case fields:
                    if "trait_bound" in fields:
                        bound = fields.get("trait_bound")
                        yield bound_effect(bound)
                    for value in fields.values():
                        yield from effects(value)
        case _:
            return


def item_parts(inner: RustdocInner) -> Iterator[JsonValue]:
    function = inner.get("function", Function())
    signature = function.get("sig", Signature())
    yield signature.get("inputs")
    yield function.get("generics")
    yield inner.get("struct_field")
    owners = (
        inner.get("struct"),
        inner.get("enum"),
        inner.get("union"),
        inner.get("trait"),
    )
    yield from (owner.get("generics") for owner in owners if owner is not None)
    alias = inner.get("type_alias", TypeAlias())
    yield alias.get("generics")
    yield alias.get("type")
    impl = inner.get("impl", ImplementationPayload())
    yield impl.get("generics")
    trait = impl.get("trait")
    if trait is not None:
        yield trait.get("args")


def implementation(payload: ImplementationPayload) -> Implementation:
    trait = payload.get("trait")
    variant = (
        GeneratedImplementation
        if payload.get("is_synthetic", False)
        or payload.get("blanket_impl") is not None
        else ExplicitImplementation
    )
    return variant(
        trait=reference(trait) if trait is not None else None,
        items=FrozenList(
            ItemId(text=str(member)) for member in payload.get("items", ())
        ),
    )


def is_async(inner: RustdocInner) -> bool:
    function = inner.get("function", Function())
    header = function.get("header", FunctionHeader())
    return header.get("is_async", False)


@do
def documented_item(
    key: str,
    *,
    item: RustdocItem,
) -> Steps[tuple[ItemId, DocumentedItem], Malformed]:
    inner = item.get("inner")
    found = yield from collected(
        effect for part in item_parts(inner) for effect in effects(part)
    )
    span = item.get("span") or RustdocSpan()
    begin = span.get("begin", ())
    line = next(iter(begin), None)
    filename = span.get("filename", "?")
    variant = AsyncItem if is_async(inner) else SynchronousItem
    return (
        ItemId(text=key),
        DocumentedItem(
            crate_id=item.get("crate_id"),
            implementation=implementation(
                inner.get("impl", ImplementationPayload()),
            ),
            item=variant(
                name=item.get("name") or "impl",
                path=PurePosixPath(filename),
                line=line
                if isinstance(line, int) and not isinstance(line, bool)
                else 0,
                effects=found,
            ),
        ),
    )


def item_path(entry: RustdocPath) -> RustPath:
    return RustPath(
        segments=FrozenList(
            part for part in entry.get("path", ()) if isinstance(part, str)
        ),
    )


@do
def rustdoc_document(
    payload: RustdocPayload,
) -> Steps[RustdocDocument, Malformed]:
    items = yield from collected(
        documented_item(key, item=item)
        for key, item in payload.get("index").items()
    )
    return RustdocDocument(
        index=FrozenOrderedDict(items),
        paths=FrozenOrderedDict(
            (ItemId(text=identifier), path)
            for identifier, entry in payload.get("paths").items()
            if (path := item_path(entry)).segments
        ),
    )


ImplFields: Final = TypedDict(
    "ImplFields",
    {"for": FrozenJsonValue, "items": FrozenList[Identifier]},
    total=False,
    extra_items=JsonValue,
)


class StructFields(TypedDict, total=False, extra_items=JsonValue):
    kind: FrozenJsonValue
    fields: FrozenList[Identifier]


class EnumFields(TypedDict, total=False, extra_items=JsonValue):
    variants: FrozenList[Identifier]


class TraitFields(TypedDict, total=False, extra_items=JsonValue):
    items: FrozenList[Identifier]


class PublicSpanFields(TypedDict, total=False, extra_items=JsonValue):
    filename: str
    begin: FrozenList[int]
    end: FrozenList[int]


class PublicInnerPayload(TypedDict, total=False, extra_items=JsonValue):
    struct: StructFields | None
    union: StructFields | None
    enum: EnumFields | None
    trait: TraitFields | None
    impl: ImplFields | None
    function: FrozenJsonValue
    constant: FrozenJsonValue
    static: FrozenJsonValue
    type_alias: FrozenJsonValue
    macro: FrozenJsonValue


class PublicEntryPayload(TypedDict, extra_items=JsonValue):
    crate_id: int
    inner: PublicInnerPayload
    name: NotRequired[str | None]
    span: NotRequired[PublicSpanFields | None]
    visibility: NotRequired[FrozenJsonValue]


class PublicPayload(TypedDict, extra_items=JsonValue):
    index: FrozenOrderedDict[str, PublicEntryPayload]


def impl_block(fields: ImplFields) -> ImplBlock:
    return ImplBlock(
        target=fields.get("for"),
        items=FrozenList(fields.get("items", ())),
    )


def struct_inner(fields: StructFields) -> StructInner:
    return StructInner(
        kind=fields.get("kind"),
        fields=FrozenList(fields.get("fields", ())),
    )


def public_span(fields: PublicSpanFields) -> PublicSpan:
    return PublicSpan(
        filename=fields.get("filename", "?"),
        begin=FrozenList(fields.get("begin", ())),
        end=FrozenList(fields.get("end", ())),
    )


def public_inner(inner: PublicInnerPayload) -> PublicInner:
    struct, union = inner.get("struct"), inner.get("union")
    enum, trait, impl = inner.get("enum"), inner.get("trait"), inner.get("impl")
    return PublicInner(
        struct=struct_inner(struct) if struct is not None else None,
        union=struct_inner(union) if union is not None else None,
        enum=EnumInner(variants=FrozenList(enum.get("variants", ())))
        if enum is not None
        else None,
        trait=TraitInner(items=FrozenList(trait.get("items", ())))
        if trait is not None
        else None,
        impl=impl_block(impl) if impl is not None else None,
        function=inner.get("function"),
        constant=inner.get("constant"),
        static=inner.get("static"),
        type_alias=inner.get("type_alias"),
        macro=inner.get("macro"),
    )


def public_entry(payload: PublicEntryPayload) -> PublicEntry:
    span = payload.get("span")
    return PublicEntry(
        crate_id=payload.get("crate_id"),
        inner=public_inner(payload.get("inner")),
        name=payload.get("name"),
        span=public_span(span) if span is not None else None,
        visibility=payload.get("visibility"),
    )


def public_document(payload: PublicPayload) -> PublicDocument:
    return PublicDocument(
        index=FrozenOrderedDict(
            (key, public_entry(entry))
            for key, entry in payload.get("index").items()
        ),
    )


class FilterMatchFields(TypedDict, extra_items=JsonValue):
    status: Literal["matches", "mismatch"]


ListedTest: Final = TypedDict(
    "ListedTest",
    {"filter-match": FilterMatchFields},
    extra_items=JsonValue,
)


class SuitePayload(TypedDict, extra_items=JsonValue):
    status: str
    testcases: FrozenOrderedDict[str, ListedTest]


NextestListing: Final = TypedDict(
    "NextestListing",
    {"rust-suites": FrozenOrderedDict[str, SuitePayload]},
    extra_items=JsonValue,
)


def filter_match(case: ListedTest) -> FilterMatch:
    found = case.get("filter-match")
    return FilterMatch(status=found.get("status"))


def test_suite(suite: SuitePayload) -> TestSuite:
    return TestSuite(
        status=suite.get("status"),
        testcases=FrozenOrderedDict(
            (name, filter_match(case))
            for name, case in suite.get("testcases").items()
        ),
    )


def nextest_list(listing: NextestListing) -> NextestList:
    return NextestList(
        suites=FrozenOrderedDict(
            (binary, test_suite(suite))
            for binary, suite in listing.get("rust-suites").items()
        ),
    )


class MutatedFunction(TypedDict, extra_items=JsonValue):
    function_name: str


class PositionFields(TypedDict, extra_items=JsonValue):
    line: int


class SpanFields(TypedDict, extra_items=JsonValue):
    start: PositionFields


MutantFile = NewType("MutantFile", str)


class MutantPayload(TypedDict, extra_items=JsonValue):
    file: MutantFile
    name: str
    package: str
    span: NotRequired[SpanFields | None]
    function: NotRequired[MutatedFunction | None]


class Mutated(TypedDict, extra_items=JsonValue):
    Mutant: MutantPayload


class TrialPayload(TypedDict, extra_items=JsonValue):
    scenario: Literal["Baseline"] | Mutated
    summary: Summary


class ReportPayload(TypedDict, extra_items=JsonValue):
    outcomes: FrozenList[TrialPayload]


def mutant_span(fields: SpanFields) -> Span:
    start = fields.get("start")
    return Span(start=Position(line=start.get("line")))


def mutant(payload: MutantPayload) -> Mutant:
    function = payload.get("function")
    filename = payload.get("file")
    return Mutant(
        file=PurePosixPath(posix(filename)),
        name=payload.get("name"),
        package=payload.get("package"),
        span=mutant_span(span)
        if (span := payload.get("span")) is not None
        else None,
        function=function.get("function_name")
        if function is not None
        else None,
    )


def mutants(payload: Iterable[MutantPayload]) -> FrozenList[Mutant]:
    return FrozenList(map(mutant, payload))


def trial(payload: TrialPayload) -> Trial:
    scenario = payload.get("scenario")
    return Trial(
        mutant=None
        if scenario == "Baseline"
        else mutant(scenario.get("Mutant")),
        summary=payload.get("summary"),
    )


def mutation_report(payload: ReportPayload) -> MutationReport:
    outcomes = payload.get("outcomes")
    return MutationReport(outcomes=FrozenList(map(trial, outcomes)))


class CargoRecordPayload(TypedDict, extra_items=JsonValue):
    reason: str


class ArtifactPayload(TypedDict, extra_items=JsonValue):
    manifest_path: PurePosixPath


class DiagnosticSpanFields(TypedDict, extra_items=JsonValue):
    file_name: str
    is_primary: bool
    line_start: NotRequired[int | None]


class DiagnosticCodeFields(TypedDict, extra_items=JsonValue):
    code: str


class DiagnosticFields(TypedDict, extra_items=JsonValue):
    message: str
    level: str
    code: NotRequired[DiagnosticCodeFields | None]
    spans: NotRequired[FrozenList[DiagnosticSpanFields]]
    rendered: NotRequired[str | None]


class DiagnosticTargetFields(TypedDict, extra_items=JsonValue):
    src_path: PurePosixPath


class CompilerMessagePayload(TypedDict, extra_items=JsonValue):
    target: DiagnosticTargetFields
    message: DiagnosticFields


def cargo_record(payload: CargoRecordPayload) -> CargoRecord:
    return CargoRecord(reason=payload.get("reason"))


def artifact(payload: ArtifactPayload) -> Artifact:
    return Artifact(manifest_path=payload.get("manifest_path"))


def diagnostic_span(fields: DiagnosticSpanFields) -> DiagnosticSpan:
    variant = PrimarySpan if fields.get("is_primary") else SecondarySpan
    return variant(
        file_name=fields.get("file_name"),
        line_start=fields.get("line_start"),
    )


def diagnostic(fields: DiagnosticFields) -> Diagnostic:
    code = fields.get("code")
    spans = fields.get("spans", ())
    return Diagnostic(
        message=fields.get("message"),
        level=fields.get("level"),
        code=DiagnosticCode(code=code.get("code"))
        if code is not None
        else None,
        spans=FrozenList(map(diagnostic_span, spans)),
        rendered=fields.get("rendered"),
    )


def compiler_message(payload: CompilerMessagePayload) -> CompilerMessage:
    target = payload.get("target")
    return CompilerMessage(
        target=DiagnosticTarget(src_path=target.get("src_path")),
        message=diagnostic(payload.get("message")),
    )


type ClippyValue = FrozenToml[
    Annotated[TomlScalar, Field(union_mode="left_to_right")]
]


BanOptions: Final = TypedDict(
    "BanOptions",
    {
        "path": str,
        "reason": NotRequired[str],
        "replacement": NotRequired[str],
        "allow-invalid": NotRequired[bool],
    },
    extra_items=ClippyValue,
)


type BanSetting = str | BanOptions

ClippyDocument: Final = TypedDict(
    "ClippyDocument",
    {
        "disallowed-types": FrozenList[BanSetting],
        "disallowed-methods": FrozenList[BanSetting],
        "disallowed-macros": FrozenList[BanSetting],
    },
    total=False,
    extra_items=ClippyValue,
)
_: Final = (
    with_config(strict=True)(ManifestDocument),
    with_config(strict=True)(ClippyDocument),
)


def clippy_ban(setting: BanSetting) -> ClippyBan:
    match setting:
        case str():
            return ClippyBan(
                path=rust_path(setting), options=FrozenOrderedDict()
            )
        case _:
            return ClippyBan(
                path=rust_path(setting.get("path")),
                options=FrozenOrderedDict(
                    (key, option)
                    for key, option in setting.items()
                    if key != "path"
                ),
            )


def frozen_setting(
    value: FrozenTomlValue | FrozenList[BanSetting] | BanOptions,
) -> FrozenTomlValue:
    match value:
        case FrozenList():
            return FrozenList(map(frozen_setting, value))
        case (
            bool()
            | int()
            | float()
            | str()
            | datetime()
            | date()
            | time()
            | FrozenOrderedDict()
        ):
            return value
        case _:
            return FrozenOrderedDict.of(value)


def clippy_bans(settings: Iterable[BanSetting]) -> FrozenList[ClippyBan]:
    return FrozenList(map(clippy_ban, settings))


def clippy_config(document: ClippyDocument) -> ClippyConfig:
    return ClippyConfig(
        disallowed_types=clippy_bans(document.get("disallowed-types", ())),
        disallowed_methods=clippy_bans(document.get("disallowed-methods", ())),
        disallowed_macros=clippy_bans(document.get("disallowed-macros", ())),
        settings=FrozenOrderedDict(
            (key, frozen_setting(value))
            for key, value in document.items()
            if key not in BAN_KEYS
        ),
    )


decode_manifest: Final[Decode[CargoManifest]] = schemas.converted(
    Toml(ManifestDocument).parse,
    into=cargo_manifest,
)
decode_cargo_config: Final[Decode[CargoConfig]] = schemas.converted(
    Toml(CargoConfigDocument).parse,
    into=cargo_config,
)
decode_clippy: Final[Decode[ClippyConfig]] = schemas.converted(
    Toml(ClippyDocument).parse,
    into=clippy_config,
)
decode_mutants_config: Final[Decode[MutantsConfig]] = schemas.converted(
    Toml(MutantsDocument).parse,
    into=mutants_config,
)
decode_nextest_config: Final[Decode[NextestConfig]] = schemas.converted(
    Toml(NextestDocument).parse,
    into=nextest_config,
)
decode_nextest_list: Final[Decode[NextestList]] = schemas.payload(
    "json",
    payload=NextestListing,
    into=nextest_list,
)
decode_mutants: Final[Decode[FrozenList[Mutant]]] = schemas.payload(
    "json",
    payload=FrozenList[MutantPayload],
    into=mutants,
)
decode_mutation_report: Final[Decode[MutationReport]] = schemas.payload(
    "json",
    payload=ReportPayload,
    into=mutation_report,
)
decode_public: Final[Decode[PublicDocument]] = schemas.payload(
    "json",
    payload=PublicPayload,
    into=public_document,
)
read_rustdoc: Final = schemas.unconverted("json", payload=RustdocPayload)


def decode_rustdoc(text: str) -> Result[RustdocDocument, Malformed]:
    match read_rustdoc(text):
        case std.result.Ok(payload):
            return rustdoc_document(payload)
        case failure:
            return std.result.Err(failure.error)


DECODERS: Final[Decoders] = schemas.DECODERS | FrozenOrderedDict((
    schemas.declared(
        ARTIFACT,
        decode=schemas.payload(
            "json",
            payload=ArtifactPayload,
            into=artifact,
        ),
    ),
    schemas.declared(CARGO_CONFIG, decode=decode_cargo_config),
    schemas.declared(CARGO_MANIFEST, decode=decode_manifest),
    schemas.declared(
        CARGO_RECORD,
        decode=schemas.payload(
            "json",
            payload=CargoRecordPayload,
            into=cargo_record,
        ),
    ),
    schemas.declared(CLIPPY, decode=decode_clippy),
    schemas.declared(
        COMPILER_MESSAGE,
        decode=schemas.payload(
            "json",
            payload=CompilerMessagePayload,
            into=compiler_message,
        ),
    ),
    schemas.declared(MUTANTS_CONFIG, decode=decode_mutants_config),
    schemas.declared(NEXTEST_CONFIG, decode=decode_nextest_config),
    schemas.declared(PUBLIC_DOCUMENT, decode=decode_public),
    schemas.declared(
        RUSTDOC_ENVELOPE,
        decode=schemas.payload(
            "json",
            payload=RustdocEnvelopePayload,
            into=rustdoc_envelope,
        ),
    ),
    schemas.declared(RUSTDOC_DOCUMENT, decode=decode_rustdoc),
))


def staged(want: schemas.Want) -> Records:
    return schemas.staged(DECODERS, want=want)
