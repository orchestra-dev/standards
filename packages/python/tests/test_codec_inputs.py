from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from librarian.core.python_bindings import (
    FoundModule,
    LookupFailure,
    UnknownModule,
)
from librarian.shell.python_symbols import source_reader
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.sourced import (
    available,
    source_with_stubs,
)
from standards_python.rules import std_api, symbol_rules
from tests.symbols import in_memory

FILE: Final = PurePosixPath("src/client.py")
CODEC: Final = """\
from std.codec import protobuf
Protobuf = protobuf.Protobuf
class Yaml: ...
"""
IMPORTS: Final = """\
import scip_pb2 as scip
from scip_pb2 import Index as Model
from google.protobuf.message import Message
class Other(Message): ...
"""
WIRE: Final = """\
def varint(data):
    value = 0
    for n, byte in enumerate(data):
        value |= (byte & 127) << (7*n)
        if not byte & 128:
            return value
def field(tag, data):
    number = tag >> 3
    match tag & 7, varint(data):
        case 0, value:
            return number, value
        case 2, size:
            return number, data[:size]
def packed(data):
    return varint(data)
"""
TYPE: Final = """\
from google.protobuf.message import Message as Base
class Index(Base): ...
class Similar: ...
"""


def project(root: Path, *, codec: str = CODEC) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/codec/__init__.py": codec,
            "std/codec/protobuf.py": "class Protobuf: ...\n",
            "google/__init__.py": "",
            "google/protobuf/__init__.py": "",
            "google/protobuf/message.pyi": "class Message: ...\n",
            "scip_pb2.pyi": TYPE,
        }),
    )


def diagnostics(
    root: Path,
    code: str,
    *,
    path: PurePosixPath = FILE,
    exceptions: str = "",
    codec: str = CODEC,
) -> Iterator[int]:
    project(root, codec=codec)
    provided = available(context(root), role=None, requested=std_api.DECODERS)
    assert parse(IMPORTS + code).body
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({path: IMPORTS + code}),
        exceptions=load(exceptions),
        selection=in_memory(root),
        policy=symbol_rules.Policy(provided=provided),
    ).outcome()
    messages = (f for f in outcome.findings if f.rule == "protobuf-input")
    return (f.line or 0 for f in messages)


@pytest.mark.parametrize(
    "source",
    FrozenList((
        "scip.Index.FromString(payload)",
        "Model.FromString(payload)",
        "item = Model()\nitem.ParseFromString(payload)",
        "def read(payload):\n    item: Model = scip.Index()\n    item.ParseFromString(payload)\n    return item",
    )),
)
def test_generated_message_decode_has_one_boundary(
    tmp_path: Path,
    source: str,
) -> None:
    (line,) = diagnostics(tmp_path, source)
    assert line == next(
        i
        for i, s in enumerate((IMPORTS + source).splitlines(), 1)
        if "FromString" in s
    )


@pytest.mark.parametrize(
    "source",
    FrozenList((
        "scip.Similar.FromString(data)",
        "Other.FromString(data)",
        "def read(Model): return Model.FromString(data)",
        "def read(scip): return scip.Index.FromString(data)",
        "def read(item: Model): item.ParseFromString(data)",
        "item = Model(existing=42)\nitem.ParseFromString(data)",
        "item = Model()\nitem.MergeFromString(data)",
        "item = Model()\ntouch(item)\nitem.ParseFromString(data)",
        "item = Model()\nlength = item.ParseFromString(data)",
        "item = Model()\nitem.SerializeToString()",
        "Model.FromString(data[:size])",
        "Model.FromString(stream.read(size))",
        "unknown.FromString(data)",
        "number = tag >> 3",
        WIRE.replace("tag & 7", "unrelated & 7"),
        WIRE.replace("byte & 127", "byte"),
        WIRE.replace("match tag & 7", "match tag"),
    )),
)
def test_unproven_or_partial_input_does_not_trigger_a_codec_migration(
    tmp_path: Path,
    source: str,
) -> None:
    assert not FrozenList(diagnostics(tmp_path, source))


def test_wire_reader_requires_tag_dispatch_and_varint_decoding(
    tmp_path: Path,
) -> None:
    (line,) = diagnostics(tmp_path, WIRE)
    assert line == next(
        i
        for i, s in enumerate((IMPORTS + WIRE).splitlines(), 1)
        if s.startswith("def field")
    )


