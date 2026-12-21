from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.ruff_policy import (
    ApiPolicy,
    Probe,
    policy_findings,
)
from standards_python.rules.tool_output import RuffViolation
lazy from standards_python.rules.pyproject import ProjectRole

SOURCE: Final = """\
import pickle as wire, dill
from pickle import loads as decode_wire
from copy import copy as shallow, deepcopy as deep
from copyreg import pickle as register
from jsonpickle import decode
from typing import cast

wire.loads(b"wire"); dill.loads(b"wire")
decode_wire(b"wire"); decode(b"wire")
shallow(None)
deep(None)
register(int, repr)
def local(wire):
    return wire.loads(b"wire")
undefined()
"""
SECURITY: Final = FrozenList((
    ("S403", 1, 8),
    ("S403", 1, 24),
    ("S403", 2, 6),
    ("S301", 8, 1),
    ("S301", 8, 22),
    ("S301", 9, 1),
    ("S301", 9, 23),
    ("F821", 15, 1),
))
BANNED: Final = FrozenList((
    ("pickle", 1, 8),
    ("pickle", 2, 1),
    ("copy", 3, 1),
    ("copyreg", 4, 1),
    ("typing.cast", 6, 20),
))


def diagnostics(path: PurePosixPath) -> FrozenList[RuffViolation]:
    return FrozenList((
        *(
            RuffViolation(
                path=path,
                line=row,
                column=column,
                code="TID251",
                name="banned-api",
                message=f"`{name}` is banned: example",
            )
            for name, row, column in BANNED
        ),
        *(
            RuffViolation(
                path=path,
                line=row,
                column=column,
                code=code,
                name=None,
                message="fixture",
            )
            for code, row, column in SECURITY
        ),
    ))


@pytest.mark.parametrize(
    ("location", "role"),
    FrozenList((
        ("src/app/api.py", None),
        ("tests/test_api.py", None),
        ("src/app/shell.py", None),
        ("src/app/api.py", "runtime"),
        ("src/app/shell.py", "runtime"),
    )),
)
def test_copy_policy_keeps_other_lint(
    location: str,
    role: ProjectRole | None,
    tmp_path: Path,
) -> None:
    path = PurePosixPath(location)
    original = diagnostics(path)
    shell: FrozenOrderedSet[PurePosixPath] = (
        FrozenOrderedSet((path,))
        if path.stem == "shell"
        else FrozenOrderedSet()
    )
    reported = policy_findings(
        original,
        policy=ApiPolicy(role=role, shell=shell),
        root=tmp_path,
        sources=FrozenOrderedDict.of({path: SOURCE}),
        probe=Probe.ACTIVE,
    )
    found = FrozenList(reported)
    shell_omissions = (("TID251", 6, 20),) if shell else ()
    runtime_omissions = (
        (
            ("TID251", 1, 8),
            ("TID251", 2, 1),
            ("TID251", 3, 1),
            ("TID251", 4, 1),
            ("S301", 8, 1),
            ("S301", 9, 1),
        )
        if role == "runtime"
        else ()
    )
    omitted = (
        ("S403", 1, 8),
        ("S403", 2, 6),
        *shell_omissions,
        *runtime_omissions,
    )
    assert found == FrozenList(
        item
        for item in original
        if (item.code, item.line, item.column) not in omitted
    )


def test_security_does_not_depend_on_an_excepted_api_finding(
    tmp_path: Path,
) -> None:
    path = PurePosixPath("src/app/api.py")
    found = FrozenList(
        item for item in diagnostics(path) if item.code != "TID251"
    )
    reported = policy_findings(
        found,
        policy=ApiPolicy(role=None, shell=FrozenOrderedSet()),
        root=tmp_path,
        sources=FrozenOrderedDict.of({path: SOURCE}),
        probe=Probe.ACTIVE,
    )
    assert FrozenList(reported) == found


def test_runtime_allows_parenthesized_and_aliased_pickle_uses(
    tmp_path: Path,
) -> None:
    path = PurePosixPath("src/app/api.py")
    found = FrozenList(
        RuffViolation(
            path=path,
            line=line,
            column=7,
            code="S301",
            name=None,
            message="fixture",
        )
        for line in (3, 4)
    )
    source = (
        "lazy from pickle import loads\nimport shelve\n"
        'one = (loads)(b"x")\ntwo = shelve.open\n'
    )
    reported = policy_findings(
        found,
        policy=ApiPolicy(role="runtime", shell=FrozenOrderedSet()),
        root=tmp_path,
        sources=FrozenOrderedDict.of({path: source}),
        probe=Probe.ACTIVE,
    )
    assert FrozenList(reported) == ()


