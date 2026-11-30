"""Validation module for the main app.

Only validation logic that is common across models and forms should be placed here.
"""

import jsonschema
from django.core.exceptions import ValidationError
from jsonschema.validators import Draft202012Validator


def validate_schema(instance: object, schema: dict[str, object]) -> None:
    """Validate a record against its schema."""
    try:
        Draft202012Validator(schema).validate(instance)
    except jsonschema.ValidationError as e:
        raise ValidationError(
            "The record does not conform to the schema. Field - %(field)s: %(error)s",
            params={"field": e.json_path, "error": e.message},
            code="invalid_record",
        ) from e
