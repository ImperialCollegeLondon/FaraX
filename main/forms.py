"""Forms module for the main app."""

import json
from collections.abc import Sequence

from django import forms
from django.conf import settings
from django.core.files.uploadedfile import UploadedFile

from .models import Record, RegisteredSchema, Submission
from .validate import validate_record, validate_registered_schema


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
    """Reject `NaN`, `Infinity` and `-Infinity`, which are not standard JSON.

    `json.loads` only calls this with one of those three strings.
    """
    raise forms.ValidationError(
        "The file contains %(name)s, which is not a valid JSON number.",
        params={"name": name},
        code="non_standard_number",
    )


def _validate_json_file(
    uploaded: UploadedFile[bytes], size_limit: int
) -> dict[str, object]:
    """Parse the uploaded file as JSON and return the parsed value."""
    # Whilst it's possible to create an UploadedFile without a size attribute, Django's
    # file upload machinery always sets it. So if it's missing, something is wrong with
    # the test or the framework.
    assert uploaded.size is not None, (
        "Uploaded file has no size attribute, this should not happen."
    )

    if uploaded.size > size_limit:
        raise forms.ValidationError(
            "The file is too large: %(size)s bytes. The maximum is %(max)s bytes.",
            params={
                "size": f"{uploaded.size:,}",
                "max": f"{size_limit:,}",
            },
            code="too_large",
        )
    try:
        data = json.loads(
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
    if data is None:
        raise forms.ValidationError("JSON data must be non-null.", code="null_json")
    return data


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
        definition = _validate_json_file(uploaded, settings.SCHEMA_UPLOAD_MAX_BYTES)

        validate_registered_schema(definition)
        self.assumed_draft = not (
            isinstance(definition, dict) and "$schema" in definition
        )
        self.cleaned_data["definition"] = definition
        return uploaded

    def save(self, commit: bool = True) -> RegisteredSchema:
        """Store the parsed JSON as the schema definition."""
        self.instance.definition = self.cleaned_data["definition"]
        return super().save(commit=commit)


class RecordAddForm(forms.ModelForm[Record]):
    """Form to add a record by uploading a JSON file."""

    file = forms.FileField(label="Record file", help_text="A UTF-8 encoded JSON file.")

    class Meta:
        """Form options."""

        model = Record
        fields = ("schema", "file")

    def clean_file(self) -> object:
        """Parse the uploaded file as JSON and return the parsed value."""
        uploaded = self.cleaned_data["file"]
        data = _validate_json_file(uploaded, settings.RECORD_UPLOAD_MAX_BYTES)
        self.cleaned_data["data"] = data
        return uploaded

    def clean(self) -> dict[str, object] | None:
        """Validate the record against the schema."""
        cleaned_data = super().clean()
        if cleaned_data:
            schema = cleaned_data.get("schema")
            data = cleaned_data.get("data")
            if schema and data:
                validate_record(data, schema.definition)
        return cleaned_data

    def save(self, commit: bool = True) -> Record:
        """Store the parsed JSON as the record data."""
        self.instance.data = self.cleaned_data["data"]
        return super().save(commit=commit)


class MultipleFileInput(forms.ClearableFileInput):
    """A file input that lets the user choose several files."""

    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """A file field that converts uploaded file to a list of uploaded files."""

    widget = MultipleFileInput

    def clean(
        self,
        data: Sequence[UploadedFile[bytes]] | UploadedFile[bytes] | None,
        initial: object = None,
    ) -> list[UploadedFile[bytes]]:
        """Clean each uploaded file, requiring at least one."""
        items: Sequence[UploadedFile[bytes] | None]
        # the widget can return a list of files (empty if none were chosen),
        # a single file, or None.
        if isinstance(data, Sequence):
            # [None] makes the parent run its "required" check on an empty list.
            items = data or [None]
        else:
            items = [data]
        files = [super().clean(item, initial) for item in items]
        return [file for file in files if file]


class SubmissionAddForm(forms.ModelForm[Submission]):
    """Form to create a submission by choosing a schema and uploading files."""

    uploads = MultipleFileField(
        label="Files", help_text="One or more files, with different names."
    )

    class Meta:
        """Form options."""

        model = Submission
        fields = ("schema", "workflow")

    def clean_uploads(self) -> list[UploadedFile[bytes]]:
        """Refuse two files with the same name."""
        files: list[UploadedFile[bytes]] = self.cleaned_data["uploads"]
        names = [file.name or "" for file in files]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise forms.ValidationError(
                "Files in a submission must have different names. Repeated: "
                "%(names)s. Nothing was saved.",
                params={"names": ", ".join(map(str, duplicates))},
                code="duplicate_file_name",
            )
        return files
