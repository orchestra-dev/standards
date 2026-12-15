from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Final, Literal, NotRequired, TypedDict
lazy from collections.abc import Iterator

from checks.base.globs import parse_glob
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import posix
from checks.runtime import schemas
from std.collections import FrozenList, FrozenOrderedDict
from std.decode import validated
from std.result import Err, Ok, Result, collected
from std.schema import JsonValue, Malformed, TomlValue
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
    SpanRole,
    StandardsMetadata,
)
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
    CargoTargetKind,
    CargoWorkspace,
    Dependencies,
    Dependency,
    FromWorkspace,
    LintLevel,
    LintSetting,
    MutantsConfig,
    NextestConfig,
    NextestProfile,
    Publish,
    PublishPolicy,
    RetryDeclaration,
    TargetDiscovery,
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
    DocumentedItem,
    Effect,
    FunctionKind,
    FunctionPointer,
    Implementation,
    ImplementationKind,
    Item,
    ItemId,
    Reference,
    RustdocDocument,
    RustdocEnvelope,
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


class LintsFields(TypedDict, total=False, extra_items=TomlValue):
    rust: Mapping[str, Lint]
    clippy: Mapping[str, Lint]
    workspace: bool


class DependencySpec(TypedDict, total=False, extra_items=TomlValue):
    path: str
    workspace: bool


type DependencyTable = Mapping[str, str | DependencySpec]


class Inherited(TypedDict, extra_items=TomlValue):
    workspace: bool


class StandardsFields(TypedDict, total=False, extra_items=TomlValue):
    layer: JsonValue


class MetadataFields(TypedDict, total=False, extra_items=TomlValue):
    standards: StandardsFields


class PackageFields(TypedDict, total=False, extra_items=TomlValue):
    name: str
    publish: bool | Sequence[str] | Inherited
    build: bool | str
    autolib: bool
    autobins: bool
    autoexamples: bool
    autotests: bool
    autobenches: bool
    metadata: MetadataFields


TargetFields: Final = TypedDict(
    "TargetFields",
    {"name": str, "path": str, "crate-type": Sequence[str], "proc-macro": bool},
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
    publish: bool | Sequence[str]


class WorkspaceFields(TypedDict, total=False, extra_items=TomlValue):
    lints: LintsFields
    members: Sequence[str]
    dependencies: DependencyTable
    package: SharedPackageFields


ManifestDocument: Final = TypedDict(
    "ManifestDocument",
    {
        "lints": LintsFields,
        "workspace": WorkspaceFields,
        "package": PackageFields,
        "lib": TargetFields,
        "bin": Sequence[TargetFields],
        "example": Sequence[TargetFields],
        "test": Sequence[TargetFields],
        "bench": Sequence[TargetFields],
        "dependencies": DependencyTable,
        "dev-dependencies": DependencyTable,
        "build-dependencies": DependencyTable,
        "target": Mapping[str, PlatformFields],
    },
    total=False,
    extra_items=TomlValue,
)


def lint_setting(lint: Lint) -> LintSetting:
    if isinstance(lint, str):
        return LintSetting(level=lint)
    return LintSetting(
        level=lint.get("level"),
        priority=lint.get("priority", 0),
    )


def lint_section(
    section: Mapping[str, Lint],
) -> FrozenOrderedDict[str, LintSetting]:
    return FrozenOrderedDict(
        (name, lint_setting(lint)) for name, lint in section.items()
    )


def lints_table(fields: LintsFields) -> CargoLints:
    return CargoLints(
        rust=lint_section(fields.get("rust", EMPTY_MAPPING)),
        clippy=lint_section(fields.get("clippy", EMPTY_MAPPING)),
        inheritance=CargoInheritance.WORKSPACE
        if fields.get("workspace", False)
        else CargoInheritance.LOCAL,
    )


def dependency(spec: str | DependencySpec) -> Dependency:
    if isinstance(spec, str):
        return Dependency()
    path = spec.get("path")
    return Dependency(
        path=PurePosixPath(path) if path else None,
        inheritance=CargoInheritance.WORKSPACE
        if spec.get("workspace", False)
        else CargoInheritance.LOCAL,
    )


def dependency_table(table: DependencyTable) -> Dependencies:
    return FrozenOrderedDict(
        (name, dependency(spec)) for name, spec in table.items()
    )


def cargo_target(fields: TargetFields) -> CargoTarget:
    path = fields.get("path")
    return CargoTarget(
        name=fields.get("name"),
        path=PurePosixPath(path) if path is not None else None,
        crate_types=FrozenList(fields.get("crate-type", ())),
        kind=CargoTargetKind.PROC_MACRO
        if fields.get("proc-macro", False)
        else CargoTargetKind.ORDINARY,
    )


def package_publication(fields: PackageFields) -> Publish | FromWorkspace:
    value = fields.get("publish", True)
    match value:
        case Mapping():
            return FromWorkspace()
        case True:
            return PublishPolicy.UNRESTRICTED
        case False:
            return PublishPolicy.DISABLED
        case _:
            return FrozenList(value)


def workspace_publication(fields: SharedPackageFields) -> Publish:
    value = fields.get("publish", True)
    match value:
        case True:
            return PublishPolicy.UNRESTRICTED
        case False:
            return PublishPolicy.DISABLED
        case _:
            return FrozenList(value)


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
            fields.get("dependencies", EMPTY_MAPPING),
        ),
        publish=workspace_publication(shared),
    )


