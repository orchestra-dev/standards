from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.schema import EMPTY_MAPPING, FrozenJsonValue
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)
from std.result import Ok

from standards_rust.languages.payloads import effects
from standards_rust.rules.api import documents
from standards_rust.rules.rust_paths import RustPath, rust_path
from standards_rust.rules.rustdoc import (
    FunctionPointer,
    TraitObject,
)
from standards_rust.rules.verdicts import RunCompletion
from tests.cases import FunctionKind
from tests.texts import api_run, read_metadata

EMPTY_TRAIT: Final = rust_path("")
ONLY_DATA: Final = (
    "; fix: take the plain values it would give, and keep the trait, closure"
    " or future in the shell, or, if it can't apply, an `api` exception with"
    " its reason"
)
PATHS: Final = FrozenOrderedDict.of({
    "1": FrozenOrderedDict.of({
        "path": FrozenList(("demo", "Store")),
        "crate_id": 0,
    }),
    "2": FrozenOrderedDict.of({
        "path": FrozenList(("core", "clone", "Clone")),
        "crate_id": 1,
    }),
    "3": FrozenOrderedDict.of({
        "path": FrozenList(("core", "ops", "function", "Fn")),
        "crate_id": 1,
    }),
    "4": FrozenOrderedDict.of({
        "path": FrozenList(("core", "iter", "traits", "iterator", "Iterator")),
        "crate_id": 1,
    }),
    "5": FrozenOrderedDict.of({
        "path": FrozenList(("core", "convert", "From")),
        "crate_id": 1,
    }),
    "9": FrozenOrderedDict.of({"path": FrozenList((1, 2)), "crate_id": 1}),
})


def pointer() -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({"function_pointer": EMPTY_MAPPING})


def bound(
    trait: str,
    path: RustPath = EMPTY_TRAIT,
    args: object = None,
) -> object:
    return FrozenOrderedDict.of({
        "trait_bound": FrozenOrderedDict.of({
            "trait": FrozenOrderedDict.of({
                "id": trait,
                "path": str(path),
                "args": args,
            }),
        }),
    })


def dyn(*traits: str) -> object:
    return FrozenOrderedDict.of({
        "dyn_trait": FrozenOrderedDict.of({
            "traits": FrozenList(
                FrozenOrderedDict.of({
                    "trait": FrozenOrderedDict.of({"id": trait})
                })
                for trait in traits
            ),
        }),
    })


def generics(*params: object, where: Iterable[object] = ()) -> object:
    return FrozenOrderedDict.of({
        "params": FrozenList(params),
        "where_predicates": FrozenList(where),
    })


def param(name: str, *bounds: object) -> object:
    return FrozenOrderedDict.of({
        "name": name,
        "kind": FrozenOrderedDict.of({
            "type": FrozenOrderedDict.of({"bounds": FrozenList(bounds)}),
        }),
    })


def bounded(name: str, trait: str) -> object:
    parameter = param(name, bound(trait))
    return generics(parameter)


def span(line: int, filename: str = "core/src/lib.rs") -> object:
    return FrozenOrderedDict.of({
        "filename": filename,
        "begin": FrozenList((line, 1)),
    })


def function(
    name: str,
    at: object,
    inputs: Iterable[object] = (),
    types: object = None,
    *,
    kind: FunctionKind = FunctionKind.SYNC,
) -> object:
    signature = FrozenOrderedDict.of({
        "inputs": FrozenList(FrozenList(("x", kind)) for kind in inputs),
        "output": dyn(),
    })
    details = FrozenOrderedDict.of({
        "sig": signature,
        "generics": types or generics(),
        "header": FrozenOrderedDict.of({
            "is_async": kind is FunctionKind.ASYNC
        }),
    })
    return FrozenOrderedDict.of({
        "crate_id": 0,
        "name": name,
        "span": at,
        "inner": FrozenOrderedDict.of({"function": details}),
    })


def item(name: str | None, line: int, **inner: object) -> object:
    return FrozenOrderedDict.of({
        "crate_id": 0,
        "name": name,
        "span": span(line),
        "inner": inner,
    })


def implementation(
    line: int,
    items: Iterable[str] = (),
    **details: object,
) -> object:
    return item(
        None,
        line,
        impl=FrozenOrderedDict.of({
            "generics": generics(),
            "items": FrozenList(items),
            **details,
        }),
    )


def document[V](index: OrderedMapping[str, V], version: int = 61) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "format_version": version,
            "index": FrozenOrderedDict.of({**index}),
            "paths": FrozenOrderedDict.of({**PATHS}),
        }),
        default=dict,
    )


