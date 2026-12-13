from json import dumps
from typing import Final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base.schema import EMPTY_MAPPING
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok
from std.schema import JsonValue

from standards_rust.languages.payloads import effects
from standards_rust.rules.api import documents
from standards_rust.rules.rustdoc import FunctionPointer, TraitObject
from tests.texts import api_run, read_metadata

ONLY_DATA: Final = (
    "; fix: take the plain values it would give, and keep the trait, closure"
    " or future in the shell, or, if it can't apply, an `api` exception with"
    " its reason"
)
PATHS: Final = FrozenOrderedDict({
    "1": FrozenOrderedDict({
        "path": FrozenList(("demo", "Store")),
        "crate_id": 0,
    }),
    "2": FrozenOrderedDict({
        "path": FrozenList(("core", "clone", "Clone")),
        "crate_id": 1,
    }),
    "3": FrozenOrderedDict({
        "path": FrozenList(("core", "ops", "function", "Fn")),
        "crate_id": 1,
    }),
    "4": FrozenOrderedDict({
        "path": FrozenList(("core", "iter", "traits", "iterator", "Iterator")),
        "crate_id": 1,
    }),
    "5": FrozenOrderedDict({
        "path": FrozenList(("core", "convert", "From")),
        "crate_id": 1,
    }),
    "9": FrozenOrderedDict({"path": FrozenList((1, 2)), "crate_id": 1}),
})


def pointer() -> Mapping[str, object]:
    return FrozenOrderedDict({"function_pointer": EMPTY_MAPPING})


def bound(trait: str, path: str = "", args: object = None) -> object:
    return FrozenOrderedDict({
        "trait_bound": FrozenOrderedDict({
            "trait": FrozenOrderedDict({
                "id": trait,
                "path": path,
                "args": args,
            }),
        }),
    })


def dyn(*traits: str) -> object:
    return FrozenOrderedDict({
        "dyn_trait": FrozenOrderedDict({
            "traits": FrozenList(
                FrozenOrderedDict({"trait": FrozenOrderedDict({"id": trait})})
                for trait in traits
            ),
        }),
    })


def generics(*params: object, where: Sequence[object] = ()) -> object:
    return FrozenOrderedDict({
        "params": FrozenList(params),
        "where_predicates": FrozenList(where),
    })


def param(name: str, *bounds: object) -> object:
    return FrozenOrderedDict({
        "name": name,
        "kind": FrozenOrderedDict({
            "type": FrozenOrderedDict({"bounds": FrozenList(bounds)}),
        }),
    })


def span(line: int, filename: str = "core/src/lib.rs") -> object:
    return FrozenOrderedDict({
        "filename": filename,
        "begin": FrozenList((line, 1)),
    })


def function(
    name: str,
    at: object,
    inputs: Sequence[object] = (),
    types: object = None,
    *,
    is_async: bool = False,
) -> object:
    signature = FrozenOrderedDict({
        "inputs": FrozenList(FrozenList(("x", kind)) for kind in inputs),
        "output": dyn(),
    })
    details = FrozenOrderedDict({
        "sig": signature,
        "generics": types or generics(),
        "header": FrozenOrderedDict({"is_async": is_async}),
    })
    return FrozenOrderedDict({
        "crate_id": 0,
        "name": name,
        "span": at,
        "inner": FrozenOrderedDict({"function": details}),
    })


def item(name: str | None, line: int, **inner: object) -> object:
    return FrozenOrderedDict({
        "crate_id": 0,
        "name": name,
        "span": span(line),
        "inner": inner,
    })


def implementation(
    line: int,
    items: Sequence[str] = (),
    **details: object,
) -> object:
    return item(
        None,
        line,
        impl=FrozenOrderedDict({
            "generics": generics(),
            "items": FrozenList(items),
            **details,
        }),
    )


def document(index: Mapping[str, object], version: int = 61) -> str:
    return dumps(
        FrozenOrderedDict({
            "format_version": version,
            "index": FrozenOrderedDict({**index}),
            "paths": FrozenOrderedDict({**PATHS}),
        }),
        default=dict,
    )