@pytest.mark.parametrize("probe", FrozenList(Probe))
def test_only_strict_utf8_json_on_command_stdout_keeps_the_shell_warning(
    tmp_path: Path,
    probe: Probe,
) -> None:
    text = """from json import loads as read
import json as codec
def parse(done, blob):
    raw = read(done.stdout.decode())
    listing = codec.loads(done.stdout.decode("UTF-8"))
    text = codec.loads(blob)
    replaced = codec.loads(done.stderr.decode(errors="replace"))
    foreign = codec.loads(blob.decode("utf-8"))
    other = codec.loads(done.stdout.decode("latin-1"))
    escaped = codec.loads(done.stdout.decode("utf8", errors="ignore"))
    return raw, listing, text, replaced, foreign, other, escaped
"""
    path = PurePosixPath("src/app/shell/inputs.py")
    policy = ApiPolicy(role=None, shell=FrozenOrderedSet((path,)))
    entries = FrozenList(
        RuffViolation(
            path=path,
            line=line,
            column=contents.index("loads as" if line == 1 else "codec.loads")
            + 1,
            code="TID251",
            name="banned-api",
            message="`json.loads` is banned: use a declared schema",
        )
        for line, contents in enumerate(text.splitlines(), start=1)
        if line == 1 or "codec.loads" in contents
    )
    kept = policy_findings(
        entries,
        policy=policy,
        root=tmp_path,
        sources=FrozenOrderedDict.of({path: text}),
        probe=probe,
    )
    assert FrozenList(item.line for item in kept) == (1, 5)


def test_an_import_hidden_by_a_parameter_cannot_own_a_loader_call(
    tmp_path: Path,
) -> None:
    source = """from json import loads as read
def supplied(read, done):
    return read(done.stdout.decode("utf-8"))
"""
    path = PurePosixPath("src/app/shell/inputs.py")
    violation = RuffViolation(
        path=path,
        line=1,
        column=18,
        code="TID251",
        name="banned-api",
        message="`json.loads` is banned: use a declared schema",
    )
    kept = policy_findings(
        FrozenList((violation,)),
        policy=ApiPolicy(role=None, shell=FrozenOrderedSet((path,))),
        root=tmp_path,
        sources=FrozenOrderedDict.of({path: source}),
        probe=Probe.ACTIVE,
    )
    assert not FrozenList(kept)


YAML_MODULE: Final = "yaml.safe_load"
SHELL: Final = PurePosixPath("src/app/shell/document.py")
CORE_INPUT: Final = PurePosixPath("src/app/core/document.py")
YAML_API: Final = FrozenOrderedSet[str](("std.codec.Yaml",))
SCHEMA: Final = (
    "import yaml as codec\n"
    "from std.codec import validated as check\n"
    "def load(data):\n"
    "    return check(codec.safe_load(data), Config)\n"
)
BRIDGE: Final = """\
import yaml
from std.codec import Json

class Loader(yaml.SafeLoader):
    def resolve(self, kind, value, implicit):
        return "tag:yaml.org,2002:bool" if value == "true" else super().resolve(kind, value, implicit)

def read(raw):
    return convert(yaml.load, raw)

def convert(load, raw):
    return load(raw, Loader)

def decode(value, schema):
    text = yield from Json.render(value)
    return (yield from Json(schema).parse(text))
"""


def yaml_diagnostics(
    root: Path,
    source: str,
    *,
    policy: ApiPolicy,
    path: PurePosixPath = SHELL,
    probe: Probe = Probe.ACTIVE,
) -> FrozenList[RuffViolation]:
    api = (
        "yaml.load"
        if "yaml.load" in source or "codec.load" in source
        else YAML_MODULE
    )
    _, _, site = api.rpartition(".")
    labels = ("codec." + site, "yaml." + site, site + " as")
    entries = FrozenList(
        RuffViolation(
            path=path,
            line=line,
            column=contents.index(label) + 1,
            code="TID251",
            name="banned-api",
            message=f"`{api}` is banned: decode into a declared schema",
        )
        for line, contents in enumerate(source.splitlines(), start=1)
        if (label := next((item for item in labels if item in contents), None))
    )
    sources = FrozenOrderedDict.of({path: source})
    return FrozenList(
        policy_findings(
            entries,
            policy=policy,
            root=root,
            sources=sources,
            probe=probe,
        )
    )


@pytest.mark.parametrize("probe", FrozenList(Probe))
@pytest.mark.parametrize(
    ("source", "api"),
    FrozenList((
        (SCHEMA, YAML_MODULE),
        (
            SCHEMA.replace(
                "check(codec.safe_load(data), Config)",
                "table = codec.safe_load(data)\n    return check(table, Config)",
            ).replace("return table =", "table ="),
            YAML_MODULE,
        ),
        (
            SCHEMA.replace(
                "import yaml as codec", "from yaml import safe_load as parse"
            ).replace("codec.safe_load", "parse"),
            YAML_MODULE,
        ),
        (
            SCHEMA.replace(
                "codec.safe_load(data)",
                "codec.load(data, Loader=codec.SafeLoader)",
            ),
            "yaml.load",
        ),
        (BRIDGE, "yaml.load"),
    )),
)
def test_yaml_schema_guidance_stays_with_one_existing_diagnostic(
    tmp_path: Path,
    source: str,
    api: str,
    probe: Probe,
) -> None:
    policy = ApiPolicy(
        role=None, shell=FrozenOrderedSet((SHELL,)), provided=YAML_API
    )
    (found,) = yaml_diagnostics(tmp_path, source, policy=policy, probe=probe)
    assert found.code == "TID251"
    assert api in found.message
    assert "Yaml(Schema).parse(text)" in found.message
    assert "decode(Utf8)" in found.message
    assert "yaml" in found.message
    assert "aliases" in found.message


@pytest.mark.parametrize(
    "source",
    FrozenList((
        SCHEMA.replace("load(data):", "load(data, codec):"),
        SCHEMA.replace("load(data):", "load(data, check):"),
        SCHEMA.replace("codec.safe_load(data)", "codec.safe_load_all(data)"),
        SCHEMA.replace(
            "codec.safe_load(data)", "codec.load(data, Loader=Extras)"
        ),
        SCHEMA.replace(
            "codec.safe_load(data)",
            "codec.safe_load('label: &alias data\\ncopy: *alias')",
        ),
        SCHEMA.replace(
            "codec.safe_load(data)", "codec.safe_load('value: !location file')"
        ),
        SCHEMA.replace("codec.safe_load(data)", "table"),
        SCHEMA.replace(
            "check(codec.safe_load(data), Config)", "codec.safe_load(data)"
        ),
        SCHEMA.replace(
            "check(codec.safe_load(data), Config)", "other.load(data)"
        ),
        SCHEMA.replace("codec.safe_load(data)", "codec.dump(data)"),
        BRIDGE.replace("yaml.SafeLoader", "CustomLoader"),
        BRIDGE.replace("Json.render", "other.render"),
        BRIDGE.replace("tag:yaml.org,2002:bool", "tag:example.org:widget"),
        BRIDGE + "Loader.add_constructor('!location', location)\n",
    )),
)
def test_yaml_guidance_leaves_other_semantics_alone(
    tmp_path: Path,
    source: str,
) -> None:
    policy = ApiPolicy(
        role=None, shell=FrozenOrderedSet((SHELL,)), provided=YAML_API
    )
    assert not yaml_diagnostics(tmp_path, source, policy=policy)


def test_yaml_guidance_requires_a_supported_decoder_and_preserves_core_policy(
    tmp_path: Path,
) -> None:
    old = ApiPolicy(role=None, shell=FrozenOrderedSet((SHELL,)))
    runtime = ApiPolicy(role="runtime", shell=old.shell, provided=YAML_API)
    assert not yaml_diagnostics(tmp_path, SCHEMA, policy=old)
    assert not yaml_diagnostics(tmp_path, SCHEMA, policy=runtime)
    (plain,) = yaml_diagnostics(tmp_path, SCHEMA, policy=old, path=CORE_INPUT)
    assert (
        plain.message
        == "`yaml.safe_load` is banned: decode into a declared schema"
    )
    policy = ApiPolicy(role=None, shell=old.shell, provided=YAML_API)
    (guided,) = yaml_diagnostics(
        tmp_path, SCHEMA, policy=policy, path=CORE_INPUT
    )
    assert "Yaml(Schema)" in guided.message
    (custom,) = yaml_diagnostics(
        tmp_path,
        SCHEMA.replace(
            "check(codec.safe_load(data), Config)", "codec.safe_load(data)"
        ),
        policy=policy,
        path=CORE_INPUT,
    )
    assert custom.message == plain.message
