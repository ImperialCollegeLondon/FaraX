"""Validation module for the main app.

Only validation logic that is common to several parts of the app, such as models,
forms and the processing of Submissions, should be placed here.
"""

import json
import re
from collections.abc import Iterable
from pathlib import PurePath
from typing import cast

from django.core.exceptions import ValidationError
from jsonschema import Draft202012Validator, SchemaError
from referencing.jsonschema import DRAFT202012, Schema

_REGISTRY_LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?"
_REGISTRY = (
    rf"(?:(?:{_REGISTRY_LABEL}(?:\.{_REGISTRY_LABEL})+|localhost)(?::[0-9]+)?"
    rf"|{_REGISTRY_LABEL}:[0-9]+)"
)
_REPO_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|[-]+)[a-z0-9]+)*"
_TAG = r"[a-zA-Z0-9_][a-zA-Z0-9._-]{0,127}"
_DIGEST_IMAGE_RE = re.compile(
    rf"\A(?P<repository>(?:{_REGISTRY}/)?{_REPO_COMPONENT}(?:/{_REPO_COMPONENT})*)"
    rf"(?::{_TAG})?@(?P<digest>sha256:[0-9a-f]{{64}})\Z"
)


def parse_image(image: str) -> tuple[str, str]:
    """Split a digest-pinned image reference into its repository and digest.

    Any tag is dropped, as the digest alone identifies the image.

    Args:
        image: The image reference, e.g.
            `ghcr.io/org/workflow:v1@sha256:<64 lowercase hex digits>`.

    Returns:
        The repository, including any registry, and the digest, such as
        `sha256:<64 lowercase hex digits>`.

    Raises:
        ValueError: If the reference is not a valid digest-pinned image reference.

    Example:
        >>> digest = "sha256:" + "a" * 64
        >>> parse_image(f"ghcr.io/org/wf:v1@{digest}") == ("ghcr.io/org/wf", digest)
        True
        >>> parse_image(f"localhost:5000/org/wf@{digest}")[0]
        'localhost:5000/org/wf'
    """
    match = _DIGEST_IMAGE_RE.fullmatch(image)
    if match is None:
        raise ValueError(f"{image!r} is not an image reference pinned by digest.")
    return match["repository"], match["digest"]


def validate_workflow_image(image: str) -> None:
    """Check that a Workflow image reference is pinned by a sha256 digest.

    Only digest-pinned references are accepted, with an optional tag for
    readability, for example
    `ghcr.io/some-org/some-workflow@sha256:<64 lowercase hex digits>` or
    `ghcr.io/some-org/some-workflow:v1@sha256:<64 lowercase hex digits>`.

    Args:
        image: The container image reference to validate.

    Raises:
        ValidationError: If the reference is not a valid digest-pinned image
            reference.
    """
    try:
        parse_image(image)
    except ValueError:
        raise ValidationError(
            "Image reference must be pinned by a sha256 digest, for example "
            "ghcr.io/org/workflow@sha256:<64 hex characters>.",
            code="invalid_image",
        ) from None


def validate_record(instance: object, schema: bool | dict[str, object]) -> None:
    """Validate a record against its schema, reporting every problem.

    Args:
        instance: The parsed JSON of the record.
        schema: The definition of the schema the record should conform to.

    Raises:
        ValidationError: If the record does not conform to the schema, with one
            message, of code `invalid_record`, per problem. Each message starts with
            the path to the field with the problem, such as `$.elements[0].symbol`,
            where `$` is the whole record.

    Example:
        >>> schema = {
        ...     "properties": {"name": {"type": "string"}},
        ...     "required": ["density"],
        ... }
        >>> try:
        ...     validate_record({"name": 1}, schema)
        ... except ValidationError as error:
        ...     for message in error.messages:
        ...         print(message)
        At $.name: 1 is not of type 'string'
        At $: 'density' is a required property
    """
    errors = [
        ValidationError(
            "At %(path)s: %(message)s",
            params={"path": error.json_path, "message": error.message},
            code="invalid_record",
        )
        for error in Draft202012Validator(schema).iter_errors(instance)
    ]
    if errors:
        raise ValidationError(errors)


def check_candidate_records(
    schema: bool | dict[str, object], files: Iterable[tuple[str, bytes]]
) -> list[dict[str, object]]:
    r"""Read the candidate Records in some files and check them against a schema.

    `.jsonl` files hold one candidate Record per line, and blank lines are skipped.
    `.json` files hold one candidate Record or a list of them. Extensions are not
    case-sensitive. Nothing is saved.

    Args:
        schema: The definition of the Registered Schema.
        files: The name and content of each file.

    Returns:
        Every candidate Record, in the order they appear in the files.

    Raises:
        ValidationError: If a file isn't `.json` or `.jsonl`, isn't valid JSON, or
            holds a candidate Record that isn't a JSON object or doesn't match the
            schema, or if there are no candidate Records at all. The message starts
            with the name of the file with the problem.

    Example:
        >>> files = [
        ...     ("one.json", b'{"name": "A"}'),
        ...     ("many.jsonl", b'{"name": "B"}\n{"name": "C"}\n'),
        ... ]
        >>> check_candidate_records({"required": ["name"]}, files)
        [{'name': 'A'}, {'name': 'B'}, {'name': 'C'}]
    """
    records = []
    for name, content in files:
        try:
            for candidate in _read_candidates(name, content):
                if not isinstance(candidate, dict):
                    raise ValidationError(
                        "A candidate Record must be a JSON object.",
                        code="not_an_object",
                    )
                validate_record(candidate, schema)
                records.append(candidate)
        except ValidationError as error:
            raise ValidationError(f"{name}: {' '.join(error.messages)}") from error
    if not records:
        raise ValidationError(
            "The files hold no candidate Records.", code="no_candidate_records"
        )
    return records