METADATA: Final = dumps(
    FrozenOrderedDict({
        "target_directory": "C:\\work\\target",
        "packages": FrozenList((
            FrozenOrderedDict({
                "name": "demo-core",
                "manifest_path": "C:\\work\\demo-core\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict({
                        "name": "demo-core",
                        "src_path": "C:\\work\\demo-core\\src\\lib.rs",
                        "kind": FrozenList(("lib",)),
                    }),
                )),
            }),
            FrozenOrderedDict({
                "name": "io",
                "manifest_path": "C:\\work\\io\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict({
                        "name": "io",
                        "src_path": "C:\\work\\io\\src\\lib.rs",
                        "kind": FrozenList(("rlib", "cdylib")),
                    }),
                )),
            }),
            FrozenOrderedDict({
                "name": "app",
                "manifest_path": "C:\\work\\app\\Cargo.toml",
                "targets": FrozenList((
                    FrozenOrderedDict({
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


def check(
    index: Mapping[str, object],
    exceptions: str = "",
    version: int = 61,
    *,
    completed: bool = True,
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
    ) == (DOC, "C:/work/target/doc/io.json")


def test_data_only_api_passes() -> None:
    vector = FrozenOrderedDict({
        "resolved_path": FrozenOrderedDict({
            "path": "Vec",
            "args": FrozenOrderedDict({
                "angle_bracketed": FrozenOrderedDict({
                    "args": FrozenList((
                        FrozenOrderedDict({
                            "type": FrozenOrderedDict({"primitive": "u8"}),
                        }),
                    )),
                }),
            }),
        }),
    })
    index = FrozenOrderedDict({
        "10": function("plain", span(3), FrozenList((vector,))),
        "11": function(
            "cloned",
            span(4),
            FrozenList((FrozenOrderedDict({"generic": "T"}),)),
            generics(param("T", bound("2"))),
        ),
        "12": FrozenOrderedDict({
            "crate_id": 1,
            "name": "foreign",
            "inner": FrozenOrderedDict({
                "function": FrozenOrderedDict({
                    "header": FrozenOrderedDict({"is_async": True}),
                }),
            }),
        }),
    })
    assert check(index) == ("All checks passed",)


def test_every_way_to_hand_the_core_an_effect() -> None:
    callback = FrozenOrderedDict({
        "impl_trait": FrozenList((
            bound(
                "3",
                args=FrozenOrderedDict({
                    "parenthesized": FrozenOrderedDict({
                        "inputs": FrozenList((pointer(),)),
                    }),
                }),
            ),
        )),
    })
    lines_bound = FrozenOrderedDict({
        "bound_predicate": FrozenOrderedDict({
            "bounds": FrozenList((bound("4"),)),
        }),
    })
    index = FrozenOrderedDict({
        "20": function(
            "port",
            span(5),
            FrozenList((FrozenOrderedDict({"generic": "S"}),)),
            generics(param("S", bound("1"))),
        ),
        "21": function(
            "dyn_port",
            span(6),
            FrozenList((
                FrozenOrderedDict({
                    "borrowed_ref": FrozenOrderedDict({"type": dyn("1", "2")}),
                }),
            )),
        ),
        "22": function("callback", span(7), FrozenList((callback,))),
        "23": function("pointer", span(8), FrozenList((pointer(),))),
        "24": function("later", span(9), is_async=True),
        "25": function(
            "lines",
            span(10),
            (),
            generics(where=FrozenList((lines_bound,))),
        ),
        "26": function(
            "unknown",
            span(11),
            FrozenList((
                FrozenOrderedDict({
                    "impl_trait": FrozenList((bound("99", path="Mystery"),)),
                }),
            )),
        ),
        "27": function(
            "odd",
            span(12),
            FrozenList((
                FrozenOrderedDict({
                    "impl_trait": FrozenList((bound("9", path="Odd"),)),
                }),
            )),
        ),
        "30": item("clock", 13, struct_field=pointer()),
        "31": item(
            "Engine",
            14,
            struct=FrozenOrderedDict({
                "generics": generics(param("S", bound("1"))),
            }),
        ),
        "32": FrozenOrderedDict({
            "crate_id": 0,
            "name": "Clock",
            "span": span(2, "core/src/types.rs"),
            "inner": FrozenOrderedDict({
                "type_alias": FrozenOrderedDict({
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
    index = FrozenOrderedDict({
        "20": function("port", span(5), FrozenList((dyn("99"),))),
    })
    assert check(index) == (
        f"core/src/lib.rs:5: `port` takes a trait object `dyn <unknown trait>`{ONLY_DATA}",
        "Found 1 issues",
    )


def test_only_types_outside_function_pointers_are_decoded() -> None:
    traits: JsonValue = FrozenOrderedDict({"traits": FrozenList()})
    inside: JsonValue = FrozenOrderedDict({
        "function_pointer": FrozenOrderedDict({
            "sig": FrozenOrderedDict({
                "inputs": FrozenList((
                    FrozenOrderedDict({"dyn_trait": traits}),
                )),
            }),
        }),
    })
    assert FrozenList(effects(inside)) == (Ok(FunctionPointer()),)
    assert FrozenList(
        effects([FrozenOrderedDict({"dyn_trait": traits}), inside]),
    ) == (Ok(TraitObject(traits=FrozenList())), Ok(FunctionPointer()))


def test_impls() -> None:
    boxed_fn = FrozenOrderedDict({
        "angle_bracketed": FrozenOrderedDict({
            "args": FrozenList((FrozenOrderedDict({"type": dyn("3")}),)),
        }),
    })
    index = FrozenOrderedDict({
        "1": item(
            "Store",
            19,
            trait=FrozenOrderedDict({"generics": generics()}),
        ),
        "40": implementation(
            20,
            ("41",),
            trait=FrozenOrderedDict({"id": "5", "args": boxed_fn}),
        ),
        "41": function("from", span(21), FrozenList((dyn(),))),
        "42": implementation(22, generics=generics(param("I", bound("4")))),
        "43": implementation(
            23,
            ("44",),
            is_synthetic=True,
            generics=generics(param("T", bound("4"))),
        ),
        "44": function("synthetic_method", span(24), FrozenList((pointer(),))),
        "45": implementation(
            25,
            ("46",),
            blanket_impl=FrozenOrderedDict({"generic": "T"}),
            generics=generics(param("T", bound("4"))),
        ),
        "46": function("blanket_method", span(26), FrozenList((pointer(),))),
        "47": implementation(27, ("48",), trait=FrozenOrderedDict({"id": "1"})),
        "48": function("load", span(28), FrozenList((pointer(),))),
        "50": FrozenOrderedDict({
            "crate_id": 1,
            "inner": FrozenOrderedDict({
                "impl": FrozenOrderedDict({
                    "trait": FrozenOrderedDict({"id": "2"}),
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
    index = FrozenOrderedDict({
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
    index = FrozenOrderedDict({
        "70": FrozenOrderedDict({
            "crate_id": 0,
            "inner": FrozenOrderedDict({"struct_field": pointer()}),
        }),
        "71": FrozenOrderedDict({
            "crate_id": 0,
            "name": "x",
            "span": FrozenOrderedDict({
                "filename": "a.rs",
                "begin": FrozenList(("1",)),
            }),
            "inner": FrozenOrderedDict({"struct_field": pointer()}),
        }),
        "72": FrozenOrderedDict({
            "crate_id": 0,
            "name": "y",
            "span": FrozenOrderedDict({"filename": "a.rs", "begin": ()}),
            "inner": FrozenOrderedDict({"struct_field": pointer()}),
        }),
    })
    assert check(index)[:-1] == (
        f"?:0: `impl` takes a function pointer{ONLY_DATA}",
        f"a.rs:0: `x` takes a function pointer{ONLY_DATA}",
        f"a.rs:0: `y` takes a function pointer{ONLY_DATA}",
    )


EXCEPTED_INDEX: Final = FrozenOrderedDict({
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
    assert len(api_run((document(EXCEPTED_INDEX),), load(None)).lines) == 3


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
    assert (
        next(reversed(check(EMPTY_MAPPING, entries, version=62)))
        == "Found 1 issues"
    )
    assert check(EMPTY_MAPPING, entries, completed=False) == (
        "All checks passed",
    )
    assert check(EMPTY_MAPPING) == ("All checks passed",)


def test_an_untested_format_is_an_api_finding() -> None:
    found = api_run((document(EMPTY_MAPPING, 62),), load("")).findings
    assert FrozenList(finding.rule for finding in found) == ("api",)
