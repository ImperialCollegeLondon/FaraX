"""Admin site registrations for the main app.

There are three kinds of account:

1. Superusers have unrestricted access.
2. Staff in the "Admin" group can manage user accounts, registered schemas and
   workflows, but cannot make anyone a superuser or change or delete a superuser.
3. Everyone else is not staff, so Django does not let them into the admin site at all.
"""

import json

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import QuerySet
from django.forms import ModelForm
from django.http import HttpRequest

from .forms import RecordAddForm, RegisteredSchemaAddForm, SubmissionAddForm
from .models import RawFile, Record, RegisteredSchema, Submission, User, Workflow
from .tasks import process_submission


@admin.register(RegisteredSchema)
class RegisteredSchemaAdmin(admin.ModelAdmin[RegisteredSchema]):
    """Admin for registered schemas: upload on add, read-only definition after."""

    list_display = ("name",)
    search_fields = ("name",)
    readonly_fields = ("pretty_definition",)

    def get_form(
        self,
        request: HttpRequest,
        obj: RegisteredSchema | None = None,
        change: bool = False,
        **kwargs: object,
    ) -> type[forms.ModelForm[RegisteredSchema]]:
        """Use the upload form when adding."""
        if obj is None:
            kwargs["form"] = RegisteredSchemaAddForm
        return super().get_form(request, obj, change, **kwargs)

    def get_fields(
        self, request: HttpRequest, obj: RegisteredSchema | None = None
    ) -> tuple[str, ...]:
        """Show the upload field when adding and the definition when viewing."""
        return ("name", "file") if obj is None else ("name", "pretty_definition")

    def save_model(
        self,
        request: HttpRequest,
        obj: RegisteredSchema,
        form: forms.ModelForm[RegisteredSchema],
        change: bool,
    ) -> None:
        """Save the registration, telling the user if Draft 2020-12 was assumed."""
        super().save_model(request, obj, form, change)
        if isinstance(form, RegisteredSchemaAddForm) and form.assumed_draft:
            self.message_user(
                request,
                "The schema did not declare $schema, so it was checked and registered "
                "as JSON Schema Draft 2020-12.",
            )

    @admin.display(description="Definition")
    def pretty_definition(self, obj: RegisteredSchema) -> str:
        """Return the definition as indented JSON."""
        return json.dumps(obj.definition, indent=2)


class SafeUserAdmin(DjangoUserAdmin[User]):
    """Restrict users in the Admin group from changing supersuser status.

    Non-superusers cannot grant superuser status or change or delete superuser
    accounts.
    """

    def get_form(
        self,
        request: HttpRequest,
        obj: User | None = None,
        change: bool = False,
        **kwargs: object,
    ) -> type[ModelForm[User]]:
        """Never let a non-superuser edit the `is_superuser` field."""
        form = super().get_form(request, obj, change=change, **kwargs)
        if not request.user.is_superuser and "is_superuser" in form.base_fields:
            form.base_fields["is_superuser"].disabled = True
        return form

    def save_model(
        self, request: HttpRequest, obj: User, form: ModelForm[User], change: bool
    ) -> None:
        """Enforce staff and superuser rules when saving a user."""
        groups: QuerySet[Group] | None = form.cleaned_data.get("groups")
        if groups is not None and groups.filter(name="Admin").exists():
            obj.is_staff = True
        if not request.user.is_superuser:
            obj.is_superuser = False
        super().save_model(request, obj, form, change)

    def has_change_permission(
        self, request: HttpRequest, obj: User | None = None
    ) -> bool:
        """Only superusers can change superuser accounts."""
        if not super().has_change_permission(request, obj):
            return False
        return request.user.is_superuser or obj is None or not obj.is_superuser

    def has_delete_permission(
        self, request: HttpRequest, obj: User | None = None
    ) -> bool:
        """Only superusers can delete superuser accounts."""
        if not super().has_delete_permission(request, obj):
            return False
        return request.user.is_superuser or obj is None or not obj.is_superuser

    def get_actions(
        self,
        request: HttpRequest,
        action_location: ActionLocation = ActionLocation.CHANGE_LIST,
    ) -> dict[str, Action]:
        """Remove bulk delete for non-superusers, as it skips the per-user check."""
        actions = super().get_actions(request, action_location)
        if not request.user.is_superuser:
            actions.pop("delete_selected", None)
        return actions

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        """Never delete superusers on behalf of a non-superuser."""
        if not request.user.is_superuser:
            queryset = queryset.exclude(is_superuser=True)
        super().delete_queryset(request, queryset)


