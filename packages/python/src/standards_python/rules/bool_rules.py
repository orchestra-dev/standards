from ast import (
    AnnAssign,
    AsyncFunctionDef,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Dict,
    FunctionDef,
    List,
    Module,
    Name,
    Subscript,
    Tuple,
    walk,
)
from dataclasses import replace
from enum import Enum
from typing import Final, final
lazy from ast import expr
lazy from collections.abc import Iterator
lazy from pathlib import PurePath, PurePosixPath

from checks.base import ast_grep
from checks.base.comments import ParseStatus
from checks.base.exceptions import RULES, Exceptions
from checks.base.guidance import Guided, Topic
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.record import record
lazy from checks.base.values import Outcome
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import (
    BOOL_FIELD,
    BOOL_PARAMETER,
    BOOLEAN_RULE_IDS,
)
from standards_python.rules.items import module_items
from standards_python.rules.policy import python_syntax
from standards_python.rules.source import (
    Finding,
    completed,
    dictionary_items,
    dotted,
    for_rules,
    guided_finding,
    parameters,
    unquoted,
)
from standards_python.rules.std_chains import (
    bound_steps,
    location,
    pipeline_input,
)
lazy from standards_python.rules.type_applications import IndexSymbols

FIELD_GUIDANCE: Final = Guided(
    note="give the field an enum or a union of records whose cases name its values",
    topic=Topic.TYPES,
)
PARAMETER_GUIDANCE: Final = Guided(
    note="accept an enum or a union of records so callers can name their choice",
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    BOOL_FIELD: FIELD_GUIDANCE,
    BOOL_PARAMETER: PARAMETER_GUIDANCE,
})
TYPING: Final = FrozenOrderedSet(("typing", "typing_extensions"))
WRAPPERS: Final = FrozenOrderedSet((
    "Annotated",
    "Final",
    "NotRequired",
    "Optional",
    "ReadOnly",
    "Required",
    "Union",
))
RECORD_DECORATORS: Final = FrozenOrderedSet((
    ("dataclasses", "dataclass"),
    ("std.record", "closed_record"),
    ("std.record", "record"),
))


class RecordForm(Enum):
    RECORD = "record"
    TYPED_DICT = "typed-dict"
    NAMED_TUPLE = "named-tuple"
    MODEL = "model"


NO_EXCLUSIONS: Final = FrozenOrderedSet[RecordForm]()


def type_name(node: expr, *, kinds: SymbolKinds) -> str | None:
    fact = kinds.resolve(node) or (
        kinds.bound(node.id) if isinstance(node, Name) else None
    )
    if fact is not None and fact.module in TYPING:
        return fact.name
    return None


def argument_types(
    annotation: Subscript,
    *,
    kinds: SymbolKinds,
) -> Iterator[expr]:
    form = type_name(annotation.value, kinds=kinds)
    if form in WRAPPERS:
        match annotation.slice:
            case Tuple(elts=[first, *_]) if form == "Annotated":
                yield first
            case Tuple(elts=elements):
                yield from elements
            case source:
                yield source


def boolean_type(annotation: expr, *, kinds: SymbolKinds) -> bool:
    match annotation:
        case BinOp(left=left, op=BitOr(), right=right):
            return boolean_type(left, kinds=kinds) or boolean_type(
                right, kinds=kinds
            )
        case Subscript():
            return any(
                boolean_type(part, kinds=kinds)
                for part in argument_types(annotation, kinds=kinds)
            )
        case Constant(value=str() as quoted):
            return any(
                boolean_type(part, kinds=kinds) for part in unquoted(quoted)
            )
        case _:
            if fact := kinds.resolve(annotation):
                return (fact.module, fact.name) == ("builtins", "bool")
            match annotation:
                case Name():
                    bound = kinds.bound(annotation.id)
                    if bound is not None:
                        return (bound.module, bound.name) == (
                            "builtins",
                            "bool",
                        )
                case _:
                    pass
            return dotted(annotation) in {"bool", "builtins.bool"}


def type_record(node: expr, *, kinds: SymbolKinds) -> RecordForm | None:
    match type_name(node, kinds=kinds):
        case "TypedDict":
            return RecordForm.TYPED_DICT
        case "NamedTuple":
            return RecordForm.NAMED_TUPLE
        case _:
            return None


def decorator(node: expr, *, kinds: SymbolKinds) -> bool:
    func = node.func if isinstance(node, Call) else node
    fact = kinds.resolve(func)
    return fact is not None and (fact.module, fact.name) in RECORD_DECORATORS


def record_kind(
    node: ClassDef,
    *,
    kinds: SymbolKinds,
    file: PurePath,
    classes: OrderedMapping[tuple[int, int], ClassDef],
) -> RecordForm | None:
    if any(decorator(item, kinds=kinds) for item in node.decorator_list):
        return RecordForm.RECORD
    return next(
        (
            form
            for base in node.bases
            if (
                form := base_record(
                    base, kinds=kinds, file=file, classes=classes
                )
            )
            is not None
        ),
        None,
    )


def base_record(
    base: expr,
    *,
    kinds: SymbolKinds,
    file: PurePath,
    classes: OrderedMapping[tuple[int, int], ClassDef],
) -> RecordForm | None:
    origin = base.value if isinstance(base, Subscript) else base
    if found := type_record(origin, kinds=kinds):
        return found
    fact = kinds.resolve(origin)
    if fact is None:
        return None
    if fact.name == "BaseModel" and fact.module in {
        "pydantic",
        "pydantic.main",
        "pydantic.v1.main",
    }:
        return RecordForm.MODEL
    if fact.file == file and (
        ancestor := classes.get((fact.line, fact.column))
    ):
        inherited = record_kind(
            ancestor, kinds=kinds, file=file, classes=classes
        )
        if inherited in {RecordForm.MODEL, RecordForm.TYPED_DICT}:
            return inherited
    return None