METADATA: Final = dumps(
    FrozenOrderedDict.of({
        "target_directory": "C:\\work\\target",
        "packages": FrozenList((
            FrozenOrderedDict.of({
                "name": "demo-core",
                "manifest_path": "C:\\work\\demo-core\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict.of({
                        "name": "demo-core",
                        "src_path": "C:\\work\\demo-core\\src\\lib.rs",
                        "kind": FrozenList(("lib",)),
                    }),
                )),
            }),
            FrozenOrderedDict.of({
                "name": "io",
                "manifest_path": "C:\\work\\io\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict.of({
                        "name": "io",
                        "src_path": "C:\\work\\io\\src\\lib.rs",
                        "kind": FrozenList(("rlib", "cdylib")),
                    }),
                )),
            }),
            FrozenOrderedDict.of({
                "name": "app",
                "manifest_path": "C:\\work\\app\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict.of({
                        "name": "app",
                        "src_path": "C:\\work\\app\\src\\lib.rs",
                        "kind": FrozenList(("bin",)),
                    }),
                )),
            }),
        )),
    }),
    default=dict,
)
DOC: Final = "C:/work/target/doc/demo_core.json"


def check[V](
    index: OrderedMapping[str, V],
    exceptions: str = "",
    version: int = 61,
    *,
    completed: RunCompletion = RunCompletion.COMPLETE,
) -> FrozenList[str]:
    outcome = api_run(
        (document(index, version),),
        load(exceptions),
        completed=completed,
    )
    if not any(line.startswith("exceptions.toml (") for line in outcome.lines):
        assert_findings_name_the_fix(outcome)
    return outcome.lines


def test_documents_for_the_named_library_packages() -> None:
    assert documents(
        read_metadata(METADATA),
        packages=("demo-core", "io", "app"),
    ) == (PurePosixPath(DOC), PurePosixPath("C:/work/target/doc/io.json"))


def test_data_only_api_passes() -> None:
    vector = FrozenOrderedDict.of({
        "resolved_path": FrozenOrderedDict.of({
            "path": "Vec",
            "args": FrozenOrderedDict.of({
                "angle_bracketed": FrozenOrderedDict.of({
                    "args": FrozenList((
                        FrozenOrderedDict.of({
                            "type": FrozenOrderedDict.of({"primitive": "u8"}),
                        }),
                    )),
                }),
            }),
        }),
    })
    index = FrozenOrderedDict.of({
        "10": function("plain", span(3), FrozenList((vector,))),
        "11": function(
            "cloned",
            span(4),
            FrozenList((FrozenOrderedDict.of({"generic": "T"}),)),
            bounded("T", "2"),
        ),
        "12": FrozenOrderedDict.of({
            "crate_id": 1,
            "name": "foreign",
            "inner": FrozenOrderedDict.of({
                "function": FrozenOrderedDict.of({
                    "header": FrozenOrderedDict.of({"is_async": True}),
                }),
            }),
        }),
    })
    assert check(index) == ("All checks passed",)


def test_every_way_to_hand_the_core_an_effect() -> None:
    callback = FrozenOrderedDict.of({
        "impl_trait": FrozenList((
            bound(
                "3",
                args=FrozenOrderedDict.of({
                    "parenthesized": FrozenOrderedDict.of({
                        "inputs": FrozenList((pointer(),)),
                    }),
                }),
            ),
        )),
    })
    lines_bound = FrozenOrderedDict.of({
        "bound_predicate": FrozenOrderedDict.of({
            "bounds": FrozenList((bound("4"),)),
        }),
    })
    constraints = generics(where=FrozenList((lines_bound,)))
    index = FrozenOrderedDict.of({
        "20": function(
            "port",
            span(5),
            FrozenList((FrozenOrderedDict.of({"generic": "S"}),)),
            bounded("S", "1"),
        ),
        "21": function(
            "dyn_port",
            span(6),
            FrozenList((
                FrozenOrderedDict.of({
                    "borrowed_ref": FrozenOrderedDict.of({
                        "type": dyn("1", "2")
                    }),
                }),
            )),
        ),
        "22": function("callback", span(7), FrozenList((callback,))),
        "23": function("pointer", span(8), FrozenList((pointer(),))),
        "24": function("later", span(9), kind=FunctionKind.ASYNC),
        "25": function(
            "lines",
            span(10),
            (),
            constraints,
        ),
        "26": function(
            "unknown",
            span(11),
            FrozenList((
                FrozenOrderedDict.of({
                    "impl_trait": FrozenList((
                        bound("99", path=rust_path("Mystery")),
                    )),
                }),
            )),
        ),
        "27": function(
            "odd",
            span(12),
            FrozenList((
                FrozenOrderedDict.of({
                    "impl_trait": FrozenList((
                        bound("9", path=rust_path("Odd")),
                    )),
                }),
            )),
        ),
        "30": item("clock", 13, struct_field=pointer()),
        "31": item(
            "Engine",
            14,
            struct=FrozenOrderedDict.of({
                "generics": bounded("S", "1"),
            }),
        ),
        "32": FrozenOrderedDict.of({
            "crate_id": 0,
            "name": "Clock",
            "span": span(2, "core/src/types.rs"),
            "inner": FrozenOrderedDict.of({
                "type_alias": FrozenOrderedDict.of({
                    "generics": generics(),
                    "type": pointer(),
                }),
            }),
        }),
    })
    assert check(index) == (
        f"core/src/lib.rs:5: `port` is bounded by `demo::Store`{ONLY_DATA}",
        f"core/src/lib.rs:6: `dyn_port` takes a trait object `dyn demo::Store, core::clone::Clone`{ONLY_DATA}",
        f"core/src/lib.rs:7: `callback` is bounded by `core::ops::function::Fn`{ONLY_DATA}",
        f"core/src/lib.rs:7: `callback` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:8: `pointer` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:9: `later` is async{ONLY_DATA}",
        f"core/src/lib.rs:10: `lines` is bounded by `core::iter::traits::iterator::Iterator`{ONLY_DATA}",
        f"core/src/lib.rs:11: `unknown` is bounded by `Mystery`{ONLY_DATA}",
        f"core/src/lib.rs:12: `odd` is bounded by `Odd`{ONLY_DATA}",
        f"core/src/lib.rs:13: `clock` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:14: `Engine` is bounded by `demo::Store`{ONLY_DATA}",
        f"core/src/types.rs:2: `Clock` takes a function pointer{ONLY_DATA}",
        "Found 12 issues",
    )


