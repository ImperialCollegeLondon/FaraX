"""Forms module for the main app."""

from collections.abc import Sequence

from django import forms
from django.conf import settings
from django.core.files.uploadedfile import UploadedFile

from .models import Record, RegisteredSchema, Submission, Workflow
from .validate import parse_json, validate_record, validate_registered_schema


def _validate_json_file(uploaded: UploadedFile[bytes], size_limit: int) -> object:
    """Parse an uploaded file as JSON, after checking its size.

    Args:
        uploaded: The uploaded file.
        size_limit: The largest size allowed, in bytes.

    Returns:
        The parsed value, which is never `null`.

    Raises:
        ValidationError: If the file is too large, isn't valid JSON (see
            `main.validate.parse_json`) or holds `null`.
    """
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
    data = parse_json(uploaded.read())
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


class WorkflowChoiceField(forms.ModelChoiceField[Workflow]):
    """A choice of Workflow, with each option labelled with its schema."""

    def label_from_instance(self, obj: Workflow) -> str:
        """Return the Workflow name followed by its schema name.

        Args:
            obj: The Workflow to label.

        Returns:
            The label, in the form `name (schema name)`.
        """
        return f"{obj.name} ({obj.schema.name})"


class SubmissionAddForm(forms.ModelForm[Submission]):
    """Form to create a submission by choosing a schema and uploading files.

    The Workflow is optional. That it belongs to the chosen schema is checked by
    `Submission.clean`, so any error is shown on the workflow field.
    """

    workflow = WorkflowChoiceField(
        queryset=Workflow.objects.select_related("schema").order_by("name"),
        required=False,
        empty_label="No workflow",
        help_text="The Workflow to process this submission with, if any.",
    )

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