def _read_candidates(name: str, content: bytes) -> list[object]:
    """Read the candidate Records in one file, without checking them.

    Args:
        name: The name of the file. Its extension says how to read it.
        content: The content of the file.

    Returns:
        The parsed candidate Records, in the order they appear in the file.

    Raises:
        ValidationError: If the file isn't `.json` or `.jsonl`, or isn't valid JSON.
    """
    extension = PurePath(name).suffix.lower()
    if extension == ".jsonl":
        return [parse_json(line) for line in content.split(b"\n") if line.strip()]
    if extension == ".json":
        data = parse_json(content)
        return data if isinstance(data, list) else [data]
    raise ValidationError(
        "Only .json and .jsonl files can be read.", code="unsupported_file"
    )


def parse_json(content: bytes) -> object:
    """Parse JSON strictly, the same way for every file FaraX reads.

    The content is decoded as UTF-8, ignoring a leading byte order mark. Keys
    repeated within one object and the non-standard numbers `NaN`, `Infinity` and
    `-Infinity` are refused.

    Args:
        content: The raw bytes of a file holding JSON.

    Returns:
        The parsed value.

    Raises:
        ValidationError: With code `invalid_json`, `duplicate_key` or
            `non_standard_number`.

    Example:
        >>> parse_json(b'{"name": "Sample", "density": 1.23}')
        {'name': 'Sample', 'density': 1.23}
    """
    try:
        return json.loads(
            content.decode("utf-8-sig"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ValueError as error:  # includes UnicodeDecodeError
        raise ValidationError(
            "The file is not valid JSON: %(error)s",
            params={"error": error},
            code="invalid_json",
        ) from error


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object, rejecting keys that appear more than once.

    Args:
        pairs: The keys and values of the object, in the order they appear.

    Returns:
        The object.

    Raises:
        ValidationError: With code `duplicate_key`, if a key appears more than once.
    """
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError(
                "The file repeats the key %(key)s within one object.",
                params={"key": json.dumps(key)},
                code="duplicate_key",
            )
        result[key] = value
    return result


def _reject_constant(name: str) -> float:
    """Reject `NaN`, `Infinity` and `-Infinity`, which are not standard JSON.

    Args:
        name: The constant found. `json.loads` only calls this with one of those
            three strings.

    Returns:
        Nothing, as it always raises. The return type is the one `json.loads`
        expects.

    Raises:
        ValidationError: Always, with code `non_standard_number`.
    """
    raise ValidationError(
        "The file contains %(name)s, which is not a valid JSON number.",
        params={"name": name},
        code="non_standard_number",
    )


DRAFT_2020_12_URI = "https://json-schema.org/draft/2020-12/schema"
"""The `$schema` URI of JSON Schema Draft 2020-12, the only supported draft."""


def validate_registered_schema(definition: object) -> None:
    """Check a definition is a Draft 2020-12 JSON Schema that uses no references.

    Args:
        definition: The parsed JSON of the schema.

    Raises:
        ValidationError: If a `$schema` other than Draft 2020-12 is declared, the
            definition is not a valid schema, or it uses `$ref` or `$dynamicRef`.
    """
    if (
        isinstance(definition, dict)
        and definition.get("$schema", DRAFT_2020_12_URI) != DRAFT_2020_12_URI
    ):
        raise ValidationError(
            "The schema declares $schema %(declared)s, but only Draft 2020-12 "
            "(%(supported)s) is supported.",
            params={
                "declared": json.dumps(definition["$schema"]),
                "supported": DRAFT_2020_12_URI,
            },
            code="unsupported_draft",
        )
    try:
        # Any JSON value can be checked: anything but an object or boolean fails.
        Draft202012Validator.check_schema(cast(Schema, definition))
    except SchemaError as error:
        raise ValidationError(
            "The schema is not a valid Draft 2020-12 JSON Schema. "
            "At %(path)s: %(message)s",
            params={"path": error.json_path, "message": error.message},
            code="invalid_schema",
        ) from error
    if _uses_reference(definition):
        raise ValidationError(
            "The schema uses $ref or $dynamicRef. References are not allowed.",
            code="reference_not_allowed",
        )


def _uses_reference(schema: object) -> bool:
    """Check whether a schema or any of its subschemas uses `$ref` or `$dynamicRef`.

    Args:
        schema: The schema, or any part of it.

    Returns:
        Whether a reference is used.
    """
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema or "$dynamicRef" in schema:
        return True
    return any(_uses_reference(sub) for sub in DRAFT202012.subresources_of(schema))
