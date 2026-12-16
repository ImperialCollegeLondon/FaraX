"""Tests for the Workflow model."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError

from main.models import RegisteredSchema, Workflow

VALID_IMAGE = f"ghcr.io/some-org/some-workflow@sha256:{'a' * 64}"
OTHER_IMAGE = f"ghcr.io/some-org/other-workflow@sha256:{'b' * 64}"


def test_create_multiple_workflows_for_same_schema(simple_schema):
    """A RegisteredSchema can have multiple Workflows with unique names."""
    first = Workflow.objects.create(
        name="Workflow A", image=VALID_IMAGE, schema=simple_schema
    )
    second = Workflow.objects.create(
        name="Workflow B", image=OTHER_IMAGE, schema=simple_schema
    )

    assert str(first) == "Workflow A"
    assert first.schema == simple_schema
    assert second.schema == simple_schema
    assert Workflow.objects.count() == 2


def test_duplicate_name_rejected(simple_schema):
    """Workflow names must be unique."""
    Workflow.objects.create(name="Workflow A", image=VALID_IMAGE, schema=simple_schema)

    with pytest.raises(IntegrityError):
        Workflow.objects.create(
            name="Workflow A", image=OTHER_IMAGE, schema=simple_schema
        )


def test_save_refuses_invalid_image(simple_schema):
    """Saving a Workflow without the admin form still validates the image digest."""
    with pytest.raises(ValidationError) as excinfo:
        Workflow(
            name="Bad",
            image="ghcr.io/some-org/some-workflow:latest",
            schema=simple_schema,
        ).save()

    assert excinfo.value.code == "invalid_image"
    assert not Workflow.objects.exists()


def test_save_refuses_changed_image(simple_schema):
    """Changing a registered Workflow's image is refused and writes nothing."""
    workflow = Workflow.objects.create(
        name="Workflow A", image=VALID_IMAGE, schema=simple_schema
    )
    workflow.name = "Renamed"
    workflow.image = OTHER_IMAGE

    with pytest.raises(ValidationError) as excinfo:
        workflow.save()

    assert excinfo.value.code == "immutable"
    stored = Workflow.objects.get()
    assert stored.name == "Workflow A"
    assert stored.image == VALID_IMAGE


def test_save_refuses_changed_schema(simple_schema):
    """Changing a registered Workflow's schema is refused and writes nothing."""
    other_schema = RegisteredSchema.objects.create(name="Other", definition={})
    workflow = Workflow.objects.create(
        name="Workflow A", image=VALID_IMAGE, schema=simple_schema
    )
    workflow.name = "Renamed"
    workflow.schema = other_schema

    with pytest.raises(ValidationError) as excinfo:
        workflow.save()

    assert excinfo.value.code == "immutable"
    stored = Workflow.objects.get()
    assert stored.name == "Workflow A"
    assert stored.schema == simple_schema


def test_save_allows_name_change(simple_schema):
    """A name-only change saves and leaves image and schema unchanged."""
    workflow = Workflow.objects.create(
        name="Workflow A", image=VALID_IMAGE, schema=simple_schema
    )
    workflow.name = "Workflow Renamed"
    workflow.save()

    stored = Workflow.objects.get()
    assert stored.name == "Workflow Renamed"
    assert stored.image == VALID_IMAGE
    assert stored.schema == simple_schema


def test_save_refuses_new_instance_over_existing_pk(simple_schema):
    """A fresh instance with an existing pk cannot overwrite image or schema."""
    other_schema = RegisteredSchema.objects.create(name="Other", definition={})
    original = Workflow.objects.create(
        name="Original", image=VALID_IMAGE, schema=simple_schema
    )

    with pytest.raises(ValidationError) as excinfo:
        Workflow(
            pk=original.pk,
            name="Replacement",
            image=OTHER_IMAGE,
            schema=other_schema,
        ).save()

    assert excinfo.value.code == "immutable"
    stored = Workflow.objects.get()
    assert stored.name == "Original"
    assert stored.image == VALID_IMAGE
    assert stored.schema == simple_schema


def test_schema_with_workflows_cannot_be_deleted(simple_schema):
    """A RegisteredSchema referenced by a Workflow is protected from deletion."""
    Workflow.objects.create(name="Workflow A", image=VALID_IMAGE, schema=simple_schema)

    with pytest.raises(ProtectedError):
        simple_schema.delete()

    assert RegisteredSchema.objects.filter(pk=simple_schema.pk).exists()
