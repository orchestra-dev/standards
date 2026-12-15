from json import dumps
from pathlib import PurePosixPath

import pytest
from checks.base.schema import EMPTY_MAPPING, Records, Wanted
from standards_testkit.helpers import ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok
lazy from checks.base.collections import ReadableMapping

from standards_rust.languages.payloads import decode_public
from standards_rust.rules.public_items import (
    PublicItem,
    UnreadDocument,
    public_items,
    read_public,
)
from standards_rust.rules.rustdoc import RUSTDOC_ENVELOPE, RustdocEnvelope


def entry(
    kind: str,
    details: object,
    name: str | None = None,
    **extra: object,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "crate_id": 0,
        "name": name,
        "span": FrozenOrderedDict.of({
            "filename": "src/lib.rs",
            "begin": FrozenList((3, 1)),
            "end": FrozenList((5, 2)),
        }),
        "visibility": "public",
        "inner": FrozenOrderedDict.of({kind: details}),
        **extra,
    })


def listed(index: ReadableMapping[str, object]) -> FrozenList[PublicItem]:
    document = ok(
        decode_public(
            dumps(
                FrozenOrderedDict.of({
                    "index": FrozenOrderedDict.of({**index})
                }),
                default=dict,
            ),
        ),
    )
    return FrozenList(public_items(document.index))


@pytest.mark.parametrize(
    "span",
    FrozenList((
        None,
        FrozenOrderedDict.of({
            "filename": "/rustc/src/lib.rs",
            "begin": FrozenList((3, 1)),
        }),
        FrozenOrderedDict.of({"filename": "src/lib.rs", "begin": FrozenList()}),
    )),
)
def test_an_item_outside_the_crate_s_files_is_not_listed(span: object) -> None:
    assert (
        listed(
            FrozenOrderedDict.of({
                "1": entry("function", EMPTY_MAPPING, "f", span=span),
            }),
        )
        == ()
    )


def test_an_item_names_its_file_and_lines() -> None:
    assert listed(
        FrozenOrderedDict.of({"1": entry("function", EMPTY_MAPPING)}),
    ) == (
        PublicItem(name="", path=PurePosixPath("src/lib.rs"), begin=3, end=5),
    )


def test_members_are_listed_under_their_owner() -> None:
    slots = FrozenOrderedDict.of({
        "path": "crate::store::Slots",
        "args": FrozenOrderedDict.of({
            "angle_bracketed": FrozenOrderedDict.of({
                "args": FrozenList((
                    FrozenOrderedDict.of({
                        "type": FrozenOrderedDict.of({
                            "slice": FrozenOrderedDict.of({"primitive": "u8"}),
                        }),
                    }),
                )),
            }),
        }),
    })
    index = FrozenOrderedDict.of({
        "1": entry(
            "struct",
            FrozenOrderedDict.of({
                "kind": FrozenOrderedDict.of({
                    "plain": FrozenOrderedDict.of({"fields": FrozenList((2,))}),
                }),
            }),
        ),
        "2": entry("struct_field", EMPTY_MAPPING, "x"),
        "3": entry(
            "impl",
            FrozenOrderedDict.of({
                "for": FrozenOrderedDict.of({"resolved_path": slots}),
                "items": FrozenList((4,)),
            }),
            visibility="default",
        ),
        "4": entry("function", EMPTY_MAPPING, "get"),
        "5": entry(
            "impl",
            FrozenOrderedDict.of({
                "for": FrozenOrderedDict.of({
                    "resolved_path": FrozenOrderedDict.of({"path": "Plain"}),
                }),
                "items": FrozenList((6,)),
            }),
            visibility="default",
        ),
        "6": entry("function", EMPTY_MAPPING, "new"),
        "7": entry(
            "impl",
            FrozenOrderedDict.of({"for": None}),
            visibility="default",
        ),
    })
    assert [item.qualified for item in listed(index)] == [
        "",
        "x",
        "Slots<[u8]>::get",
        "Plain::new",
    ]


def test_read_public_names_an_unread_format() -> None:
    records: Records = FrozenOrderedDict.of({
        Wanted(schema=RUSTDOC_ENVELOPE, text="doc.json"): Ok(
            RustdocEnvelope(format_version=1),
        ),
    })
    assert read_public("doc.json", records=records) == Ok(
        UnreadDocument(version=1),
    )
