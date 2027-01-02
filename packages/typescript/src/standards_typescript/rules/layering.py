import re
from enum import Enum, StrEnum, auto, unique
from json import dumps
from pathlib import PurePath, PurePosixPath
from typing import Final, Self, final, override
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, Topic
from checks.base.package_json import MANIFEST_PATH, Manifests, load_package_json
from checks.base.sides import tests_of
from checks.base.values import Outcome, listing, matches, normalized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import asdict, record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed, TextForm
lazy from checks.base.exceptions import Exceptions

from standards_typescript.rules.catalog import (
    TYPESCRIPT_CODE,
    TYPESCRIPT_PURITY,
)
from standards_typescript.rules.policy import (
    SyntaxNode,
    node_text,
    typescript_syntax,
)


class Boundary(Enum):
    INNER = auto()
    OUTER = auto()


@final
@record
class ImportPolicy:
    boundary: Boundary
    message: str


@unique
class Layer(Enum):
    CORE = ImportPolicy(
        boundary=Boundary.INNER,
        message=(
            "the core imports only core packages, Effect's modules that hold data or"
            " describe effects, and HTTP API and RPC definitions; another module takes"
            " a purity:<module> exception"
        ),
    )
    SHELL = ImportPolicy(
        boundary=Boundary.OUTER,
        message="the shell meets the UI only through contracts in core",
    )
    UI = ImportPolicy(
        boundary=Boundary.OUTER,
        message="the UI meets the shell only through contracts in core",
    )

    def rejects(self, target: Layer) -> bool:
        return target is not self and target.value.boundary is Boundary.OUTER

    @classmethod
    def from_text(cls, text: str, /) -> Result[Self, str]:
        for layer in cls:
            if layer.to_text() == text:
                return Ok(layer)
        return Err(USE)

    def to_text(self) -> str:
        return self.name.lower()

    @override
    def __str__(self) -> str:
        return self.to_text()


CORE: Final = Layer.CORE.value.message
UNDECLARED: Final = Layer.CORE
LAYER: Final = "standards.layer"
USE: Final = f'use "{Layer.CORE}", "{Layer.SHELL}" or "{Layer.UI}"'

PURE: Final = FrozenList(
    "Array",
    "Cause",
    "Clock",
    "Config",
    "Context",
    "Data",
    "Duration",
    "Effect",
    "Equal",
    "Exit",
    "Fiber",
    "Hash",
    "Layer",
    "Match",
    "Number",
    "Option",
    "Order",
    "Random",
    "Record",
    "Ref",
    "Result",
    "Schedule",
    "Schema",
    "Scope",
    "Sink",
    "Stream",
    "String",
    "Struct",
)
FUNCTIONS: Final = FrozenList("flow", "pipe")
HASHED: Final = FrozenList("HashMap", "HashSet")
RUNNERS: Final = FrozenOrderedDict.of({
    "Effect": FrozenList(
        "runCallback",
        "runCallbackWith",
        "runFork",
        "runForkWith",
        "runPromise",
        "runPromiseExit",
        "runPromiseExitWith",
        "runPromiseWith",
        "runSync",
        "runSyncExit",
        "runSyncExitWith",
        "runSyncWith",
    ),
    "Layer": FrozenList("forkMemoMapUnsafe", "launch", "makeMemoMapUnsafe"),
    "Ref": FrozenList("getUnsafe", "makeUnsafe"),
    "Scope": FrozenList("closeUnsafe", "forkUnsafe", "makeUnsafe"),
})
CONTRACTS: Final = FrozenOrderedDict.of({
    "effect/http-api": FrozenList(
        "HttpApi",
        "HttpApiEndpoint",
        "HttpApiError",
        "HttpApiGroup",
        "HttpApiMiddleware",
        "HttpApiSchema",
        "HttpApiSecurity",
    ),
    "effect/rpc": FrozenList("Rpc", "RpcGroup", "RpcMiddleware", "RpcSchema"),
})
TOOLING: Final = FrozenList(
    "**/*.config.{ts,tsx,mts,js,mjs}",
    "**/vitest.fast-check.projects.ts",
    "**/vitest.fast-check.setup.ts",
    "**/vitest.setup.ts",
)
CODE_EXCLUSIONS: Final = tests_of(TYPESCRIPT_CODE) + TOOLING
LINT_EXCLUSIONS: Final = FrozenList(
    "**/*.test.{ts,tsx}", "**/test/**", *TOOLING
)
RUNS: Final = "runs an effect: return the effect and run it in the shell"
UNORDERED: Final = "iterates in hash order: use a ReadonlyMap or a ReadonlySet"
EFFECT_HOOKS: Final = FrozenList("useEffect", "useLayoutEffect")
IN_ATOMS: Final = (
    "an effect in a component: run it in an atom of effect/reactivity"
)
EMPTY_PATHS: Final[FrozenList[str]] = FrozenList()
BROWSER: Final = FrozenList("window", "document", "localStorage")
MOUNT: Final = "src/main.tsx"
IN_BROWSER: Final = "a browser global in a component: reach it in an atom over @effect/platform-browser"