def test_an_unknown_trait_without_a_path_is_named_unknown() -> None:
    index = FrozenOrderedDict.of({
        "20": function("port", span(5), FrozenList((dyn("99"),))),
    })
    assert check(index) == (
        f"core/src/lib.rs:5: `port` takes a trait object `dyn <unknown trait>`{ONLY_DATA}",
        "Found 1 issues",
    )


def test_only_types_outside_function_pointers_are_decoded() -> None:
    traits = FrozenOrderedDict[str, FrozenJsonValue]((
        ("traits", FrozenList[FrozenJsonValue]()),
    ))
    trait = FrozenOrderedDict[str, FrozenJsonValue]((("dyn_trait", traits),))
    signature = FrozenOrderedDict[str, FrozenJsonValue]((
        ("inputs", FrozenList((trait,))),
    ))
    pointer = FrozenOrderedDict[str, FrozenJsonValue]((("sig", signature),))
    inside = FrozenOrderedDict[str, FrozenJsonValue]((
        ("function_pointer", pointer),
    ))
    assert FrozenList(effects(inside)) == (Ok(FunctionPointer()),)
    nodes = FrozenList[FrozenJsonValue]((trait, inside))
    assert FrozenList(
        effects(nodes),
    ) == (Ok(TraitObject(traits=FrozenList())), Ok(FunctionPointer()))


def test_impls() -> None:
    boxed_fn = FrozenOrderedDict.of({
        "angle_bracketed": FrozenOrderedDict.of({
            "args": FrozenList((FrozenOrderedDict.of({"type": dyn("3")}),)),
        }),
    })
    index = FrozenOrderedDict.of({
        "1": item(
            "Store",
            19,
            trait=FrozenOrderedDict.of({"generics": generics()}),
        ),
        "40": implementation(
            20,
            ("41",),
            trait=FrozenOrderedDict.of({"id": "5", "args": boxed_fn}),
        ),
        "41": function("from", span(21), FrozenList((dyn(),))),
        "42": implementation(22, generics=bounded("I", "4")),
        "43": implementation(
            23,
            ("44",),
            is_synthetic=True,
            generics=bounded("T", "4"),
        ),
        "44": function("synthetic_method", span(24), FrozenList((pointer(),))),
        "45": implementation(
            25,
            ("46",),
            blanket_impl=FrozenOrderedDict.of({"generic": "T"}),
            generics=bounded("T", "4"),
        ),
        "46": function("blanket_method", span(26), FrozenList((pointer(),))),
        "47": implementation(
            27, ("48",), trait=FrozenOrderedDict.of({"id": "1"})
        ),
        "48": function("load", span(28), FrozenList((pointer(),))),
        "50": FrozenOrderedDict.of({
            "crate_id": 1,
            "inner": FrozenOrderedDict.of({
                "impl": FrozenOrderedDict.of({
                    "trait": FrozenOrderedDict.of({"id": "2"}),
                    "items": FrozenList(("51",)),
                }),
            }),
        }),
        "51": function(
            "not_foreign_impl_member",
            span(29),
            FrozenList((pointer(),)),
        ),
    })
    assert check(index) == (
        f"core/src/lib.rs:20: `impl` takes a trait object `dyn core::ops::function::Fn`{ONLY_DATA}",
        f"core/src/lib.rs:22: `impl` is bounded by `core::iter::traits::iterator::Iterator`{ONLY_DATA}",
        f"core/src/lib.rs:28: `load` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:29: `not_foreign_impl_member` takes a function pointer{ONLY_DATA}",
        "Found 4 issues",
    )