def functional_fields(
    call: Call,
    *,
    form: RecordForm,
) -> Iterator[tuple[expr, expr]]:
    match call.args:
        case [_, Dict() as fields] if form is RecordForm.TYPED_DICT:
            yield from dictionary_items(fields)
        case [_, List(elts=entries) | Tuple(elts=entries)] if (
            form is RecordForm.NAMED_TUPLE
        ):
            for entry in entries:
                match entry:
                    case (
                        List(elts=[name, annotation])
                        | Tuple(elts=[name, annotation])
                    ):
                        yield name, annotation
                    case _:
                        pass
        case _:
            pass


def field_finding(place: expr | AnnAssign) -> Finding:
    return guided_finding(
        place,
        rule=BOOL_FIELD,
        message="A bool field leaves the meaning of its two cases to each reader",
        guide=FIELD_GUIDANCE,
    )


def field_annotations(
    node: ClassDef | Call,
    *,
    kinds: SymbolKinds,
    file: PurePath,
    classes: OrderedMapping[tuple[int, int], ClassDef],
    excluded: OrderedSet[RecordForm],
) -> Iterator[tuple[AnnAssign | expr, expr]]:
    match node:
        case ClassDef() if (
            kind := record_kind(node, kinds=kinds, file=file, classes=classes)
        ) and kind not in excluded:
            yield from (
                (field, field.annotation)
                for field in node.body
                if isinstance(field, AnnAssign)
            )
        case Call(args=[_, Dict() | List() | Tuple()]) if (
            kind := type_record(node.func, kinds=kinds)
        ) and kind not in excluded:
            yield from functional_fields(node, form=kind)
        case _:
            pass


def parameter_findings(
    node: FunctionDef | AsyncFunctionDef,
    *,
    kinds: SymbolKinds,
    bound: OrderedSet[tuple[int, int]],
) -> Iterator[Finding]:
    data = pipeline_input(node) if location(node) in bound else None
    for parameter in parameters(node.args):
        annotation = parameter.annotation
        if (
            parameter is data
            or annotation is None
            or not boolean_type(annotation, kinds=kinds)
        ):
            continue
        yield replace(
            guided_finding(
                annotation,
                rule=BOOL_PARAMETER,
                message="A bool parameter leaves the meaning of its two cases to each caller",
                guide=PARAMETER_GUIDANCE,
            ),
            line=parameter.lineno,
            column=parameter.col_offset,
        )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    file: PurePath,
    excluded: OrderedSet[RecordForm] = NO_EXCLUSIONS,
) -> Iterator[Finding]:
    bound = bound_steps(tree, kinds=kinds, file=file)
    classes = FrozenOrderedDict(
        ((node.lineno, node.col_offset), node)
        for node in walk(tree)
        if isinstance(node, ClassDef)
    )
    for node in walk(tree):
        match node:
            case FunctionDef() | AsyncFunctionDef():
                yield from parameter_findings(node, kinds=kinds, bound=bound)
            case ClassDef() | Call():
                yield from (
                    field_finding(place)
                    for place, annotation in field_annotations(
                        node,
                        kinds=kinds,
                        file=file,
                        classes=classes,
                        excluded=excluded,
                    )
                    if boolean_type(annotation, kinds=kinds)
                )
            case _:
                pass


@final
@record
class FileScan:
    parse_status: ParseStatus
    findings: FrozenList[Finding]


@final
@record
class Scan:
    files: FrozenOrderedDict[PurePosixPath, FileScan]
    exceptions: Exceptions

    def outcome(self) -> Outcome:
        return completed(
            RULES,
            found=FrozenOrderedDict(
                (path, scan.findings) for path, scan in self.files.items()
            ),
            exceptions=self.exceptions,
        )


def file_findings(
    root: PurePath,
    *,
    path: PurePosixPath,
    text: str,
    index: IndexSymbols,
    excluded: OrderedSet[RecordForm],
) -> FileScan:
    tree = python_syntax(text)
    if tree is None:
        return FileScan(parse_status=ParseStatus.PARTIAL, findings=FrozenList())
    kinds = index(tree, path)
    found = FrozenList(
        findings(tree, kinds=kinds, file=root / path, excluded=excluded)
    )
    if not found:
        return FileScan(parse_status=ParseStatus.COMPLETE, findings=found)
    items = FrozenList(module_items(path, tree=tree))

    def located(judged: Finding) -> Finding:
        position = ast_grep.Position(line=judged.line, column=judged.column)
        return replace(
            judged,
            item=ast_grep.item_at_position(path, start=position, items=items),
        )

    return FileScan(
        parse_status=ParseStatus.COMPLETE,
        findings=FrozenList(map(located, found)),
    )


def run(
    root: PurePath,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    shell: OrderedSet[PurePosixPath],
    exceptions: Exceptions,
    index: IndexSymbols,
) -> Scan:
    return Scan(
        files=FrozenOrderedDict(
            (
                path,
                file_findings(
                    root,
                    path=path,
                    text=text,
                    index=index,
                    excluded=FrozenOrderedSet((RecordForm.TYPED_DICT,))
                    if path in shell
                    else NO_EXCLUSIONS,
                ),
            )
            for path, text in sources.items()
        ),
        exceptions=for_rules(exceptions, rules=BOOLEAN_RULE_IDS),
    )