@final
@record
class Unknown:
    folder: str
    written: str


@final
@record
class Package:
    folder: str
    name: str
    layer: Layer


@final
@record
class Placement:
    file: PurePosixPath
    package: Package


@final
@record
class Placed:
    placements: FrozenList[Placement]
    unknown: FrozenOrderedSet[Unknown]


@final
@record
class Mapped:
    layer: TextForm[Layer]
    folder: str
    path: PurePosixPath


def named_layer(value: object) -> Layer | None:
    match value:
        case str() if isinstance(found := Layer.from_text(value), Ok):
            return found.value
        case _:
            return None


def manifest(folder: PurePosixPath) -> PurePosixPath:
    return folder / MANIFEST_PATH


def manifests(files: Iterable[PurePosixPath]) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet.of(
        manifest(folder) for file in files for folder in file.parents
    )


def package_at(
    manifests: Manifests,
    *,
    folder: PurePosixPath,
) -> Result[Package | Unknown, Malformed]:
    path = manifest(folder)
    match loaded := load_package_json(manifests.get(path), path=path):
        case Err(error):
            return Err(error)
        case _:
            data = loaded.value
            value = data.layer
    layer = named_layer(value) if value is not None else UNDECLARED
    written = folder.as_posix() if folder.parts else ""
    if layer is None:
        return Ok(Unknown(folder=written, written=dumps(value)))
    return Ok(Package(folder=written, name=data.name or "", layer=layer))


def nearest(
    file: PurePosixPath,
    *,
    manifests: OrderedSet[PurePosixPath],
) -> PurePosixPath:
    return next(
        (parent for parent in file.parents if manifest(parent) in manifests),
        PurePosixPath(),
    )


@std.result.do
def placed(
    files: Iterable[PurePosixPath],
    *,
    manifests: Manifests,
) -> std.result.Steps[Placed, Malformed]:
    paths = FrozenOrderedSet.of(manifests)

    @std.result.do
    def locate(
        file: PurePosixPath,
    ) -> std.result.Steps[tuple[PurePosixPath, Package | Unknown], Malformed]:
        package = yield from package_at(
            manifests, folder=nearest(file, manifests=paths)
        )
        return file, package

    located = yield from collected(map(locate, files))
    return Placed(
        placements=FrozenList.of(
            Placement(file=file, package=at)
            for file, at in located
            if isinstance(at, Package)
        ),
        unknown=FrozenOrderedSet.of(
            at for _, at in located if not isinstance(at, Package)
        ),
    )


def packages_of(placed: Iterable[Placement]) -> FrozenList[Package]:
    return FrozenList.of(
        FrozenOrderedDict.of_pairs(
            (placement.package.folder, placement.package)
            for placement in placed
        ).values(),
    )


def layer_issues(unknown: OrderedSet[Unknown]) -> Iterator[str]:
    return (
        f"{manifest(PurePosixPath(package.folder))}: {LAYER} is {package.written}; {USE}"
        for package in unknown
    )


BRACES: Final = re.compile(r"\{([^{}]*)\}")