def test_findings_are_deduplicated_and_sorted() -> None:
    index = FrozenOrderedDict.of({
        "60": function(
            "z",
            span(1, "b.rs"),
            FrozenList((pointer(), pointer())),
        ),
        "61": function("a", span(9), FrozenList((pointer(),))),
        "62": function("b", span(3), FrozenList((pointer(),))),
        "63": function("y", span(3), FrozenList((pointer(),))),
    })
    assert check(index)[:-1] == (
        f"b.rs:1: `z` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:3: `b` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:3: `y` takes a function pointer{ONLY_DATA}",
        f"core/src/lib.rs:9: `a` takes a function pointer{ONLY_DATA}",
    )


def test_missing_spans_and_names() -> None:
    index = FrozenOrderedDict.of({
        "70": FrozenOrderedDict.of({
            "crate_id": 0,
            "inner": FrozenOrderedDict.of({"struct_field": pointer()}),
        }),
        "71": FrozenOrderedDict.of({
            "crate_id": 0,
            "name": "x",
            "span": FrozenOrderedDict.of({
                "filename": "a.rs",
                "begin": FrozenList(("1",)),
            }),
            "inner": FrozenOrderedDict.of({"struct_field": pointer()}),
        }),
        "72": FrozenOrderedDict.of({
            "crate_id": 0,
            "name": "y",
            "span": FrozenOrderedDict.of({"filename": "a.rs", "begin": ()}),
            "inner": FrozenOrderedDict.of({"struct_field": pointer()}),
        }),
    })
    assert check(index)[:-1] == (
        f"?:0: `impl` takes a function pointer{ONLY_DATA}",
        f"a.rs:0: `x` takes a function pointer{ONLY_DATA}",
        f"a.rs:0: `y` takes a function pointer{ONLY_DATA}",
    )


EXCEPTED_INDEX: Final = FrozenOrderedDict.of({
    "80": function("a", span(1), FrozenList((pointer(),))),
    "81": function("b", span(2, "core/src/other.rs"), FrozenList((pointer(),))),
})


def test_an_api_exception_covers_matching_files_only() -> None:
    assert check(EXCEPTED_INDEX, entry("core/src/lib.rs", rule="api")) == (
        f"core/src/other.rs:2: `b` takes a function pointer{ONLY_DATA}",
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "exceptions",
    FrozenList((
        entry("core/src/lib.rs", rule="shell"),
        entry("core/**", rule="flaky"),
        "",
    )),
)
def test_other_exceptions_leave_api_findings(exceptions: str) -> None:
    assert len(check(EXCEPTED_INDEX, exceptions)) == 3


def test_no_exceptions_file_covers_nothing() -> None:
    outcome = api_run((document(EXCEPTED_INDEX),), load(None))
    assert len(outcome.lines) == 3


def test_untested_format() -> None:
    assert check(EMPTY_MAPPING, version=62) == (
        "rustdoc.py:0: rustdoc JSON format 62 is untested; fix: check rustdoc.py against it and add 62 to FORMATS",
        "Found 1 issues",
    )


def test_an_api_exception_stays_live_until_the_last_match_disappears() -> None:
    entries = entry("core/**/*.rs", rule="api") + entry(
        "core/src/lib.rs",
        rule="api",
    )
    assert check(EXCEPTED_INDEX, entries) == ("All checks passed",)
    broad, exact, summary = check(EMPTY_MAPPING, entries)
    assert "exceptions.toml (core/**/*.rs, api)" in broad
    assert "exceptions.toml (core/src/lib.rs, api)" in exact
    assert summary == "Found 2 issues"
    unsupported = check(EMPTY_MAPPING, entries, version=62)
    assert next(reversed(unsupported)) == "Found 1 issues"
    assert check(
        EMPTY_MAPPING, entries, completed=RunCompletion.INCOMPLETE
    ) == ("All checks passed",)
    assert check(EMPTY_MAPPING) == ("All checks passed",)


def test_an_untested_format_is_an_api_finding() -> None:
    found = api_run((document(EMPTY_MAPPING, 62),), load("")).findings
    assert FrozenList(finding.rule for finding in found) == ("api",)
