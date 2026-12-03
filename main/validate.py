"""Validation module for the main app.

Only validation logic that is common across models and forms should be placed here.
"""

import json

import jsonschema
from django.core.exceptions import ValidationError
from jsonschema import Draft202012Validator, SchemaError
from referencing.jsonschema import DRAFT202012


def validate_record(instance: object, schema: dict[str, object]) -> None:
    """Validate a record against its schema."""
    try:
        Draft202012Validator(schema).validate(instance)
    except jsonschema.ValidationError as e:
        raise ValidationError(
            "The record does not conform to the schema. Field - %(field)s: %(error)s",
            params={"field": e.json_path, "error": e.message},
            code="invalid_record",
        ) from e


DRAFT_2020_12_URI = "https://json-schema.org/draft/2020-12/schema"
"""The `$schema` URI of JSON Schema Draft 2020-12, the only supported draft."""


def validate_registered_schema(definition: bool | dict[str, object]) -> None:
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
        Draft202012Validator.check_schema(definition)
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
    """Whether a schema or any of its subschemas uses `$ref` or `$dynamicRef`."""
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema or "$dynamicRef" in schema:
        return True
    return any(_uses_reference(sub) for sub in DRAFT202012.subresources_of(schema))
