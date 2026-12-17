"""Database models for the main app."""

import json
from collections.abc import Callable, Iterable
from typing import ClassVar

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
        existed, update_fields = _enforce_immutable_fields(
            self,
            immutable_fields={"definition"},
            is_changed=lambda stored, current: (
                _canonical(stored.definition) != _canonical(current.definition)
            ),
            error_message=(
                "A registered definition cannot be changed. Register a new "
                "schema instead."
            ),
            using=using,
            update_fields=update_fields,
        )
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )
        if not existed:
            # The database may normalise the JSON, e.g. 1e20 to an integer.
            self.refresh_from_db(fields=["definition"], using=using)


def _canonical(value: object) -> str:
    """Return JSON text that is equal only for identical JSON values."""
    return json.dumps(value, sort_keys=True)


def _enforce_immutable_fields[M: models.Model](
    instance: M,
    *,
    immutable_fields: set[str],
    is_changed: Callable[[M, M], bool],
    error_message: str,
    using: str | None,
    update_fields: Iterable[str] | None,
) -> tuple[bool, Iterable[str] | None]:
    """Refuse updates that change immutable fields and exclude them from writes.

    Returns:
        A ``(existed, update_fields)`` pair, where ``existed`` is True if a row
        with ``instance.pk`` was already in the database.

    Raises:
        ValidationError: If an existing row's immutable fields differ from
            ``instance``.
    """
    if instance.pk is None:
        return False, update_fields
    stored = (
        type(instance)
        ._default_manager.using(using or instance._state.db)
        .filter(pk=instance.pk)
        .first()
    )
    if stored is None:
        return False, update_fields
    if is_changed(stored, instance):
        raise ValidationError(error_message, code="immutable")
    mutable_fields = {
        field.name
        for field in instance._meta.concrete_fields
        if not field.primary_key and field.name not in immutable_fields
    }
    restricted = (
        mutable_fields
        if update_fields is None
        else mutable_fields.intersection(update_fields)
    )
    return True, restricted


class Record(models.Model):
    """A record of a schema-validated data object."""

    schema = models.ForeignKey(
        RegisteredSchema,
        on_delete=models.PROTECT,
        help_text="The schema that this record conforms to.",
    )
    submission = models.ForeignKey(
        "Submission",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="records",
        help_text="The submission that produced this record, if any.",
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
        _, update_fields = _enforce_immutable_fields(
            self,
            immutable_fields={"image", "schema"},
            is_changed=lambda stored, current: (
                stored.image != current.image or stored.schema_id != current.schema_id
            ),
            error_message=(
                "A registered workflow's image and schema cannot be changed. "
                "Register a new workflow instead."
            ),
            using=using,
            update_fields=update_fields,
        )
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class Submission(models.Model):
    """A set of Raw Files submitted for processing against a Registered Schema.

    A new submission starts as `Pending`, moves to `Running` when picked up by
    the background worker (`main.tasks.process_submission`), and finishes as
    `Accepted`, `Rejected` or `Failed`.

    A submission may name a `Workflow` to process it with. The Workflow must be
    registered for the submission's schema, which `clean` checks. A Workflow used by
    a submission cannot be deleted.
    """

    class Status(models.TextChoices):
        """Where a submission is in its processing."""

        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Failed"

    schema = models.ForeignKey(
        RegisteredSchema,
        on_delete=models.PROTECT,
        help_text="The schema that this submission is for.",
    )
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="submissions",
        help_text="The Workflow to process this submission with, if any.",
    )
    status = models.CharField(
        max_length=20, choices=Status, default=Status.PENDING, editable=False
    )

    def clean(self) -> None:
        """Check that the Workflow, if any, is registered for the submission's schema.

        Raises:
            ValidationError: If the Workflow's schema is not the submission's schema.
        """
        super().clean()
        self._check_workflow_schema()

    def _check_workflow_schema(self) -> None:
        """Check that the Workflow, if any, is registered for the submission's schema.

        Called by both `clean`, so forms show the error on the workflow field, and
        `save`, so the check also applies outside forms.

        Raises:
            ValidationError: If the Workflow's schema is not the submission's schema,
                on the `workflow` field with the code `workflow_schema_mismatch`.
        """
        if (
            self.workflow is not None
            and self.schema_id is not None
            and self.workflow.schema_id != self.schema_id
        ):
            raise ValidationError(
                {
                    "workflow": ValidationError(
                        "This Workflow is registered for the schema "
                        "%(workflow_schema)s, not %(schema)s. Choose a Workflow "
                        "registered for %(schema)s, or no Workflow.",
                        code="workflow_schema_mismatch",
                        params={
                            "workflow_schema": self.workflow.schema.name,
                            "schema": self.schema.name,
                        },
                    )
                }
            )

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        """Save the submission, refusing a Workflow registered for another schema.

        The Workflow check from `clean` is run first, so it applies to every save,
        not only to forms. Bulk operations and direct SQL are not checked.

        Args:
            force_insert: If True, perform an SQL INSERT.
            force_update: If True, perform an SQL UPDATE.
            using: The database alias to use.
            update_fields: The fields to update, or None for all fields.

        Raises:
            ValidationError: If the Workflow's schema is not the submission's schema.
        """
        self._check_workflow_schema()
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self) -> str:
        """Return a string representation of the submission."""
        return f"Submission pk={self.pk} of schema={self.schema.name}"


class RawFile(models.Model):
    """A Raw File uploaded with a submission, kept unchanged in the File Store.

    File names are unique within a submission.
    """

    submission = models.ForeignKey(
        Submission, on_delete=models.CASCADE, related_name="raw_files"
    )
    file = models.FileField(max_length=255)
    name = models.CharField(max_length=255, editable=False)

    class Meta:
        """Model options."""

        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["submission", "name"], name="unique_raw_file_name"
            )
        ]

    def __str__(self) -> str:
        """Return the file name."""
        return f"<RawFile name={self.name}>"