def dependency_tables(document: ManifestDocument) -> FrozenList[Dependencies]:
    platforms = document.get("target", EMPTY_MAPPING).values()
    return FrozenList(
        dependency_table(found)
        for table in (document, *platforms)
        for found in (
            table.get("dependencies", EMPTY_MAPPING),
            table.get("dev-dependencies", EMPTY_MAPPING),
            table.get("build-dependencies", EMPTY_MAPPING),
        )
    )


def target_tables(
    document: ManifestDocument,
) -> FrozenOrderedDict[str, FrozenList[CargoTarget]]:
    return FrozenOrderedDict((
        ("bin", FrozenList(map(cargo_target, document.get("bin", ())))),
        ("example", FrozenList(map(cargo_target, document.get("example", ())))),
        ("test", FrozenList(map(cargo_target, document.get("test", ())))),
        ("bench", FrozenList(map(cargo_target, document.get("bench", ())))),
    ))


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
        targets=target_tables(document),
        dependencies=dependency_tables(document),
    )


class EnvValue(TypedDict, extra_items=TomlValue):
    value: str | int


class EnvFields(TypedDict, total=False, extra_items=TomlValue):
    PROPTEST_CASES: str | int | EnvValue


class CargoConfigDocument(TypedDict, total=False, extra_items=TomlValue):
    env: EnvFields


def cargo_config(document: CargoConfigDocument) -> CargoConfig:
    env = document.get("env", EnvFields())
    setting = env.get("PROPTEST_CASES")
    return CargoConfig(
        proptest_cases=setting.get("value")
        if isinstance(setting, Mapping)
        else setting,
    )


class MutantsDocument(TypedDict, total=False, extra_items=TomlValue):
    exclude_globs: Sequence[str]
    exclude_re: Sequence[str]
    examine_globs: Sequence[str]
    examine_re: Sequence[str]


def mutants_config(document: MutantsDocument) -> MutantsConfig:
    return MutantsConfig(
        exclude_globs=FrozenList(
            map(parse_glob, document.get("exclude_globs", ())),
        ),
        exclude_re=FrozenList(document.get("exclude_re", ())),
        examine_globs=FrozenList(
            map(parse_glob, document.get("examine_globs", ())),
        ),
        examine_re=FrozenList(document.get("examine_re", ())),
    )


class NextestOverride(TypedDict, total=False, extra_items=TomlValue):
    retries: TomlValue


class NextestProfileFields(TypedDict, total=False, extra_items=TomlValue):
    retries: TomlValue
    overrides: Sequence[NextestOverride]


class NextestDocument(TypedDict, total=False, extra_items=TomlValue):
    profile: Mapping[str, NextestProfileFields]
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
    return NextestConfig(
        retries=RetryDeclaration.PRESENT
        if "retries" in document
        else RetryDeclaration.ABSENT,
        profiles=FrozenList(
            map(
                nextest_profile,
                document.get("profile", EMPTY_MAPPING).values(),
            ),
        ),
    )


class RustdocSpan(TypedDict, total=False, extra_items=JsonValue):
    filename: str
    begin: Sequence[JsonValue]


class RustdocPath(TypedDict, total=False, extra_items=JsonValue):
    path: Sequence[JsonValue]


