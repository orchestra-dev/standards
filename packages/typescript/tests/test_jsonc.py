import pytest
from standards_testkit.helpers import decode_json
from std.codec import as_type, json
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from standards_typescript.rules.jsonc import json_source


def test_jsonc_preserves_comment_markers_and_commas_in_strings() -> None:
    source = r"""{
        // compiler paths
        "paths": [["a,]", "https://a/b/*x*/", "quoted\"://",], /* end */],
    }"""
    assert decode_json(
        json_source(source),
        schema=dict[str, list[list[str]]],
    ) == FrozenOrderedDict.of({
        "paths": [["a,]", "https://a/b/*x*/", 'quoted"://']],
    })


def test_jsonc_keeps_non_json_number_literals_inside_strings() -> None:
    assert decode_json(
        json_source(r'/* NaN */["NaN \"Infinity\"", "-Infinity"]'),
        schema=list[str],
    ) == ['NaN "Infinity"', "-Infinity"]


@pytest.mark.parametrize(
    "source",
    FrozenList((
        "[,]",
        "[1,,]",
        "[1/* unfinished]",
        "[1/**/2]",
        "[false,]",
        "[/* limit */ NaN,]",
        "[-Infinity,]",
    )),
)
def test_invalid_jsonc_or_wrong_value_type_fails(source: str) -> None:
    found = json.decode(json_source(source)) >> as_type[list[int]]
    assert isinstance(found, Err)
    assert found.error.message
