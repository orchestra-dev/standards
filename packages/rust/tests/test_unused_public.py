from json import dumps
from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Finding, Passed, Verdict
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import entry, load, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)

from standards_rust.languages.payloads import decode_public
from standards_rust.rules.public_items import (
    OrdinaryItem,
    PublicItem,
    TraitItem,
    TupleField,
    UnreadDocument,
    public_items,
)
from standards_rust.rules.rust_paths import RustPath, rust_path
from standards_rust.rules.scip import Document, Occurrence
from standards_rust.rules.unused_public import (
    NO_ANALYZER,
    NO_CARGO,
    NO_LIBRARIES,
    UNINDEXED,
    Library,
    findings,
    run,
    settled,
    stopped,
    workspace,
)
from standards_rust.rules.verdicts import RunCompletion

LIBRARY: Final = "a/src/lib.rs"
APP: Final = "b/src/main.rs"
ROOTS: Final = FrozenOrderedDict.of({"a": "a", "b": "b"})
TEXTS: Final = FrozenOrderedDict.of({
    PurePosixPath(APP): (
        "let w = a::Wrap (4);\nlet tt: a::Tuple = x;\n"
        "let p = b::Tuple(1);\nlet q = a::Tuple(2);\n"
    ),
})


def name(descriptors: str, package: str = "a") -> str:
    return f"rust-analyzer cargo {package} 0.1.0 {descriptors}"


def at(
    line: int,
    descriptors: str,
    roles: int = 0,
    column: int = 0,
) -> Occurrence:
    return Occurrence(
        line=line,
        column=column,
        symbol=name(descriptors),
        roles=roles,
    )


DOCUMENTS: Final = FrozenList((
    Document(
        path=PurePosixPath(LIBRARY),
        occurrences=FrozenList((
            at(0, "lib/only_tests().", 1),
            at(1, "lib/Point#", 1),
            at(1, "lib/Point#x.", 1),
            at(2, "lib/Point#x."),
            at(3, "lib/Speak#", 1),
            at(3, "lib/Speak#speak().", 1),
            at(4, "lib/Other#", 1),
            at(4, "lib/Other#other().", 1),
            at(5, "lib/Wrap#", 1),
            at(6, "lib/Tuple#", 1),
            at(7, "lib/G1#", 1),
            at(7, "lib/G2#", 1),
            at(8, "lib/one/", 1),
            at(9, "lib/imported().", 1),
            at(10, "local 1", 1),
            at(12, "lib/one/twin().", 1),
            at(13, "lib/two/twin().", 1),
            at(14, "lib/impl#[Dog][Quiet]hush().", 1),
        )),
    ),
    Document(
        path=PurePosixPath(APP),
        occurrences=FrozenList((
            at(0, "lib/Wrap#", column=11),
            at(1, "lib/Tuple#", column=11),
            at(2, "lib/Point#"),
            Occurrence(
                line=2,
                column=11,
                symbol=name("main/Tuple#", "b"),
                roles=0,
            ),
            at(3, "lib/impl#[Dog][Speak]speak()."),
            at(3, "lib/Speak#"),
            at(3, "lib/Tuple().", column=11),
            at(4, "lib/impl#[G1]get()."),
            at(4, "lib/impl#[G2][Trait]get()."),
            at(5, "lib/one/helper()."),
            at(5, "lib/two/helper()."),
            at(6, "lib/imported().", 2),
            at(7, "lib/Other#"),
            Occurrence(
                line=8,
                column=0,
                symbol=name("main/impl#[Cat][Other]other().", "b"),
                roles=1,
            ),
            at(9, "lib/`Bounded<u8, MIN, MAX>`#", 0),
            at(9, "lib/impl#[`Bounded<u8, MIN, MAX>`]get()."),
            at(10, "lib/one/twin()."),
            at(11, "lib/get/"),
            at(11, "lib/Wrap#[get]"),
        )),
    ),
    Document(
        path=PurePosixPath("a/tests/only.rs"),
        occurrences=FrozenList((at(0, "lib/only_tests()."),)),
    ),
    Document(
        path=PurePosixPath("c/src/lib.rs"),
        occurrences=FrozenList((at(0, "lib/Tuple#"),)),
    ),
))


