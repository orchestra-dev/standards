from std.collections import FrozenOrderedDict
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.runtime.decoder import decode_data, decode_yaml


def message(record: Result[object, Malformed]) -> str:
    assert isinstance(record, Err)
    return record.error.message


def test_yaml_decodes_into_the_declared_type_or_reports_no_content() -> None:
    assert decode_yaml("id: rule\n", dict[str, str]) == Ok(
        FrozenOrderedDict.of({"id": "rule"}),
    )
    assert message(decode_yaml("id: [private\n", dict[str, str])) == (
        "Invalid YAML at line 2, column 1, expected ',' or ']', but got '<stream end>'"
    )
    assert message(decode_yaml("id: 1\n", dict[str, str])) == (
        "Invalid YAML for dict: id: expected a valid string"
    )


def test_yaml_reads_only_core_schema_words_as_booleans() -> None:
    assert decode_yaml(
        "answer: yes\nswitch: on\nflag: true\nnone: False\n",
        dict[str, str | bool],
    ) == Ok(
        FrozenOrderedDict.of({
            "answer": "yes",
            "switch": "on",
            "flag": True,
            "none": False,
        }),
    )


def test_data_validates_a_json_value_as_parsed_data() -> None:
    assert decode_data('{"a": 1}', dict[str, int]) == Ok(
        FrozenOrderedDict.of({"a": 1}),
    )
    assert message(decode_data('{"a": "1"}', dict[str, int])) == (
        "Invalid JSON for dict: a: expected a valid integer"
    )
    assert message(decode_data("{", dict[str, int])) == (
        "Invalid JSON for Value: invalid JSON: Expecting property name enclosed"
        " in double quotes: line 1 column 2 (char 1)"
    )
