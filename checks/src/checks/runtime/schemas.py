from functools import partial
from typing import Final, Literal, Protocol
lazy from collections.abc import Callable, Iterable

from std.collections import FrozenOrderedDict
from std.decode import decoded_json, decoded_toml
from std.result import Err, Result
from std.schema import FrozenJsonValue, Malformed
lazy from std.collections import OrderedMapping

from checks.base.ast_grep import AST_GREP_RECORD, ITEM_RECORD
from checks.base.exceptions import EXCEPTION_DOCUMENT, RULE_DEFINITION
from checks.base.schema import JSON_TABLE
from checks.rules.repository.run_steps import STEP_FILE
from checks.rules.repository.workflows import ACTIONLINT_ERROR
from checks.runtime import payloads
from checks.runtime.decoder import decode_data, decode_yaml
from checks.runtime.payloads import (
    ActionlintPayload,
    AstGrepRecord,
    ChecksDocument,
    ExceptionDocument,
    ItemRecord,
    PackageDocument,
    PartDocument,
    RuleDefinition,
    StepFile,
)
lazy from checks.base.exceptions import ExceptionsFile
lazy from checks.base.package_json import PackageManifest
lazy from checks.base.schema import Records, Schema, Wanted
lazy from checks.plan.command_checks import ChecksFile
lazy from checks.plan.parts import PartsFile

type Form = Literal["json", "toml", "yaml", "data"]
type Decode[T] = Callable[[str], Result[T, Malformed]]
type Reader[T] = Callable[[str, type[T]], Result[T, Malformed]]
type Decoders = FrozenOrderedDict[str, Decode[object]]


class Want(Protocol):
    def __call__(self, *, records: Records) -> Iterable[Wanted]: ...


def _read_as[P](
    text: str,
    *,
    form: object,
    payload: type[P],
    readers: OrderedMapping[str, Reader[P]],
) -> Result[P, Malformed]:
    reader = readers.get(form) if isinstance(form, str) else None
    if reader is None:
        message = f"Expected code to be unreachable, but got: {form!r}"
        raise AssertionError(message)
    return reader(text, payload)


def unconverted[P](form: Form, *, payload: type[P]) -> Decode[P]:
    readers: OrderedMapping[str, Reader[P]] = FrozenOrderedDict.of({
        "json": decoded_json,
        "toml": decoded_toml,
        "yaml": decode_yaml,
        "data": decode_data,
    })
    return partial(_read_as, form=form, payload=payload, readers=readers)


def payload[P, T](
    form: Form,
    *,
    payload: type[P],
    into: Callable[[P], T],
) -> Decode[T]:
    read = unconverted(form, payload=payload)

    def decode(text: str) -> Result[T, Malformed]:
        return read(text) >> into

    return decode


def declared[T](
    schema: Schema[T],
    *,
    decode: Decode[T],
) -> tuple[str, Decode[object]]:
    return schema.name, decode


decode_exceptions: Final[Decode[ExceptionsFile]] = payload(
    "toml",
    payload=ExceptionDocument,
    into=payloads.exceptions_file,
)
decode_checks: Final[Decode[ChecksFile]] = payload(
    "toml",
    payload=ChecksDocument,
    into=payloads.checks_file,
)
decode_parts: Final[Decode[PartsFile]] = payload(
    "toml",
    payload=PartDocument,
    into=payloads.parts_file,
)
decode_package: Final[Decode[PackageManifest]] = payload(
    "json",
    payload=PackageDocument,
    into=payloads.package_manifest,
)
decode_table: Final[Decode[FrozenOrderedDict[str, FrozenJsonValue]]] = payload(
    "json",
    payload=dict[str, FrozenJsonValue],
    into=FrozenOrderedDict.of,
)
DECODERS: Final[Decoders] = FrozenOrderedDict((
    declared(
        ACTIONLINT_ERROR,
        decode=payload(
            "json",
            payload=ActionlintPayload,
            into=payloads.actionlint_error,
        ),
    ),
    declared(
        AST_GREP_RECORD,
        decode=payload(
            "json",
            payload=AstGrepRecord,
            into=payloads.ast_grep_match,
        ),
    ),
    declared(
        ITEM_RECORD,
        decode=payload("json", payload=ItemRecord, into=payloads.ast_grep_item),
    ),
    declared(EXCEPTION_DOCUMENT, decode=decode_exceptions),
    declared(
        JSON_TABLE,
        decode=decode_table,
    ),
    declared(
        RULE_DEFINITION,
        decode=payload(
            "yaml",
            payload=RuleDefinition,
            into=payloads.ast_grep_rule,
        ),
    ),
    declared(
        STEP_FILE,
        decode=payload("yaml", payload=StepFile, into=payloads.workflow),
    ),
))


def decode(decoders: Decoders, *, wanted: Wanted) -> object:
    match decoders.get(wanted.schema.name):
        case None:
            return Err(
                Malformed(
                    message=f"no schema is declared for {wanted.schema.name}",
                ),
            )
        case found:
            return found(wanted.text)


def decoded(
    decoders: Decoders,
    *,
    wanted: Iterable[Wanted],
    held: Records,
) -> Records:
    return held | FrozenOrderedDict(
        (item, decode(decoders, wanted=item))
        for item in wanted
        if item not in held
    )


def known(decoders: Decoders, *, wanted: Iterable[Wanted]) -> Records:
    return decoded(decoders, wanted=wanted, held=FrozenOrderedDict())


def staged(
    decoders: Decoders,
    *,
    want: Want,
    held: Records | None = None,
) -> Records:
    before = held if held is not None else FrozenOrderedDict[Wanted, object]()
    found = decoded(decoders, wanted=want(records=before), held=before)
    if len(found) == len(before):
        return before
    return staged(decoders, want=want, held=found)