def alternatives(glob: str) -> Iterator[str]:
    found = BRACES.search(glob)
    if found is None:
        return iter((glob,))
    return (
        alternative
        for choice in found.group(1).split(",")
        for alternative in alternatives(
            f"{glob[: found.start()]}{choice}{glob[found.end() :]}",
        )
    )


def tooling(file: PurePosixPath) -> bool:
    return any(
        matches(file, glob=glob)
        for pattern in CODE_EXCLUSIONS
        for glob in alternatives(pattern)
    )


def code(files: Iterable[PurePosixPath]) -> OrderedSequence[PurePosixPath]:
    return FrozenList.of(file for file in files if not tooling(file))


class LayerListing(StrEnum):
    ALL = auto()
    UI = auto()


@std.result.do
def run(
    files: Iterable[PurePosixPath],
    *,
    manifests: Manifests,
    listing_kind: LayerListing,
) -> std.result.Steps[Outcome, Malformed]:
    located = placed(files, manifests=manifests)
    found = yield from located
    return placed_listing(found, listing_kind=listing_kind)


def placed_listing(found: Placed, *, listing_kind: LayerListing) -> Outcome:
    if issues := FrozenList.of(layer_issues(found.unknown)):
        return Outcome(lines=issues, status=1)
    if listing_kind is LayerListing.UI:
        return listing(
            FrozenList.of(
                placement.file.as_posix()
                for placement in found.placements
                if placement.package.layer == Layer.UI
            ),
        )
    items = FrozenList.of(
        Mapped(
            layer=placement.package.layer,
            folder=placement.package.folder or ".",
            path=placement.file,
        )
        for placement in found.placements
    )
    records = FrozenList.of(map(asdict, items))
    return listing((dumps(records, default=str),))


def outer_files(
    layer_map: Result[OrderedSequence[Mapped], Malformed],
    *,
    path: PurePath,
) -> Result[FrozenList[str], Malformed]:
    match layer_map:
        case Err(error):
            failure = error.at(path.as_posix())
            return Err(failure)
        case _:
            return Ok(
                FrozenList.of(
                    item.path.as_posix()
                    for item in layer_map.value
                    if item.layer.value.boundary is Boundary.OUTER
                ),
            )


def within(module: str, *, root: str) -> bool:
    return module == root or module.startswith(f"{root}/")


def anchored(name: str) -> FrozenList[str]:
    return FrozenList.of(() if "/" in name else (f"**/*/{name}",))


def exactly(name: str) -> FrozenList[str]:
    return FrozenList(f"!{name}", *anchored(name))


def modules(names: Iterable[str]) -> Iterator[str]:
    return (
        glob
        for name in names
        for glob in (f"!{name}", f"!{name}/**", *anchored(name))
    )


def core_paths(allowed: OrderedSequence[str]) -> FrozenList[object]:
    named = FrozenOrderedDict.of({
        "effect": (*PURE, *FUNCTIONS),
        "effect/Function": FUNCTIONS,
        **CONTRACTS,
    })
    kept = FrozenOrderedDict.of_pairs(
        (name, names)
        for name, names in named.items()
        if not any(within(name, root=module) for module in allowed)
    )
    barrel = FrozenList.of(
        ()
        if "effect" in kept
        else (
            FrozenOrderedDict.of({
                "name": "effect",
                "importNames": FrozenList.of(HASHED),
                "message": UNORDERED,
            }),
        ),
    )
    return FrozenList(
        *barrel,
        *(
            FrozenOrderedDict.of({
                "name": name,
                "allowImportNames": FrozenList.of(names),
                "message": CORE,
            })
            for name, names in kept.items()
        ),
        *(
            FrozenOrderedDict.of({
                "name": f"effect/{name}",
                "message": UNORDERED,
            })
            for name in HASHED
        ),
        *(
            FrozenOrderedDict.of({
                "name": f"effect/{module}",
                "importNames": FrozenList.of(names),
                "message": RUNS,
            })
            for module, names in RUNNERS.items()
        ),
    )


