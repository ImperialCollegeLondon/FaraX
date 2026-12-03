"""Forms module for the main app."""

import json

from django import forms
from django.conf import settings
from jsonschema import Draft202012Validator, SchemaError
from referencing.jsonschema import DRAFT202012

from .models import RegisteredSchema

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
"""The `$schema` URI of JSON Schema Draft 2020-12, the only supported draft."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object, rejecting keys that appear more than once."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise forms.ValidationError(
                "The file repeats the key %(key)s within one object.",
                params={"key": json.dumps(key)},
                code="duplicate_key",
            )
        result[key] = value
    return result


def _reject_constant(name: str) -> float:
    """Reject `NaN`, `Infinity` and `-Infinity`, which are not standard JSON."""
    raise forms.ValidationError(
        "The file contains %(name)s, which is not a valid JSON number.",
        params={"name": name},
        code="non_standard_number",
    )


def _uses_reference(schema: object) -> bool:
    """Whether a schema or any of its subschemas uses `$ref` or `$dynamicRef`."""
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema or "$dynamicRef" in schema:
        return True
    return any(_uses_reference(sub) for sub in DRAFT202012.subresources_of(schema))


class RegisteredSchemaAddForm(forms.ModelForm[RegisteredSchema]):
    """Form to register a schema by naming it and uploading a JSON file."""

    file = forms.FileField(label="Schema file", help_text="A UTF-8 encoded JSON file.")

    assumed_draft = False
    """Whether the upload had no `$schema`, so Draft 2020-12 was assumed."""

    class Meta:
        """Form options."""

        model = RegisteredSchema
        fields = ("name",)

    def clean_file(self) -> object:
        """Parse the uploaded file and check it is a Draft 2020-12 JSON Schema."""
        uploaded = self.cleaned_data["file"]
        if uploaded.size > settings.SCHEMA_UPLOAD_MAX_BYTES:
            raise forms.ValidationError(
                "The file is too large: %(size)s bytes. The maximum is %(max)s bytes.",
                params={
                    "size": f"{uploaded.size:,}",
                    "max": f"{settings.SCHEMA_UPLOAD_MAX_BYTES:,}",
                },
                code="too_large",
            )
        try:
            definition = json.loads(
                uploaded.read().decode("utf-8-sig"),
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
            )
        except ValueError as error:  # includes UnicodeDecodeError
            raise forms.ValidationError(
                "The file is not valid JSON: %(error)s",
                params={"error": error},
                code="invalid_json",
            ) from error
        if definition is None:
            raise forms.ValidationError(
                "The file must contain a JSON Schema, not null.", code="null_schema"
            )
        if isinstance(definition, dict) and "$schema" in definition:
            if definition["$schema"] != DRAFT_2020_12:
                raise forms.ValidationError(
                    "The schema declares $schema %(declared)s, but only Draft 2020-12 "
                    "(%(supported)s) is supported.",
                    params={
                        "declared": json.dumps(definition["$schema"]),
                        "supported": DRAFT_2020_12,
                    },
                    code="unsupported_draft",
                )
        else:
            self.assumed_draft = True
        try:
            Draft202012Validator.check_schema(definition)
        except SchemaError as error:
            raise forms.ValidationError(
                "The file is not a valid Draft 2020-12 JSON Schema. "
                "At %(path)s: %(message)s",
                params={"path": error.json_path, "message": error.message},
                code="invalid_schema",
            ) from error
        if _uses_reference(definition):
            raise forms.ValidationError(
                "The schema uses $ref or $dynamicRef. References are not allowed.",
                code="reference_not_allowed",
            )
        self.cleaned_data["definition"] = definition
        return uploaded

    def save(self, commit: bool = True) -> RegisteredSchema:
        """Store the parsed JSON as the schema definition."""
        self.instance.definition = self.cleaned_data["definition"]
        return super().save(commit=commit)