def item(
    item_name: str,
    line: int,
    owner: str = "",
    *,
    variant: type[PublicItem] = OrdinaryItem,
) -> PublicItem:
    return variant(
        name=item_name,
        path=PurePosixPath(LIBRARY),
        begin=line,
        end=line,
        owner=owner,
    )


ITEMS: Final = FrozenOrderedSet((
    item("only_tests", 1),
    item("Point", 2),
    item("x", 2, "Point"),
    item("speak", 4, "Speak", variant=TraitItem),
    item("other", 5, "Other", variant=TraitItem),
    item("0", 6, "Wrap", variant=TupleField),
    item("0", 7, "Tuple", variant=TupleField),
    item("get", 8, "G1"),
    item("get", 8, "G2"),
    item("helper", 9),
    item("imported", 10),
    item("get", 11, "Bounded<u8,MIN,MAX>"),
    item("get", 12, "Bounded<u16, MIN, MAX>"),
    OrdinaryItem(name="twin", path=PurePosixPath(LIBRARY), begin=13, end=14),
    item("twin", 14),
    item("get", 16),
    item("unwrap", 17, "Wrap"),
    item("new", 18, "Other"),
    item("gone", 19, "Quiet", variant=TraitItem),
    item("0", 20, "Ghost", variant=TupleField),
))


def test_findings_report_items_no_other_crate_uses() -> None:
    space = workspace(DOCUMENTS, roots=ROOTS, texts=TEXTS)
    found = findings(
        space,
        libraries=(Library(package="a", root="a", items=ITEMS),),
    )
    assert [(listed.rule, listed.line) for listed in found] == [
        ("unused-public:only_tests", 1),
        ("unused-public:Point::x", 2),
        ("unused-public:Tuple::0", 7),
        ("unused-public:G2::get", 8),
        ("unused-public:helper", 9),
        ("unused-public:imported", 10),
        ("unused-public:Bounded::get", 12),
        ("unused-public:twin", 14),
        ("unused-public:get", 16),
        ("unused-public:Wrap::unwrap", 17),
        ("unused-public:Other::new", 18),
        ("unused-public:Quiet::gone", 19),
        ("unused-public:Ghost::0", 20),
    ]


@pytest.mark.parametrize(
    ("rule", "said"),
    FrozenList((
        (
            "unused-public:Point::x",
            "`Point::x` is public but used only inside `a`",
        ),
        ("unused-public:only_tests", "`only_tests` is public but no code"),
        ("unused-public:helper", "`helper` is written inside a macro body"),
        ("unused-public:Bounded::get", "`Bounded::get` is public but no code"),
        ("unused-public:G2::get", "`G2::get` is public but no code"),
    )),
)
def test_findings_say_how_each_item_is_used(rule: str, said: str) -> None:
    space = workspace(DOCUMENTS, roots=ROOTS, texts=TEXTS)
    messages = FrozenOrderedDict(
        (found.rule, found.message)
        for found in findings(
            space,
            libraries=(Library(package="a", root="a", items=ITEMS),),
        )
    )
    message = messages.get(rule, "")
    assert said in message
    assert f"an `{rule}` exception with its reason" in message


@pytest.mark.parametrize(
    ("root", "path"),
    FrozenList((("a", PurePosixPath("a")), ("", PurePosixPath()))),
)
def test_findings_report_an_unread_rustdoc_format(
    root: str,
    path: PurePosixPath,
) -> None:
    space = workspace(DOCUMENTS, roots=ROOTS, texts=TEXTS)
    (found,) = findings(
        space,
        libraries=(
            Library(package="a", root=root, items=UnreadDocument(version=99)),
        ),
    )
    assert (found.path, found.line, found.rule) == (
        path,
        0,
        "unused-public",
    )
    assert "rustdoc JSON format 99 for `a`" in found.message


