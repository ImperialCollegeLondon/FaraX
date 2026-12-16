import pytest
from django.core.exceptions import ValidationError

from main.validate import check_candidate_records, validate_record


def test_validate_record_reports_every_problem(simple_jsonschema):
    """Each problem gets its own message, naming the field it is in."""
    instance = {"name": "", "density": "high"}

    with pytest.raises(ValidationError) as info:
        validate_record(instance, simple_jsonschema)

    assert sorted(info.value.messages) == [
        "At $.density: 'high' is not of type 'number'",
        "At $.name: '' should be non-empty",
    ]
    assert {error.code for error in info.value.error_list} == {"invalid_record"}


def test_validate_record_names_nested_fields():
    """Problems inside nested objects and lists give the full path to the field."""
    schema = {
        "properties": {
            "elements": {"items": {"properties": {"symbol": {"type": "string"}}}}
        }
    }
    instance = {"elements": [{"symbol": "Fe"}, {"symbol": 26}]}

    with pytest.raises(ValidationError) as info:
        validate_record(instance, schema)

    assert info.value.messages == [
        "At $.elements[1].symbol: 26 is not of type 'string'"
    ]


def test_check_candidate_records_accepts_valid_files(simple_jsonschema):
    """All candidate Records are returned in order, whatever the mix of files."""
    files = [
        ("one.json", b'{"name": "A"}'),
        ("many.JSON", b'[{"name": "B"}, {"name": "C"}]'),
        ("lines.jsonl", b'\xef\xbb\xbf{"name": "D"}\r\n\n{"name": "E"}\n'),
    ]

    records = check_candidate_records(simple_jsonschema, files)

    assert records == [{"name": n} for n in "ABCDE"]


@pytest.mark.parametrize(
    "files,message",
    [
        ([("data.csv", b'{"name": "A"}')], "data.csv: Only .json and .jsonl"),
        ([("data.json", b"{not json")], "data.json: The file is not valid JSON"),
        ([("data.jsonl", b'{"name": "A"}\n{oops')], "data.jsonl: The file is not"),
        ([("data.json", b'{"name": "A", "name": "B"}')], "data.json: The file repeats"),
        ([("data.json", b"3")], "data.json: A candidate Record must be a JSON object"),
        ([("data.json", b'[[{"name": "A"}]]')], "data.json: A candidate Record must"),
        ([("data.jsonl", b'[{"name": "A"}]')], "data.jsonl: A candidate Record must"),
        ([("data.jsonl", b'{"name": ""}')], "data.jsonl: At $.name: '' should be"),
        ([], "The files hold no candidate Records."),
        ([("empty.json", b"[]"), ("blank.jsonl", b"\n \n")], "The files hold no"),
    ],
)
def test_check_candidate_records_rejects_invalid_files(
    simple_jsonschema, files, message
):
    """Each rejection rule refuses the whole set of files, naming the problem."""
    with pytest.raises(ValidationError) as info:
        check_candidate_records(simple_jsonschema, files)

    assert info.value.messages[0].startswith(message)
