from json import dumps
from pathlib import PurePosixPath
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base.schema import EMPTY_MAPPING, Records, Wanted
from standards_testkit.helpers import ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Ok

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
) -> Mapping[str, object]:
    return FrozenOrderedDict({
        "crate_id": 0,
        "name": name,
        "span": FrozenOrderedDict({
            "filename": "src/lib.rs",
            "begin": FrozenList((3, 1)),
            "end": FrozenList((5, 2)),
        }),
        "visibility": "public",
        "inner": FrozenOrderedDict({kind: details}),
        **extra,
    })


def listed(index: Mapping[str, object]) -> Sequence[PublicItem]:
    document = ok(
        decode_public(
            dumps(
                FrozenOrderedDict({"index": FrozenOrderedDict({**index})}),
                default=dict,
            ),
        ),
    )
    return FrozenList(public_items(document.index))


@pytest.mark.parametrize(
    "span",
    FrozenList((
        None,
        FrozenOrderedDict({
            "filename": "/rustc/src/lib.rs",
            "begin": FrozenList((3, 1)),
        }),
        FrozenOrderedDict({"filename": "src/lib.rs", "begin": FrozenList()}),
    )),
)
def test_an_item_outside_the_crate_s_files_is_not_listed(span: object) -> None:
    assert (
        listed(
            FrozenOrderedDict({
                "1": entry("function", EMPTY_MAPPING, "f", span=span),
            }),
        )
        == ()
    )


def test_an_item_names_its_file_and_lines() -> None:
    assert listed(
        FrozenOrderedDict({"1": entry("function", EMPTY_MAPPING)}),
    ) == (
        PublicItem(name="", path=PurePosixPath("src/lib.rs"), begin=3, end=5),
    )


def test_members_are_listed_under_their_owner() -> None:
    slots = FrozenOrderedDict({
        "path": "crate::store::Slots",
        "args": FrozenOrderedDict({
            "angle_bracketed": FrozenOrderedDict({
                "args": FrozenList((
                    FrozenOrderedDict({
                        "type": FrozenOrderedDict({
                            "slice": FrozenOrderedDict({"primitive": "u8"}),
                        }),
                    }),
                )),
            }),
        }),
    })
    index = FrozenOrderedDict({
        "1": entry(
            "struct",
            FrozenOrderedDict({
                "kind": FrozenOrderedDict({
                    "plain": FrozenOrderedDict({"fields": FrozenList((2,))}),
                }),
            }),
        ),
        "2": entry("struct_field", EMPTY_MAPPING, "x"),
        "3": entry(
            "impl",
            FrozenOrderedDict({
                "for": FrozenOrderedDict({"resolved_path": slots}),
                "items": FrozenList((4,)),
            }),
            visibility="default",
        ),
        "4": entry("function", EMPTY_MAPPING, "get"),
        "5": entry(
            "impl",
            FrozenOrderedDict({
                "for": FrozenOrderedDict({
                    "resolved_path": FrozenOrderedDict({"path": "Plain"}),
                }),
                "items": FrozenList((6,)),
            }),
            visibility="default",
        ),
        "6": entry("function", EMPTY_MAPPING, "new"),
        "7": entry(
            "impl",
            FrozenOrderedDict({"for": None}),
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
    records: Records = FrozenOrderedDict({
        Wanted(schema=RUSTDOC_ENVELOPE, text="doc.json"): Ok(
            RustdocEnvelope(format_version=1),
        ),
    })
    assert read_public("doc.json", records=records) == Ok(
        UnreadDocument(version=1),
    )
