"""Tests for creating submissions through Django Admin."""

from http import HTTPStatus

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import ProtectedError
from django.urls import reverse

from main.models import RawFile, Record, Submission


@pytest.fixture(autouse=True)
def file_store(settings, tmp_path):
    """Keep uploaded files in a temporary File Store."""
    settings.MEDIA_ROOT = tmp_path


def files(*names: str, content: bytes = b"a,b\r\n1,2\r\n"):
    """Build upload data for files with the given names."""
    return [SimpleUploadedFile(name, content) for name in names]


def add(client, schema, uploads):
    """Post the add form."""
    return client.post(
        reverse("admin:main_submission_add"), {"schema": schema.pk, "uploads": uploads}
    )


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

    assert Submission.objects.get().workflow == ""
    form = superuser_client.get(reverse("admin:main_submission_add"))
    assert "No workflow" in form.content.decode()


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


def _mark_as_failed(client, *submissions):
    """Run the "Mark as failed" action on the given submissions."""
    return client.post(
        reverse("admin:main_submission_changelist"),
        {"action": "mark_as_failed", "_selected_action": [s.pk for s in submissions]},
        follow=True,
    )


def test_mark_as_failed_only_changes_running(superuser_client, simple_schema):
    """Running submissions become Failed; others are unchanged and the Admin is told."""
    submissions = {
        status: Submission.objects.create(schema=simple_schema, status=status)
        for status in Submission.Status
    }

    response = _mark_as_failed(superuser_client, *submissions.values())

    for status, submission in submissions.items():
        submission.refresh_from_db()
        expected = (
            Submission.Status.FAILED if status == Submission.Status.RUNNING else status
        )
        assert submission.status == expected
    messages = [str(m) for m in response.context["messages"]]
    assert "Marked 1 running submission(s) as failed." in messages
    assert any("4 selected submission(s) were not running" in m for m in messages)


def test_mark_as_failed_keeps_raw_files(superuser_client, simple_schema):
    """Marking as failed changes only the status."""
    submission = Submission.objects.create(
        schema=simple_schema, status=Submission.Status.RUNNING
    )
    RawFile.objects.create(
        submission=submission, file=SimpleUploadedFile("a.json", b"{}"), name="a.json"
    )

    _mark_as_failed(superuser_client, submission)

    assert submission.raw_files.count() == 1


def test_mark_as_failed_available_to_admin_group(client, group_admin, simple_schema):
    """Members of the Admin group can use the action."""
    submission = Submission.objects.create(
        schema=simple_schema, status=Submission.Status.RUNNING
    )
    client.force_login(group_admin)

    _mark_as_failed(client, submission)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.FAILED