class TypeOwner(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue


class TypeAlias(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue
    type: JsonValue


class TraitReference(TypedDict, total=False, extra_items=JsonValue):
    id: int | str
    path: str
    args: JsonValue


class BoundPayload(TypedDict, extra_items=JsonValue):
    trait: TraitReference


class ObjectPayload(TypedDict, extra_items=JsonValue):
    traits: Sequence[BoundPayload]


class ImplementationPayload(TypedDict, total=False, extra_items=JsonValue):
    generics: JsonValue
    trait: TraitReference | None
    items: Sequence[int | str]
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


class RustdocPayload(TypedDict, extra_items=JsonValue):
    index: Mapping[str, RustdocItem]
    paths: Mapping[str, RustdocPath]


UNKNOWN_TRAIT: Final = "<unknown trait>"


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


def effects(node: JsonValue) -> Iterator[Result[Effect, Malformed]]:
    if isinstance(node, list | tuple):
        for value in node:
            yield from effects(value)
    if not isinstance(node, Mapping):
        return
    match node:
        case {"dyn_trait": payload}:
            yield validated(payload, ObjectPayload) >> trait_object
        case {"function_pointer": _}:
            yield Ok(FunctionPointer())
        case fields:
            if "trait_bound" in fields:
                bound = fields.get("trait_bound")
                yield validated(bound, BoundPayload) >> trait_bound
            for value in fields.values():
                yield from effects(value)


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
    return Implementation(
        trait=reference(trait) if trait is not None else None,
        items=FrozenList(
            ItemId(text=str(member)) for member in payload.get("items", ())
        ),
        kind=ImplementationKind.GENERATED
        if payload.get("is_synthetic", False)
        or payload.get("blanket_impl") is not None
        else ImplementationKind.EXPLICIT,
    )


def is_async(inner: RustdocInner) -> bool:
    function = inner.get("function", Function())
    header = function.get("header", FunctionHeader())
    return header.get("is_async", False)


def documented_item(
    key: str,
    *,
    item: RustdocItem,
) -> Result[tuple[ItemId, DocumentedItem], Malformed]:
    inner = item.get("inner")
    found = collected(
        effect for part in item_parts(inner) for effect in effects(part)
    )
    if isinstance(found, Err):
        return Err(found.error)
    span = item.get("span") or RustdocSpan()
    line = next(iter(span.get("begin", ())), None)
    return Ok((
        ItemId(text=key),
        DocumentedItem(
            crate_id=item.get("crate_id"),
            implementation=implementation(
                inner.get("impl", ImplementationPayload()),
            ),
            item=Item(
                name=item.get("name") or "impl",
                path=PurePosixPath(span.get("filename", "?")),
                line=line
                if isinstance(line, int) and not isinstance(line, bool)
                else 0,
                function_kind=FunctionKind.ASYNC
                if is_async(inner)
                else FunctionKind.SYNC,
                effects=found.value,
            ),
        ),
    ))


def item_path(entry: RustdocPath) -> RustPath:
    return RustPath(
        segments=FrozenList(
            part for part in entry.get("path", ()) if isinstance(part, str)
        ),
    )


def rustdoc_document(
    payload: RustdocPayload,
) -> Result[RustdocDocument, Malformed]:
    items = collected(
        documented_item(key, item=item)
        for key, item in payload.get("index").items()
    )
    if isinstance(items, Err):
        return Err(items.error)
    return Ok(
        RustdocDocument(
            index=FrozenOrderedDict(items.value),
            paths=FrozenOrderedDict(
                (ItemId(text=identifier), path)
                for identifier, entry in payload.get("paths").items()
                if (path := item_path(entry)).segments
            ),
        ),
    )


ImplFields: Final = TypedDict(
    "ImplFields",
    {"for": JsonValue, "items": Sequence[Identifier]},
    total=False,
    extra_items=JsonValue,
)


class StructFields(TypedDict, total=False, extra_items=JsonValue):
    kind: JsonValue
    fields: Sequence[Identifier]


class EnumFields(TypedDict, total=False, extra_items=JsonValue):
    variants: Sequence[Identifier]


class TraitFields(TypedDict, total=False, extra_items=JsonValue):
    items: Sequence[Identifier]


class PublicSpanFields(TypedDict, total=False, extra_items=JsonValue):
    filename: str
    begin: Sequence[int]
    end: Sequence[int]


class PublicInnerPayload(TypedDict, total=False, extra_items=JsonValue):
    struct: StructFields | None
    union: StructFields | None
    enum: EnumFields | None
    trait: TraitFields | None
    impl: ImplFields | None
    function: JsonValue
    constant: JsonValue
    static: JsonValue
    type_alias: JsonValue
    macro: JsonValue


class PublicEntryPayload(TypedDict, extra_items=JsonValue):
    crate_id: int
    inner: PublicInnerPayload
    name: NotRequired[str | None]
    span: NotRequired[PublicSpanFields | None]
    visibility: NotRequired[JsonValue]


class PublicPayload(TypedDict, extra_items=JsonValue):
    index: Mapping[str, PublicEntryPayload]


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
    testcases: Mapping[str, ListedTest]


NextestListing: Final = TypedDict(
    "NextestListing",
    {"rust-suites": Mapping[str, SuitePayload]},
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


class MutantPayload(TypedDict, extra_items=JsonValue):
    file: str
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
    outcomes: Sequence[TrialPayload]


def mutant_span(fields: SpanFields) -> Span:
    start = fields.get("start")
    return Span(start=Position(line=start.get("line")))


def mutant(payload: MutantPayload) -> Mutant:
    function = payload.get("function")
    return Mutant(
        file=PurePosixPath(posix(payload.get("file"))),
        name=payload.get("name"),
        package=payload.get("package"),
        span=mutant_span(span)
        if (span := payload.get("span")) is not None
        else None,
        function=function.get("function_name")
        if function is not None
        else None,
    )


def mutants(payload: Sequence[MutantPayload]) -> FrozenList[Mutant]:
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
    return MutationReport(
        outcomes=FrozenList(map(trial, payload.get("outcomes"))),
    )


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
    spans: NotRequired[Sequence[DiagnosticSpanFields]]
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
    return DiagnosticSpan(
        file_name=fields.get("file_name"),
        role=SpanRole.PRIMARY
        if fields.get("is_primary")
        else SpanRole.SECONDARY,
        line_start=fields.get("line_start"),
    )


def diagnostic(fields: DiagnosticFields) -> Diagnostic:
    code = fields.get("code")
    return Diagnostic(
        message=fields.get("message"),
        level=fields.get("level"),
        code=DiagnosticCode(code=code.get("code"))
        if code is not None
        else None,
        spans=FrozenList(map(diagnostic_span, fields.get("spans", ()))),
        rendered=fields.get("rendered"),
    )


def compiler_message(payload: CompilerMessagePayload) -> CompilerMessage:
    target = payload.get("target")
    return CompilerMessage(
        target=DiagnosticTarget(src_path=target.get("src_path")),
        message=diagnostic(payload.get("message")),
    )


BanOptions: Final = TypedDict(
    "BanOptions",
    {
        "path": str,
        "reason": NotRequired[str],
        "replacement": NotRequired[str],
        "allow-invalid": NotRequired[bool],
    },
    extra_items=TomlValue,
)


type BanSetting = str | BanOptions

ClippyDocument: Final = TypedDict(
    "ClippyDocument",
    {
        "disallowed-types": Sequence[BanSetting],
        "disallowed-methods": Sequence[BanSetting],
        "disallowed-macros": Sequence[BanSetting],
    },
    total=False,
    extra_items=TomlValue,
)


def clippy_ban(setting: BanSetting) -> ClippyBan:
    if isinstance(setting, str):
        return ClippyBan(path=rust_path(setting), options=FrozenOrderedDict())
    return ClippyBan(
        path=rust_path(setting.get("path")),
        options=FrozenOrderedDict(
            (key, option) for key, option in setting.items() if key != "path"
        ),
    )


def clippy_config(document: ClippyDocument) -> ClippyConfig:
    return ClippyConfig(
        disallowed_types=FrozenList(
            map(clippy_ban, document.get("disallowed-types", ())),
        ),
        disallowed_methods=FrozenList(
            map(clippy_ban, document.get("disallowed-methods", ())),
        ),
        disallowed_macros=FrozenList(
            map(clippy_ban, document.get("disallowed-macros", ())),
        ),
        settings=FrozenOrderedDict(
            (key, value)
            for key, value in document.items()
            if key not in BAN_KEYS
        ),
    )


decode_manifest: Final[Decode[CargoManifest]] = schemas.payload(
    "toml",
    payload=ManifestDocument,
    into=cargo_manifest,
)
decode_cargo_config: Final[Decode[CargoConfig]] = schemas.payload(
    "toml",
    payload=CargoConfigDocument,
    into=cargo_config,
)
decode_clippy: Final[Decode[ClippyConfig]] = schemas.payload(
    "toml",
    payload=ClippyDocument,
    into=clippy_config,
)
decode_nextest_config: Final[Decode[NextestConfig]] = schemas.payload(
    "toml",
    payload=NextestDocument,
    into=nextest_config,
)
decode_nextest_list: Final[Decode[NextestList]] = schemas.payload(
    "json",
    payload=NextestListing,
    into=nextest_list,
)
decode_mutants: Final[Decode[FrozenList[Mutant]]] = schemas.payload(
    "json",
    payload=Sequence[MutantPayload],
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
    return read_rustdoc(text) >> rustdoc_document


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
    schemas.declared(
        MUTANTS_CONFIG,
        decode=schemas.payload(
            "toml",
            payload=MutantsDocument,
            into=mutants_config,
        ),
    ),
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