def import_pattern(
    group: Iterable[str],
    *,
    message: str,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "group": FrozenList.of(group),
        "caseSensitive": True,
        "message": message,
    })


def core_rule(
    core: Iterable[str],
    *,
    allowed: OrderedSequence[str],
    relative: Iterable[str],
) -> object:
    group = (
        "**",
        "!./**",
        "!#*",
        "!#*/**",
        "!../**",
        *modules(core),
        *exactly("effect"),
        "!effect/Function",
        *(f"!effect/{name}" for name in HASHED),
        *(f"!{module}" for module in CONTRACTS),
        *(f"!effect/{name}" for name in PURE),
        *(
            f"!{module}/{name}"
            for module, names in CONTRACTS.items()
            for name in names
        ),
        *modules(allowed),
    )
    return FrozenOrderedDict.of({
        "paths": FrozenList(
            *core_paths(allowed), *local_paths(relative, message=CORE)
        ),
        "patterns": FrozenList(
            FrozenOrderedDict.of({
                **import_pattern(group, message=CORE),
                "allowTypeImports": True,
            })
        ),
    })


def scoped(files: Iterable[str], *, excluded: Iterable[str], rules: str) -> str:
    excluded_files = dumps(FrozenList(*excluded, *LINT_EXCLUSIONS))
    return (
        f'\t\t{{"files": {dumps(FrozenList.of(files))}, "excludeFiles": {excluded_files},'
        f' "rules": {rules}}},\n'
    )


IMPORT_RULE: Final = "no-restricted-imports"
GLOBAL_RULE: Final = "no-restricted-globals"
PROPERTY_RULE: Final = "no-restricted-properties"
NODE_MODULES_RULE: Final = "import/no-nodejs-modules"
LAYER_LINT_RULES: Final = FrozenOrderedSet.of(
    f"eslint/{rule}" for rule in (IMPORT_RULE, GLOBAL_RULE, PROPERTY_RULE)
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId("purity"): Guided(
        note=(
            "import in the core only core packages, Effect's modules that hold"
            " data or describe effects, and HTTP API and RPC definitions;"
            " import the rest in the shell and pass its values into the core"
        ),
        topic=Topic.IMPORTS,
        reach=Reach.CORE,
    ),
    RuleId(f"lint/eslint/{IMPORT_RULE}"): Guided(
        note=(
            "let the shell and the UI meet only through contracts in core,"
            " collect into a `ReadonlyMap` or `ReadonlySet` in place of"
            " Effect's hash-ordered collections, and run a component's"
            " effects in an atom of `effect/reactivity`"
        ),
        topic=Topic.LAYERS,
    ),
    RuleId(f"lint/eslint/{PROPERTY_RULE}"): Guided(
        note=(
            "return an effect from core and UI code and run it in the shell,"
            " and reach browser APIs from a component through an atom over"
            " `@effect/platform-browser`"
        ),
        topic=Topic.LAYERS,
    ),
    RuleId(f"lint/eslint/{GLOBAL_RULE}"): Guided(
        note=(
            "reach `window`, `document` and `localStorage` from a component"
            " through an atom over `@effect/platform-browser`"
        ),
        topic=Topic.LAYERS,
    ),
    RuleId(f"lint/{NODE_MODULES_RULE}"): Guided(
        note=(
            "import Node's built-in modules only in the shell, and pass what"
            " they give into core and UI code as values"
        ),
        topic=Topic.IMPORTS,
    ),
})


def imports(rule: object) -> str:
    return dumps(
        FrozenOrderedDict.of({IMPORT_RULE: FrozenList("error", rule)}),
        default=dict,
    )


def core_bans(rule: object) -> str:
    return dumps(
        FrozenOrderedDict.of({
            IMPORT_RULE: FrozenList("error", rule),
            PROPERTY_RULE: FrozenList(
                "error",
                *(
                    FrozenOrderedDict.of({
                        "message": RUNS,
                        "object": module,
                        "property": name,
                    })
                    for module, names in RUNNERS.items()
                    for name in names
                ),
            ),
        }),
        default=dict,
    )


class UiEntry(StrEnum):
    COMPONENT = auto()
    MOUNT = auto()


