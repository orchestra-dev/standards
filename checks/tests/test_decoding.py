from std.collections import FrozenOrderedDict
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.runtime.decoder import decode_data, decode_env, decode_yaml


def message(record: Result[object, Malformed]) -> str:
    assert isinstance(record, Err)
    return record.error.message


def test_yaml_decodes_into_the_declared_type_or_reports_no_content() -> None:
    assert decode_yaml("id: rule\n", dict[str, str]) == Ok(
        FrozenOrderedDict.of({"id": "rule"}),
    )
    assert message(decode_yaml("id: [private\n", dict[str, str])) == (
        "Invalid YAML"
    )
    assert message(decode_yaml("id: 1\n", dict[str, str])) == (
        "Invalid data for dict: id: expected a valid string"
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
        "Invalid data for dict: a: expected a valid integer"
    )
    assert message(decode_data("{", dict[str, int])) == (
        "Invalid JSON for Mapping: invalid JSON: EOF while parsing an object"
        " at line 1 column 1"
    )


def test_an_env_file_decodes_its_name_and_value_lines() -> None:
    text = "# NODE=1\nNODE=26.13.1\nlower=1\nUV=0.13.8\n"
    assert decode_env(text, dict[str, str]) == Ok(
        FrozenOrderedDict.of({"NODE": "26.13.1", "UV": "0.13.8"}),
    )


def test_an_env_file_refusal_names_the_env_file() -> None:
    assert message(decode_env("UV=1\n", dict[str, int])) == (
        "Invalid JSON for dict: UV: expected a valid integer"
    )
