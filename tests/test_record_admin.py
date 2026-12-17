"""Tests for registering records through Django Admin."""

import json
from http import HTTPStatus

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from main.models import Record, RegisteredSchema, Submission

DATA = {"name": "Sample"}


def upload(schema: RegisteredSchema, data=DATA):
    """Build add-form data for a record upload."""
    return {
        "schema": schema.pk,
        "file": SimpleUploadedFile("r.json", json.dumps(data).encode("utf-8")),
    }


def test_upload(superuser_client, simple_schema):
    """A valid upload creates a record whose data round-trips without a submission."""
    response = superuser_client.post(
        reverse("admin:main_record_add"), upload(simple_schema, DATA)
    )

    assert response.status_code == HTTPStatus.FOUND
    record = Record.objects.get()
    assert record.schema == simple_schema
    assert record.submission is None
    assert record.data == DATA


def test_change_page_shows_submission_when_present(superuser_client, simple_schema):
    """A record's admin page shows a link to the submission that produced it."""
    submission = Submission.objects.create(schema=simple_schema)
    record = Record.objects.create(
        schema=simple_schema, submission=submission, data=DATA
    )

    response = superuser_client.get(
        reverse("admin:main_record_change", args=[record.pk])
    )

    assert response.status_code == HTTPStatus.OK
    content = response.content.decode()
    assert str(submission) in content
    assert reverse("admin:main_submission_change", args=[submission.pk]) in content


def test_change_page_works_without_submission(superuser_client, simple_schema):
    """A record added directly without a submission renders its admin page cleanly."""
    record = Record.objects.create(schema=simple_schema, data=DATA)

    response = superuser_client.get(
        reverse("admin:main_record_change", args=[record.pk])
    )

    assert response.status_code == HTTPStatus.OK
    assert "Submission:" in response.content.decode()


@pytest.mark.parametrize("key,value", [("name", ""), ("density", "not a number")])
def test_upload_invalid_record(superuser_client, simple_schema, key, value):
    """An invalid upload raises a ValidationError."""
    data = DATA | {key: value}
    response = superuser_client.post(
        reverse("admin:main_record_add"), upload(simple_schema, data)
    )

    assert response.status_code == HTTPStatus.OK
    error = response.context["adminform"].errors.as_data()["__all__"][0]
    assert error.code == "invalid_record"