def ui_bans(*, entry: UiEntry = UiEntry.COMPONENT) -> str:
    browser = FrozenList.of(
        name
        for name in BROWSER
        if entry is UiEntry.COMPONENT or name != "document"
    )
    return dumps(
        FrozenOrderedDict.of({
            GLOBAL_RULE: FrozenList(
                "error",
                *(
                    FrozenOrderedDict.of({"message": IN_BROWSER, "name": name})
                    for name in browser
                ),
            ),
            PROPERTY_RULE: FrozenList(
                "error",
                *(
                    FrozenOrderedDict.of({
                        "message": IN_BROWSER,
                        "object": "globalThis",
                        "property": name,
                    })
                    for name in browser
                ),
            ),
        }),
        default=dict,
    )


def folder_glob(folder: str) -> str:
    return f"{folder}/**" if folder else "**"


def nested_in(
    package: Package,
    *,
    packages: Iterable[Package],
) -> Iterator[str]:
    return (
        folder_glob(other.folder)
        for other in packages
        if other != package
        and (
            not package.folder or other.folder.startswith(f"{package.folder}/")
        )
    )


def names_in(packages: Iterable[Package], *, layer: Layer) -> Iterator[str]:
    return (
        package.name
        for package in packages
        if package.layer == layer and package.name
    )


def layer_rule(
    package: Package,
    *,
    packages: OrderedSequence[Package],
    allowed: OrderedSequence[str] = EMPTY_PATHS,
    relative: Iterable[str] = EMPTY_PATHS,
) -> object:
    if package.layer.value.boundary is Boundary.INNER:
        return core_rule(
            names_in(packages, layer=Layer.CORE),
            allowed=allowed,
            relative=relative,
        )
    message = package.layer.value.message
    group = FrozenList.of(
        glob
        for other in packages
        if other.name and package.layer.rejects(other.layer)
        for glob in (other.name, f"{other.name}/**")
    )
    paths = (
        FrozenList(
            FrozenOrderedDict.of({
                "name": "react",
                "importNames": FrozenList.of(EFFECT_HOOKS),
                "message": IN_ATOMS,
            })
        )
        if package.layer == Layer.UI
        else FrozenList()
    )
    patterns = (
        FrozenList(import_pattern(group, message=message))
        if group
        else FrozenList()
    )
    rule = FrozenOrderedDict.of({
        key: value
        for key, value in (
            (
                "paths",
                FrozenList(*paths, *local_paths(relative, message=message)),
            ),
            ("patterns", patterns),
        )
        if value
    })
    return rule or None


def local_paths(
    names: Iterable[str],
    *,
    message: str,
) -> Iterator[FrozenOrderedDict[str, str]]:
    return (
        FrozenOrderedDict.of({"name": name, "message": message})
        for name in names
    )


def specifiers(syntax: SyntaxNode) -> Iterator[str]:
    return (
        node_text(specifier)[1:-1]
        for node in syntax.named_children
        if node.type in {"import_statement", "export_statement"}
        and (specifier := node.child_by_field_name("source")) is not None
    )


def local_specifiers(file: str, *, source: str | None) -> Iterator[str]:
    if source is None or "./" not in source:
        return iter(())
    return (
        name
        for name in specifiers(typescript_syntax(file, text=source))
        if name.startswith(("./", "../"))
    )


def target_layer(target: str, *, packages: Iterable[Package]) -> Layer:
    def folder_length(candidate: Package) -> int:
        return len(candidate.folder)

    package = max(
        (
            package
            for package in packages
            if not package.folder or within(target, root=package.folder)
        ),
        key=folder_length,
        default=None,
    )
    return package.layer if package is not None else UNDECLARED


def escapes(target: str) -> bool:
    return target == ".." or target.startswith("../")


def relative_imports(
    placement: Placement,
    *,
    packages: OrderedSequence[Package],
    source: str | None,
) -> Iterator[str]:
    directory = placement.file.parent
    return (
        name
        for name in local_specifiers(
            placement.file.as_posix(),
            source=source,
        )
        if not escapes(target := normalized(f"{directory}/{name}"))
        and placement.package.layer.rejects(
            target_layer(target, packages=packages)
        )
    )


