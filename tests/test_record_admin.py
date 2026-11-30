"""Tests for registering records through Django Admin."""

import json
from http import HTTPStatus

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from main.models import Record, RegisteredSchema

DATA = {"name": "Sample"}


def upload(schema: RegisteredSchema, data=DATA):
    """Build add-form data for a record upload."""
    return {
        "schema": schema.pk,
        "file": SimpleUploadedFile("r.json", json.dumps(data).encode("utf-8")),
    }


def test_upload(superuser_client, simple_schema):
    """A valid upload creates a record whose data round-trips."""
    response = superuser_client.post(
        reverse("admin:main_record_add"), upload(simple_schema, DATA)
    )

    assert response.status_code == HTTPStatus.FOUND
    record = Record.objects.get()
    assert record.schema == simple_schema
    assert record.data == DATA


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