def test_no_migration_for_generated_modules_or_unavailable_apis(
    tmp_path: Path,
) -> None:
    source = "Model.FromString(payload)"
    generated = diagnostics(
        tmp_path, source, path=PurePosixPath("src/data_pb2.py")
    )
    assert not FrozenList(generated)
    assert not FrozenList(
        diagnostics(tmp_path, source, codec="Protobuf: object\n")
    )
    assert not FrozenList(
        diagnostics(tmp_path, source, codec="class Yaml: ...\n")
    )
    tested = diagnostics(
        tmp_path, source, path=PurePosixPath("tests/test_reader.py")
    )
    assert not FrozenList(tested)


def test_decoder_exports_respect_the_project_and_runtime_role(
    tmp_path: Path,
) -> None:
    project(tmp_path)
    given = context(tmp_path)
    assert available(
        given, role=None, requested=std_api.DECODERS
    ) == FrozenOrderedSet(("std.codec.Protobuf", "std.codec.Yaml"))
    assert not available(given, role="runtime", requested=std_api.DECODERS)
    assert not available(
        given,
        role=None,
        requested=FrozenOrderedSet(("std.collections.duplicates",)),
    )


def test_protobuf_exception_names_the_input_site(tmp_path: Path) -> None:
    source = "def permitted(data): return Model.FromString(data)\ndef other(data): return Model.FromString(data)"
    exception = entry(str(FILE), rule="protobuf-input")
    lines = diagnostics(
        tmp_path, source, exceptions=exception + 'names = ["permitted"]\n'
    )
    assert FrozenList(lines) == (6,)


def test_protobuf_lookup_retains_both_providers_and_incomplete_searches(
    tmp_path: Path,
) -> None:
    name = "google.protobuf.wrappers_pb2"
    module = "google/protobuf/wrappers_pb2.py"
    stub = "google-stubs/protobuf/wrappers_pb2.pyi"
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            module: "DESCRIPTOR = build()\n",
            stub: "class StringValue: ...\n",
            "google/__init__.py": "",
            "google/protobuf/__init__.py": "",
            "google-stubs/protobuf/__init__.pyi": "",
        }),
    )
    found = source_with_stubs(name, read=source_reader(tmp_path))
    assert isinstance(found, FoundModule)
    assert found.source.module == name
    assert found.source.file == tmp_path / stub
    paths = FrozenOrderedSet(
        provider.path for provider in found.search.providers
    )
    assert tmp_path / module in paths
    assert tmp_path / stub in paths
    write(tmp_path, files=FrozenOrderedDict.of({stub: "class StringValue("}))
    broken = source_with_stubs(name, read=source_reader(tmp_path))
    assert isinstance(broken, UnknownModule)
    assert broken.reason is LookupFailure.PARSE
    assert broken.path == tmp_path / stub
    assert broken.source is not None
    assert broken.source.file == tmp_path / module


def test_namespace_stub_and_generated_module_must_share_an_installation(
    tmp_path: Path,
) -> None:
    site = ".venv/lib/python3.15/site-packages"
    module = "google/protobuf/wrappers_pb2"
    source = "from google.protobuf.wrappers_pb2 import StringValue\nStringValue.FromString(data)"
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            f"{site}/google/protobuf/__init__.py": "",
            f"{site}/google/protobuf/message.py": "class Message: ...\n",
            f"{site}/{module}.py": "DESCRIPTOR = build()\n",
            f"{site}/google-stubs/protobuf/__init__.pyi": "",
            f"{site}/google-stubs/protobuf/wrappers_pb2.pyi": (
                "from google.protobuf import message as _message\n"
                "class StringValue(_message.Message): ...\n"
            ),
            "std/__init__.py": "",
            "std/codec/__init__.py": CODEC,
        }),
    )
    result = symbol_rules.run(
        tmp_path,
        sources=FrozenOrderedDict.of({FILE: source}),
        exceptions=load(None),
        selection=in_memory(tmp_path),
        policy=symbol_rules.Policy(provided=std_api.DECODERS),
    ).outcome()
    assert FrozenList(f.rule for f in result.findings) == ("protobuf-input",)
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "src/google/__init__.py": "",
            "src/google/protobuf/__init__.py": "",
            f"src/{module}.py": "class StringValue: ...\n",
        }),
    )
    shadowed = symbol_rules.run(
        tmp_path,
        sources=FrozenOrderedDict.of({FILE: source}),
        exceptions=load(None),
        selection=in_memory(tmp_path),
        policy=symbol_rules.Policy(provided=std_api.DECODERS),
    ).outcome()
    assert not shadowed.findings
