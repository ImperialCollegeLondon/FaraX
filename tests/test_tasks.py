"""Tests for the background task setup and submission processing."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from huey.contrib.djhuey import task

from main.models import RawFile, Record, Submission
from main.tasks import process_submission


@pytest.fixture(autouse=True)
def file_store(settings, tmp_path):
    """Keep uploaded files in a temporary File Store."""
    settings.MEDIA_ROOT = tmp_path


@task()
def simple_task():
    """Simple task to test."""
    return "Print simple output"


def test_task_runs_immediately_without_worker():
    """In the tests a task runs when called and its result is ready at once."""
    assert simple_task()() == "Print simple output"


def _make_submission(
    schema, files: list[tuple[str, bytes]], status=Submission.Status.PENDING
) -> Submission:
    """Create a pending Submission with the given Raw Files in the File Store."""
    submission = Submission.objects.create(schema=schema, status=status)
    for name, content in files:
        RawFile.objects.create(
            submission=submission,
            file=SimpleUploadedFile(name, content),
            name=name,
        )
    return submission


def test_process_submission_accepted(simple_schema):
    """A valid submission becomes Accepted and stores all its Records."""
    submission = _make_submission(
        simple_schema,
        [
            ("a.json", b'{"name": "Alpha", "density": 1.5}'),
            ("b.jsonl", b'{"name": "Beta"}\n{"name": "Gamma", "density": 2.0}\n'),
        ],
    )

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.ACCEPTED
    records = list(submission.records.order_by("pk"))
    assert len(records) == 3
    assert [r.data for r in records] == [
        {"name": "Alpha", "density": 1.5},
        {"name": "Beta"},
        {"name": "Gamma", "density": 2.0},
    ]
    assert all(r.schema_id == simple_schema.pk for r in records)
    assert all(r.submission_id == submission.pk for r in records)


@pytest.mark.parametrize(
    "files",
    [
        [("good.json", b'{"name": "Alpha"}'), ("bad.json", b'{"density": 1.0}')],
        [("notes.csv", b"name,density\nAlpha,1.0\n")],
        [("empty.jsonl", b"\n  \n")],
    ],
    ids=["invalid-record", "unsupported-extension", "no-candidate-records"],
)
def test_process_submission_rejected(simple_schema, files):
    """A submission with invalid data becomes Rejected and stores no Records."""
    submission = _make_submission(simple_schema, files)

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.REJECTED
    assert not Record.objects.exists()


def test_process_submission_failed_missing_raw_file(simple_schema):
    """A submission whose Raw File is missing from the File Store becomes Failed."""
    submission = _make_submission(
        simple_schema, [("missing.json", b'{"name": "Alpha"}')]
    )
    raw_file = submission.raw_files.get()
    raw_file.file.storage.delete(raw_file.file.name)

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()


def test_process_submission_failed_mid_store_rolls_back_records(simple_schema, mocker):
    """If storing fails partway through, no Records are kept and status is Failed."""
    submission = _make_submission(
        simple_schema,
        [("many.jsonl", b'{"name": "Alpha"}\n{"name": "Beta"}\n')],
    )
    original_save = Submission.save

    def fail_on_accept(self, *args, **kwargs):
        if self.status == Submission.Status.ACCEPTED:
            raise RuntimeError("Simulated failure after inserting records")
        return original_save(self, *args, **kwargs)

    mocker.patch.object(Submission, "save", autospec=True, side_effect=fail_on_accept)

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()


def test_process_submission_batches_records_across_files(
    simple_schema, monkeypatch, mocker
):
    """Records are flushed in batches across Raw Files, skipping empty files."""
    monkeypatch.setattr("main.tasks.RECORD_BATCH_SIZE", 2)
    bulk_create_spy = mocker.spy(Record.objects, "bulk_create")
    submission = _make_submission(
        simple_schema,
        [
            ("a_empty.jsonl", b"\n  \n"),
            ("b_three.jsonl", b'{"name": "A"}\n{"name": "B"}\n{"name": "C"}\n'),
            ("c_two.json", b'[{"name": "D"}, {"name": "E"}]'),
        ],
    )

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.ACCEPTED
    assert bulk_create_spy.call_count == 3
    records = list(submission.records.order_by("pk"))
    assert [r.data for r in records] == [{"name": n} for n in "ABCDE"]


def test_process_submission_rejected_after_flushed_batch_keeps_no_records(
    simple_schema, monkeypatch
):
    """A validation failure in a later file rolls back batches already flushed."""
    monkeypatch.setattr("main.tasks.RECORD_BATCH_SIZE", 2)
    submission = _make_submission(
        simple_schema,
        [
            ("a_good.jsonl", b'{"name": "A"}\n{"name": "B"}\n{"name": "C"}\n'),
            ("b_bad.json", b'{"density": 1.0}'),
        ],
    )

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.REJECTED
    assert not Record.objects.exists()


def test_process_submission_non_pending_submission(simple_schema):
    """A non-pending submission should refuse to process."""
    submission = _make_submission(
        simple_schema,
        [
            ("a.json", b'{"name": "Alpha", "density": 1.5}'),
            ("b.jsonl", b'{"name": "Beta"}\n{"name": "Gamma", "density": 2.0}\n'),
        ],
        status=Submission.Status.FAILED,
    )

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()


def _stored_names(submission) -> list[str]:
    """Return the names of the Submission's files still in the File Store."""
    return [
        raw.file.name
        for raw in submission.raw_files.all()
        if raw.file.storage.exists(raw.file.name)
    ]


def test_raw_files_kept_when_accepted(simple_schema):
    """Raw Files of an Accepted Submission stay in the File Store."""
    submission = _make_submission(simple_schema, [("a.json", b'{"name": "Alpha"}')])

    process_submission(submission.pk)

    assert len(_stored_names(submission)) == 1


def test_raw_files_deleted_when_rejected(simple_schema, tmp_path):
    """Raw Files of a Rejected Submission are deleted; the Submission is kept."""
    submission = _make_submission(simple_schema, [("a.json", b'{"density": 1.0}')])

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.REJECTED
    assert [r.name for r in submission.raw_files.all()] == ["a.json"]
    assert not any(tmp_path.rglob("a*.json"))


def test_raw_files_deleted_when_failed(simple_schema, tmp_path):
    """Raw Files of a Failed Submission are deleted, even if one is already missing."""
    submission = _make_submission(
        simple_schema,
        [("a.json", b'{"name": "Alpha"}'), ("b.json", b'{"name": "Beta"}')],
    )
    missing = submission.raw_files.get(name="a.json")
    missing.file.storage.delete(missing.file.name)

    process_submission(submission.pk)

    submission.refresh_from_db()
    assert submission.status == Submission.Status.FAILED
    assert sorted(r.name for r in submission.raw_files.all()) == ["a.json", "b.json"]
    assert not any(tmp_path.rglob("b*.json"))