def allowed_imports(
    placement: Placement,
    *,
    exceptions: Exceptions,
) -> Iterator[str]:
    if placement.package.layer.value.boundary is Boundary.OUTER:
        return iter(())
    return (
        found.group(1)
        for entry in exceptions.entries
        if (found := TYPESCRIPT_PURITY.fullmatch(entry.rule))
        and entry.path.matches(placement.file)
    )


@final
@record
class FileRules:
    package: Package
    allowed: FrozenList[str]
    relative: FrozenOrderedSet[str]


def adjusted(
    placements: Iterable[Placement],
    *,
    packages: OrderedSequence[Package],
    exceptions: Exceptions,
    texts: OrderedMapping[PurePosixPath, str],
) -> OrderedMapping[FileRules, FrozenList[str]]:
    def file_rules(placement: Placement) -> FileRules:
        source = texts.get(placement.file)
        return FileRules(
            package=placement.package,
            allowed=FrozenList.of(
                allowed_imports(placement, exceptions=exceptions)
            ),
            relative=FrozenOrderedSet.of(
                relative_imports(placement, packages=packages, source=source)
            ),
        )

    policies = FrozenList.of(
        (file_rules(placement), placement.file.as_posix())
        for placement in placements
    )
    return FrozenOrderedDict.of_pairs(
        (
            policy,
            FrozenList.of(file for other, file in policies if other == policy),
        )
        for policy in FrozenOrderedSet.of(
            policy
            for policy, _ in policies
            if policy.allowed or policy.relative
        )
    )


def import_overrides(
    placed: OrderedSequence[Placement],
    *,
    exceptions: Exceptions,
    texts: OrderedMapping[PurePosixPath, str],
) -> str:
    packages = packages_of(placed)
    layers = "".join(
        scoped(
            (folder_glob(package.folder),),
            excluded=nested_in(package, packages=packages),
            rules=core_bans(rule)
            if package.layer.value.boundary is Boundary.INNER
            else imports(rule),
        )
        for package in packages
        if (rule := layer_rule(package, packages=packages)) is not None
    )

    def policy_imports(policy: FileRules) -> str:
        rule = layer_rule(
            policy.package,
            packages=packages,
            allowed=policy.allowed,
            relative=policy.relative,
        )
        return imports(rule)

    per_file = "".join(
        scoped(files, excluded=(), rules=policy_imports(policy))
        for policy, files in adjusted(
            placed,
            packages=packages,
            exceptions=exceptions,
            texts=texts,
        ).items()
    )
    return layers + per_file


def in_ui(placed: Iterable[Placement], *, rules: str) -> str:
    packages = packages_of(placed)
    return "".join(
        scoped(
            (folder_glob(package.folder),),
            excluded=nested_in(package, packages=packages),
            rules=rules,
        )
        for package in packages
        if package.layer == Layer.UI
    )


def shell_overrides(placed: Iterable[Placement]) -> str:
    packages = packages_of(placed)

    def exclusions(package: Package) -> str:
        children = FrozenList.of(nested_in(package, packages=packages))
        return dumps(children)

    return "".join(
        (
            f'\t\t{{"files": {dumps(FrozenList(folder_glob(package.folder)))},'
            f' "excludeFiles": {exclusions(package)},'
            f' "rules": {{"{NODE_MODULES_RULE}": "off"}}}},\n'
        )
        for package in packages
        if package.layer == Layer.SHELL
    )


def mount_of(folder: str) -> str:
    return f"{folder}/{MOUNT}" if folder else MOUNT


def ui_overrides(placed: OrderedSequence[Placement]) -> str:
    mounts = FrozenList.of(
        mount_of(package.folder)
        for package in packages_of(placed)
        if package.layer == Layer.UI
    )
    return in_ui(placed, rules=ui_bans()) + (
        scoped(mounts, excluded=(), rules=ui_bans(entry=UiEntry.MOUNT))
        if mounts
        else ""
    )
