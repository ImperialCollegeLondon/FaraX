import pytest
from django.core.exceptions import ValidationError

from main.validate import (
    check_candidate_records,
    parse_image,
    validate_record,
    validate_workflow_image,
)

VALID_DIGEST = "a" * 64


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


GOOD_FILE = ("good.json", b'[{"name": "A"}, {"name": "B"}]')


@pytest.mark.parametrize(
    "files,bad_file",
    [
        ([("bad.json", b'{"name": ""}'), GOOD_FILE], "bad.json"),
        (
            [GOOD_FILE, ("bad.jsonl", b'{"name": "C"}\n{"name": ""}\n{"name": "D"}')],
            "bad.jsonl",
        ),
        (
            [GOOD_FILE, ("bad.json", b'[{"name": "C"}, {"name": ""}]'), GOOD_FILE],
            "bad.json",
        ),
    ],
)
def test_check_candidate_records_rejects_good_and_bad_files_together(
    simple_jsonschema, files, bad_file
):
    """One invalid candidate Record rejects the whole set, however many are valid."""
    with pytest.raises(ValidationError) as info:
        check_candidate_records(simple_jsonschema, files)

    assert info.value.messages == [f"{bad_file}: At $.name: '' should be non-empty"]


@pytest.mark.parametrize(
    "image",
    [
        f"ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:v1.2.3-rc1@sha256:{VALID_DIGEST}",
        f"registry.example.com:5000/org/sub/workflow:1.0@sha256:{VALID_DIGEST}",
        f"localhost:5000/my-workflow@sha256:{VALID_DIGEST}",
        f"some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"alpine:3.20@sha256:{VALID_DIGEST}",
        f"ghcr.io/org/my_workflow.v1@sha256:{'0123456789abcdef' * 4}",
    ],
)
def test_validate_workflow_image_accepts_digest_references(image):
    """Valid digest-pinned container image references are accepted."""
    validate_workflow_image(image)


@pytest.mark.parametrize(
    "image",
    [
        "",
        "   ",
        "ghcr.io/some-org/some-workflow",
        "ghcr.io/some-org/some-workflow:latest",
        "ghcr.io/some-org/some-workflow:v1.0",
        f"ghcr.io/some-org/some-workflow:@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:.v1@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:{'a' * 129}@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow@sha256:{'a' * 63}",
        f"ghcr.io/some-org/some-workflow@sha256:{'a' * 65}",
        f"ghcr.io/some-org/some-workflow@sha256:{'A' * 64}",
        f"ghcr.io/some-org/some-workflow@sha256:{'g' * 64}",
        f"ghcr.io/some-org/some-workflow@sha512:{'a' * 128}",
        f"@sha256:{VALID_DIGEST}",
        f"ghcr.io/Some-Org/workflow@sha256:{VALID_DIGEST}",
        f" ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST} ",
        f"ghcr.io/some-org/some workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io//some-workflow@sha256:{VALID_DIGEST}",
    ],
)
def test_validate_workflow_image_rejects_invalid_references(image):
    """Non-digest, tagged, or malformed image references are rejected."""
    with pytest.raises(ValidationError) as excinfo:
        validate_workflow_image(image)

    assert excinfo.value.code == "invalid_image"
    assert "sha256" in excinfo.value.messages[0]


@pytest.mark.parametrize(
    ("image", "repository"),
    [
        ("ghcr.io/some-org/some-workflow", "ghcr.io/some-org/some-workflow"),
        ("ghcr.io/some-org/some-workflow:v1", "ghcr.io/some-org/some-workflow"),
        ("localhost:5000/wf", "localhost:5000/wf"),
        ("localhost:5000/org/wf:v1", "localhost:5000/org/wf"),
        ("alpine:3.20", "alpine"),
    ],
    ids=["no-tag", "tag", "registry-port", "registry-port-and-tag", "no-registry"],
)
def test_parse_image(image, repository):
    """The tag is dropped, but the colon of a registry port is kept."""
    digest = f"sha256:{VALID_DIGEST}"

    assert parse_image(f"{image}@{digest}") == (repository, digest)


def test_parse_image_rejects_invalid_reference():
    """A reference that isn't pinned by digest raises a ValueError."""
    with pytest.raises(ValueError, match="not an image reference pinned by digest"):
        parse_image("ghcr.io/some-org/some-workflow:latest")
