"""Database models for the main app."""

import json
from collections.abc import Iterable

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.base import ModelBase

from .validate import (
    validate_record,
    validate_registered_schema,
    validate_workflow_image,
)


class User(AbstractUser):
    """A user of FaraX.

    This has no fields beyond Django's built-in user. It is in place from the first
    migration so that it can be extended later without a difficult migration.
    """


class RegisteredSchema(models.Model):
    """A schema registered by an administrator for use elsewhere in FaraX.

    Only the parsed JSON definition is stored, not the uploaded file. Names are
    unique and case-sensitive, so `Co` and `CO` can both be registered.

    The definition cannot change once registered; only the name can be corrected.
    Bulk updates and direct SQL are not checked.
    """

    name = models.CharField(max_length=255, unique=True)
    definition = models.JSONField()

    def __str__(self) -> str:
        """Return the display name."""
        return self.name

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        """Save the registration, refusing an invalid or changed definition.

        A new registration's definition is checked with
        `main.validate.validate_registered_schema`. Definitions are compared as
        canonical JSON, so `1`, `1.0` and `true` count as different. Updates never
        write the definition column. After an insert the definition is reloaded so it
        matches what the database stored.

        Args:
            force_insert: If True, perform an SQL INSERT.
            force_update: If True, perform an SQL UPDATE.
            using: The database alias to use.
            update_fields: The fields to update, or None for all fields.

        Raises:
            ValidationError: If a new definition is invalid, or the definition
                differs from the stored one.
        """
        if self._state.adding:
            validate_registered_schema(self.definition)
        stored: object = None
        if self.pk is not None:
            try:
                stored = (
                    RegisteredSchema.objects.using(using or self._state.db)
                    .get(pk=self.pk)
                    .definition
                )
            except RegisteredSchema.DoesNotExist:
                pass
            else:
                if _canonical(stored) != _canonical(self.definition):
                    raise ValidationError(
                        "A registered definition cannot be changed. Register a new "
                        "schema instead.",
                        code="immutable",
                    )
                allowed = {
                    field.name
                    for field in self._meta.concrete_fields
                    if not field.primary_key and field.name != "definition"
                }
                update_fields = (
                    allowed
                    if update_fields is None
                    else allowed.intersection(update_fields)
                )
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )
        if not stored:
            # The database may normalise the JSON, e.g. 1e20 to an integer.
            self.refresh_from_db(fields=["definition"], using=using)


def _canonical(value: object) -> str:
    """Return JSON text that is equal only for identical JSON values."""
    return json.dumps(value, sort_keys=True)


class Record(models.Model):
    """A record of a schema-validated data object."""

    schema = models.ForeignKey(
        RegisteredSchema,
        on_delete=models.PROTECT,
        help_text="The schema that this record conforms to.",
    )
    data = models.JSONField()

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        """Validate the record against the schema before saving."""
        validate_record(self.data, self.schema.definition)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self) -> str:
        """Return a string representation of the record."""
        return f"Record pk={self.pk} of schema={self.schema.name}"


class Workflow(models.Model):
    """A containerised workflow registered to produce Records for a schema.

    The container image must be pinned by its sha256 digest. Once registered,
    the image and schema cannot be changed; only the name can be corrected.
    Bulk updates and direct SQL are not checked.
    """

    name = models.CharField(max_length=255, unique=True)
    image = models.CharField(
        max_length=512,
        validators=[validate_workflow_image],
        help_text=(
            "Container image pinned by digest, e.g. "
            "ghcr.io/org/workflow@sha256:<64 hex characters>."
        ),
    )
    schema = models.ForeignKey(
        RegisteredSchema,
        on_delete=models.PROTECT,
        help_text="The Registered Schema whose Records this Workflow produces.",
    )

    def __str__(self) -> str:
        """Return the display name."""
        return self.name

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        """Save the workflow, refusing an invalid image or changed image/schema.

        A new workflow's image reference is checked with
        `main.validate.validate_workflow_image`. Updates never write the image or
        schema columns.

        Args:
            force_insert: If True, perform an SQL INSERT.
            force_update: If True, perform an SQL UPDATE.
            using: The database alias to use.
            update_fields: The fields to update, or None for all fields.

        Raises:
            ValidationError: If a new image reference is invalid, or the image or
                schema differs from the stored one.
        """
        if self._state.adding:
            validate_workflow_image(self.image)
        if self.pk is not None:
            try:
                stored = Workflow.objects.using(using or self._state.db).get(pk=self.pk)
            except Workflow.DoesNotExist:
                pass
            else:
                if stored.image != self.image or stored.schema_id != self.schema_id:
                    raise ValidationError(
                        "A registered workflow's image and schema cannot be changed. "
                        "Register a new workflow instead.",
                        code="immutable",
                    )
                allowed = {
                    field.name
                    for field in self._meta.concrete_fields
                    if not field.primary_key and field.name not in {"image", "schema"}
                }
                update_fields = (
                    allowed
                    if update_fields is None
                    else allowed.intersection(update_fields)
                )
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )
