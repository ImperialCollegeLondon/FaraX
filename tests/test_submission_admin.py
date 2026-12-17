"""Tests for creating submissions through Django Admin."""

from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import ProtectedError
from django.urls import reverse

from main.models import RawFile, Record, RegisteredSchema, Submission, Workflow
from main.workflow_runner import WorkflowResult

VALID_IMAGE = f"ghcr.io/some-org/some-workflow@sha256:{'a' * 64}"


@pytest.fixture(autouse=True)
def file_store(settings, tmp_path):
    """Keep uploaded files in a temporary File Store."""
    settings.MEDIA_ROOT = tmp_path


def files(*names: str, content: bytes = b"a,b\r\n1,2\r\n"):
    """Build upload data for files with the given names."""
    return [SimpleUploadedFile(name, content) for name in names]


def add(client, schema, uploads, workflow=None):
    """Post the add form, optionally choosing a Workflow."""
    data = {"schema": schema.pk, "uploads": uploads}
    if workflow is not None:
        data["workflow"] = workflow.pk
    return client.post(reverse("admin:main_submission_add"), data)


@pytest.fixture
def other_schema(db):
    """A second Registered Schema."""
    return RegisteredSchema.objects.create(name="Other", definition={"type": "object"})


def test_create_submission(superuser_client, simple_schema):
    """Files are stored unchanged and the submission is pending."""
    content = b"\xef\xbb\xbfx,y\r\n1,2"
    response = add(
        superuser_client, simple_schema, files("a.csv", "b.json", content=content)
    )

    assert response.status_code == HTTPStatus.FOUND
    submission = Submission.objects.get()
    assert submission.schema == simple_schema
    assert submission.status == Submission.Status.PENDING
    raw_files = {raw.name: raw for raw in submission.raw_files.all()}
    assert set(raw_files) == {"a.csv", "b.json"}
    with raw_files["a.csv"].file.open("rb") as stored:
        assert stored.read() == content


def test_workflow_is_optional(superuser_client, simple_schema):
    """A submission can be created with no workflow."""
    add(superuser_client, simple_schema, files("a.csv"))

    assert Submission.objects.get().workflow is None
    form = superuser_client.get(reverse("admin:main_submission_add"))
    assert "No workflow" in form.content.decode()


def test_create_submission_with_workflow(superuser_client, simple_schema, workflow):
    """A Workflow registered for the chosen schema is saved with the submission."""
    response = add(superuser_client, simple_schema, files("a.csv"), workflow)

    assert response.status_code == HTTPStatus.FOUND
    assert Submission.objects.get().workflow == workflow


def test_workflow_for_other_schema_refused(
    superuser_client, simple_schema, other_schema
):
    """A Workflow for a different schema is refused and nothing is saved."""
    foreign = Workflow.objects.create(
        name="Other parser", image=VALID_IMAGE, schema=other_schema
    )

    response = add(superuser_client, simple_schema, files("a.csv"), foreign)

    assert response.status_code == HTTPStatus.OK
    error = response.context["adminform"].errors.as_data()["workflow"][0]
    assert error.code == "workflow_schema_mismatch"
    assert "Other" in error.messages[0]
    assert "Simple" in error.messages[0]
    assert not Submission.objects.exists()
    assert not RawFile.objects.exists()


def test_workflow_option_label_shows_schema(superuser_client, workflow):
    """The add form labels each Workflow with its schema."""
    form = superuser_client.get(reverse("admin:main_submission_add"))

    assert "Parser v1 (Simple)" in form.content.decode()


def test_submission_view_shows_workflow(superuser_client, simple_schema, workflow):
    """The page of a submission shows the name of its Workflow."""
    add(superuser_client, simple_schema, files("a.csv"), workflow)
    submission = Submission.objects.get()

    response = superuser_client.get(
        reverse("admin:main_submission_change", args=[submission.pk])
    )

    assert response.status_code == HTTPStatus.OK
    assert "Parser v1" in response.content.decode()


def test_workflow_in_submission_cannot_be_deleted(
    superuser_client, simple_schema, workflow
):
    """A Workflow used by a submission is protected from deletion."""
    add(superuser_client, simple_schema, files("a.csv"), workflow)

    with pytest.raises(ProtectedError):
        workflow.delete()
    response = superuser_client.post(
        reverse("admin:main_workflow_delete", args=[workflow.pk]), {"post": "yes"}
    )

    assert response.status_code == HTTPStatus.OK
    assert Workflow.objects.filter(pk=workflow.pk).exists()


def test_clean_refuses_workflow_for_other_schema(simple_schema, other_schema):
    """`Submission.clean` flags a Workflow registered for a different schema."""
    foreign = Workflow.objects.create(
        name="Other parser", image=VALID_IMAGE, schema=other_schema
    )
    submission = Submission(schema=simple_schema, workflow=foreign)

    with pytest.raises(ValidationError) as excinfo:
        submission.clean()

    assert excinfo.value.error_dict["workflow"][0].code == "workflow_schema_mismatch"


def test_save_refuses_workflow_for_other_schema(simple_schema, other_schema):
    """`Submission.save` refuses a mismatched Workflow, even outside a form."""
    foreign = Workflow.objects.create(
        name="Other parser", image=VALID_IMAGE, schema=other_schema
    )

    with pytest.raises(ValidationError) as excinfo:
        Submission.objects.create(schema=simple_schema, workflow=foreign)

    assert excinfo.value.error_dict["workflow"][0].code == "workflow_schema_mismatch"
    assert not Submission.objects.exists()


def test_clean_allows_matching_or_no_workflow(simple_schema, workflow):
    """`Submission.clean` passes with a matching Workflow, none, or no schema."""
    Submission(schema=simple_schema, workflow=workflow).clean()
    Submission(schema=simple_schema).clean()
    Submission(workflow=workflow).clean()


def test_files_required(superuser_client, simple_schema):
    """At least one file is needed."""
    response = add(superuser_client, simple_schema, [])

    assert response.status_code == HTTPStatus.OK
    assert "uploads" in response.context["adminform"].errors
    assert not Submission.objects.exists()


def test_duplicate_file_names(superuser_client, simple_schema):
    """Two files with the same name are refused and nothing is saved."""
    response = add(superuser_client, simple_schema, files("a.csv", "a.csv"))

    assert response.status_code == HTTPStatus.OK
    error = response.context["adminform"].errors.as_data()["uploads"][0]
    assert error.code == "duplicate_file_name"
    assert "a.csv" in error.messages[0]
    assert not Submission.objects.exists()
    assert not RawFile.objects.exists()


def test_view_is_read_only(superuser_client, simple_schema):
    """The page of a submission shows its details without a form to change them."""
    add(superuser_client, simple_schema, files("a.csv"))
    submission = Submission.objects.get()

    response = superuser_client.get(
        reverse("admin:main_submission_change", args=[submission.pk])
    )

    assert response.status_code == HTTPStatus.OK
    content = response.content.decode()
    assert "a.csv" in content
    assert "Pending" in content
    assert "Simple" in content
    assert 'name="_save"' not in content
    assert "deletelink" not in content


def test_schema_in_submission_cannot_be_deleted(superuser_client, simple_schema):
    """A schema used by a submission is protected from deletion."""
    add(superuser_client, simple_schema, files("a.csv"))

    with pytest.raises(ProtectedError):
        simple_schema.delete()


def test_group_admin_can_add_and_view_only(client, group_admin, simple_schema):
    """Admin group members can create and view submissions, not change or delete."""
    client.force_login(group_admin)
    assert add(client, simple_schema, files("a.csv")).status_code == HTTPStatus.FOUND
    submission = Submission.objects.get()

    assert client.get(reverse("admin:main_submission_changelist")).status_code == 200
    detail = reverse("admin:main_submission_change", args=[submission.pk])
    assert client.get(detail).status_code == HTTPStatus.OK
    assert client.post(detail, {"schema": simple_schema.pk}).status_code in (
        HTTPStatus.FORBIDDEN,
        HTTPStatus.OK,
    )
    delete = reverse("admin:main_submission_delete", args=[submission.pk])
    assert client.get(delete).status_code == HTTPStatus.FORBIDDEN
    assert Submission.objects.filter(pk=submission.pk).exists()


def test_other_staff_cannot_see_submissions(staff_client):
    """Staff without permissions cannot see submissions."""
    url = reverse("admin:main_submission_changelist")

    assert staff_client.get(url).status_code == HTTPStatus.FORBIDDEN


def test_create_submission_queues_processing_on_commit(
    superuser_client, simple_schema, django_capture_on_commit_callbacks
):
    """A new submission is queued only on commit and then processed to Accepted."""
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        response = add(
            superuser_client,
            simple_schema,
            files("sample.json", content=b'{"name": "Alpha", "density": 1.2}'),
        )
        assert response.status_code == HTTPStatus.FOUND
        submission = Submission.objects.get()
        # Still Pending before commit: task is deferred until on_commit fires.
        assert submission.status == Submission.Status.PENDING
        assert not Record.objects.exists()

    assert len(callbacks) == 1
    submission.refresh_from_db()
    assert submission.status == Submission.Status.ACCEPTED
    record = Record.objects.get()
    assert record.submission == submission
    assert record.schema == simple_schema
    assert record.data == {"name": "Alpha", "density": 1.2}


def test_create_submission_with_workflow_runs_it_on_commit(
    superuser_client,
    simple_schema,
    workflow,
    mocker,
    django_capture_on_commit_callbacks,
):
    """A Submission with a Workflow is run on commit and its Records are stored."""
    run_workflow = mocker.patch(
        "main.tasks.run_workflow",
        return_value=WorkflowResult(
            exit_code=0,
            output="",
            records=b'{"name": "Alpha", "density": 1.2}\n',
            errors=None,
        ),
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = add(superuser_client, simple_schema, files("data.csv"), workflow)
        assert response.status_code == HTTPStatus.FOUND

    run_workflow.assert_called_once()
    assert run_workflow.call_args.args[0] == workflow.image
    submission = Submission.objects.get()
    assert submission.status == Submission.Status.ACCEPTED
    record = Record.objects.get()
    assert record.submission == submission
    assert record.data == {"name": "Alpha", "density": 1.2}