def test_run_honours_exceptions_and_reports_stale_ones() -> None:
    space = workspace(DOCUMENTS, roots=ROOTS, texts=TEXTS)
    libraries = (Library(package="a", root="a", items=ITEMS),)
    exceptions = load(
        entry(LIBRARY, rule="unused-public:only_tests")
        + entry(LIBRARY, rule="unused-public:Gone"),
    )
    outcome = run(
        space,
        libraries=libraries,
        exceptions=exceptions,
        completed=RunCompletion.COMPLETE,
    )
    rules = FrozenList(found.rule for found in outcome.findings)
    assert "unused-public:only_tests" not in rules
    assert rules.count("stale-exception") == 1
    assert LIBRARY in FrozenList(str(found.path) for found in outcome.findings)
    assert_findings_name_the_fix(
        run(
            space,
            libraries=libraries,
            exceptions=load(None),
            completed=RunCompletion.COMPLETE,
        ),
    )
    unfinished = run(
        space,
        libraries=libraries,
        exceptions=exceptions,
        completed=RunCompletion.INCOMPLETE,
    )
    assert "stale-exception" not in FrozenList(
        found.rule for found in unfinished.findings
    )


@pytest.mark.parametrize(
    ("statuses", "indexed", "log", "expected"),
    FrozenList((
        (EMPTY_MAPPING, 0, "", NO_LIBRARIES),
        (FrozenOrderedDict.of({"a": 127}), 0, "", NO_CARGO),
        (FrozenOrderedDict.of({"a": 0}), 127, "", NO_ANALYZER),
        (
            FrozenOrderedDict.of({"a": 0}),
            1,
            "error: Unknown binary 'rust-analyzer'",
            NO_ANALYZER,
        ),
        (FrozenOrderedDict.of({"a": 0}), 1, "error", UNINDEXED),
        (FrozenOrderedDict.of({"a": 1}), 0, "", UNINDEXED),
        (FrozenOrderedDict.of({"a": 0, "b": 1}), 0, "", None),
    )),
)
def test_stopped_names_why_the_check_cannot_run(
    statuses: OrderedMapping[str, int],
    indexed: int,
    log: str,
    expected: Verdict | None,
) -> None:
    assert stopped(statuses, indexed=indexed, log=log) == expected


def test_settled_fails_when_a_library_was_not_documented() -> None:
    found = FrozenList((
        Finding(
            rule="unused-public",
            message="unused",
            path=PurePosixPath(LIBRARY),
            line=1,
        ),
    ))
    passed = Verdict(status=Passed(), findings=found)
    assert settled(passed, statuses=FrozenOrderedDict.of({"a": 0})) == passed
    assert settled(
        passed,
        statuses=FrozenOrderedDict.of({"a": 0, "b": 1}),
    ) == Verdict(status=UNINDEXED.status, findings=found)


def span(line: int, end: int | None = None) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "filename": LIBRARY,
        "begin": FrozenList((line, 1)),
        "end": FrozenList((end or line, 9)),
    })


def entry_of(
    kind: str,
    details: object,
    item_name: str | None = None,
    **extra: object,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "crate_id": 0,
        "name": item_name,
        "span": span(1),
        "visibility": "public",
        "inner": FrozenOrderedDict.of({kind: details}),
        **extra,
    })


def resolved(path: RustPath, *arguments: object) -> object:
    angle = FrozenOrderedDict.of({
        "angle_bracketed": FrozenOrderedDict.of({
            "args": FrozenList(arguments),
            "constraints": FrozenList(),
        }),
    })
    return FrozenOrderedDict.of({
        "resolved_path": FrozenOrderedDict.of({
            "path": str(path),
            "id": 9,
            "args": angle,
        }),
    })