@admin.register(Record)
class RecordAdmin(admin.ModelAdmin[Record]):
    """Admin for records: show the schema, optional submission, and the data."""

    list_display = ("id", "schema", "submission", "truncated_pretty_data")
    search_fields = ("schema__name",)
    readonly_fields = ("submission", "pretty_data")

    PRETTY_DATA_MAX_LENGTH = 150
    """Truncate the pretty-printed JSON after specified number of characters."""

    @admin.display(description="Data")
    def pretty_data(self, obj: Record) -> str:
        """Return the record data as indented JSON."""
        return json.dumps(obj.data, indent=2)

    @admin.display(description="Data")
    def truncated_pretty_data(self, obj: Record) -> str:
        """Return the record data as indented JSON, truncated for the list view."""
        output = self.pretty_data(obj)
        if len(output) > self.PRETTY_DATA_MAX_LENGTH:
            output = output[: self.PRETTY_DATA_MAX_LENGTH] + "..."
        return output

    def get_fields(
        self, request: HttpRequest, obj: Record | None = None
    ) -> tuple[str, ...]:
        """Show the file field when adding and the submission and data when viewing."""
        return (
            ("schema", "file")
            if obj is None
            else ("schema", "submission", "pretty_data")
        )

    def get_form(
        self,
        request: HttpRequest,
        obj: Record | None = None,
        change: bool = False,
        **kwargs: object,
    ) -> type[ModelForm[Record]]:
        """Use the upload form when adding."""
        if obj is None:
            kwargs["form"] = RecordAddForm
        return super().get_form(request, obj, change, **kwargs)


@admin.register(Workflow)
class WorkflowAdmin(admin.ModelAdmin[Workflow]):
    """Admin for workflows: image and schema are read-only after registration."""

    list_display = ("name", "schema", "image")
    search_fields = ("name", "schema__name", "image")
    fields = ("name", "schema", "image")

    def get_readonly_fields(
        self, request: HttpRequest, obj: Workflow | None = None
    ) -> tuple[str, ...]:
        """Make image and schema read-only once a workflow is registered."""
        return ("schema", "image") if obj is not None else ()


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin[Submission]):
    """Admin for submissions: create with files, then read-only."""

    list_display = ("id", "schema", "workflow", "status")
    list_filter = ("status",)
    search_fields = ("schema__name",)
    readonly_fields = ("status", "file_names")
    actions = ("mark_as_failed",)

    def get_form(
        self,
        request: HttpRequest,
        obj: Submission | None = None,
        change: bool = False,
        **kwargs: object,
    ) -> type[ModelForm[Submission]]:
        """Use the upload form when adding."""
        if obj is None:
            kwargs["form"] = SubmissionAddForm
        return super().get_form(request, obj, change, **kwargs)

    def get_fields(
        self, request: HttpRequest, obj: Submission | None = None
    ) -> tuple[str, ...]:
        """Show the upload when adding and the files and status when viewing."""
        if obj is None:
            return ("schema", "workflow", "uploads")
        return ("schema", "workflow", "file_names", "status")

    def save_model(
        self,
        request: HttpRequest,
        obj: Submission,
        form: SubmissionAddForm,
        change: bool,
    ) -> None:
        """Save the submission and its Raw Files, then queue processing on commit."""
        # use a transaction block to support rolling back all of the database objects
        # associated with a submission.
        with transaction.atomic():
            super().save_model(request, obj, form, change)
            for uploaded in form.cleaned_data["uploads"]:
                RawFile.objects.create(
                    submission=obj, file=uploaded, name=uploaded.name or ""
                )
            submission_id = obj.pk
            # use transaction.on_commit to make sure that a background task is only
            # triggered if the transaction commits successfully. This makes sure that
            # any outer transactions that this one is nested within are completed as
            # well.
            transaction.on_commit(lambda: process_submission(submission_id))

    def has_change_permission(
        self, request: HttpRequest, obj: Submission | None = None
    ) -> bool:
        """Submissions cannot be changed once created."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Submission | None = None
    ) -> bool:
        """Submissions cannot be deleted."""
        return False

    def has_mark_as_failed_permission(self, request: HttpRequest) -> bool:
        """Any staff user who can reach the admin site may mark Submissions failed."""
        return request.user.is_staff

    @admin.action(
        description="Mark selected Running submissions as failed",
        permissions=["mark_as_failed"],
    )
    def mark_as_failed(
        self, request: HttpRequest, queryset: QuerySet[Submission]
    ) -> None:
        """Mark Running submissions as Failed, leaving all others unchanged.

        Only the status changes; Raw Files are not deleted.

        Args:
            request: The current request.
            queryset: The selected Submissions.
        """
        total = queryset.count()
        updated = queryset.filter(status=Submission.Status.RUNNING).update(
            status=Submission.Status.FAILED
        )
        if updated:
            self.message_user(
                request, f"Marked {updated} running submission(s) as failed."
            )
        skipped = total - updated
        if skipped:
            self.message_user(
                request,
                f"{skipped} selected submission(s) were not running and were left "
                "unchanged.",
                level=messages.WARNING,
            )

    @admin.display(description="Files")
    def file_names(self, obj: Submission) -> str:
        """Return the names of the submission's Raw Files."""
        return ", ".join(obj.raw_files.order_by("name").values_list("name", flat=True))


# A model can only be registered once, so remove any existing registration first.
if admin.site.is_registered(User):
    admin.site.unregister(User)
admin.site.register(User, SafeUserAdmin)