RUSTDOC: Final = FrozenOrderedDict.of({
    "1": entry_of("function", EMPTY_MAPPING, "free"),
    "2": entry_of(
        "struct",
        FrozenOrderedDict.of({
            "kind": FrozenOrderedDict.of({
                "plain": FrozenOrderedDict.of({"fields": FrozenList((3, 4))}),
            }),
            "impls": FrozenList(),
        }),
        "Point",
    ),
    "3": entry_of("struct_field", EMPTY_MAPPING, "x"),
    "4": entry_of("struct_field", EMPTY_MAPPING, "y", visibility="default"),
    "5": entry_of(
        "struct",
        FrozenOrderedDict.of({
            "kind": FrozenOrderedDict.of({"tuple": FrozenList((6, None))}),
        }),
        "Wrap",
    ),
    "6": entry_of("struct_field", EMPTY_MAPPING, "0"),
    "7": entry_of(
        "enum",
        FrozenOrderedDict.of({"variants": FrozenList((8,))}),
        "Mode",
    ),
    "8": entry_of(
        "variant",
        FrozenOrderedDict.of({"kind": "plain"}),
        "On",
        visibility="default",
    ),
    "10": entry_of(
        "trait",
        FrozenOrderedDict.of({"items": FrozenList((11,))}),
        "Speak",
    ),
    "11": entry_of("function", EMPTY_MAPPING, "speak", visibility="default"),
    "12": entry_of(
        "impl",
        FrozenOrderedDict.of({
            "for": resolved(
                rust_path("crate::Bounded"),
                FrozenOrderedDict.of({
                    "type": FrozenOrderedDict.of({"primitive": "u8"}),
                }),
                FrozenOrderedDict.of({
                    "const": FrozenOrderedDict.of({"expr": "MIN"}),
                }),
                FrozenOrderedDict.of({
                    "type": FrozenOrderedDict.of({"generic": "MAX"}),
                }),
                FrozenOrderedDict.of({"lifetime": "'a"}),
                FrozenOrderedDict.of({
                    "type": FrozenOrderedDict.of({
                        "borrowed_ref": FrozenOrderedDict.of({
                            "type": FrozenOrderedDict.of({
                                "slice": FrozenOrderedDict.of({
                                    "tuple": FrozenList(),
                                }),
                            }),
                        }),
                    }),
                }),
                FrozenOrderedDict.of({"infer": EMPTY_MAPPING}),
            ),
            "trait": None,
            "items": FrozenList((13, 14)),
            "is_synthetic": False,
            "blanket_impl": None,
        }),
        visibility="default",
    ),
    "13": entry_of("function", EMPTY_MAPPING, "get"),
    "14": entry_of("function", EMPTY_MAPPING, "hidden", visibility="crate"),
    "15": entry_of(
        "impl",
        FrozenOrderedDict.of({
            "for": resolved(rust_path("Wrap")),
            "trait": FrozenOrderedDict.of({"path": "Clone"}),
            "items": FrozenList((16,)),
        }),
    ),
    "16": entry_of("function", EMPTY_MAPPING, "clone", visibility="default"),
    "17": FrozenOrderedDict.of({
        **entry_of("function", EMPTY_MAPPING, "foreign"),
        "crate_id": 1,
    }),
    "18": FrozenOrderedDict.of({
        **entry_of("function", EMPTY_MAPPING, "std"),
        "span": FrozenOrderedDict.of({"filename": "/rustc/x"}),
    }),
    "19": entry_of("module", EMPTY_MAPPING, "inner"),
    "20": entry_of(
        "union",
        FrozenOrderedDict.of({"fields": FrozenList((21,))}),
        "Bits",
    ),
    "21": entry_of("struct_field", EMPTY_MAPPING, "raw"),
})


def test_public_items_lists_each_public_item_and_its_owner() -> None:
    document = ok(
        decode_public(
            dumps(
                FrozenOrderedDict.of({
                    "index": FrozenOrderedDict.of({**RUSTDOC})
                }),
                default=dict,
            ),
        ),
    )
    found = FrozenOrderedSet(
        (listed.owner, listed.name, type(listed))
        for listed in public_items(document.index)
    )
    assert found == FrozenOrderedSet([
        ("", "free", OrdinaryItem),
        ("", "Point", OrdinaryItem),
        ("Point", "x", OrdinaryItem),
        ("", "Wrap", OrdinaryItem),
        ("Wrap", "0", TupleField),
        ("", "Mode", OrdinaryItem),
        ("Mode", "On", OrdinaryItem),
        ("", "Speak", OrdinaryItem),
        ("Speak", "speak", TraitItem),
        ("Bounded<u8, MIN, MAX, 'a, &[?], ?>", "get", OrdinaryItem),
        ("", "Bits", OrdinaryItem),
        ("Bits", "raw", OrdinaryItem),
    ])
