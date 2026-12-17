"""Tests for the background task setup and submission processing."""

import gc
import logging

import docker.errors
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from huey.contrib.djhuey import task

from main.models import RawFile, Record, Submission, Workflow
from main.tasks import _run_workflow, process_submission
from main.workflow_runner import ImagePullError, OutputNotEmptyError, WorkflowResult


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
    schema, files: list[tuple[str, bytes]], workflow: Workflow | None = None
) -> Submission:
    """Create a pending Submission with the given Raw Files in the File Store."""
    submission = Submission.objects.create(schema=schema, workflow=workflow)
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


def test_rejected_submission_leaves_database_connection_usable(simple_schema):
    """After a rollback, cleaning up the task leaves later queries working.

    Regression test: reading Raw Files with a server-side cursor on PostgreSQL broke
    the connection once the rejected transaction had been rolled back.
    """
    submission = _make_submission(
        simple_schema,
        [("a_good.json", b'{"name": "A"}'), ("b_bad.json", b'{"density": 1.0}')],
    )

    process_submission(submission.pk)
    gc.collect()

    submission.refresh_from_db()
    assert submission.status == Submission.Status.REJECTED


def result(
    exit_code: int = 0,
    output: str = "",
    records: bytes | None = None,
    errors: bytes | None = None,
) -> WorkflowResult:
    """Build what a Workflow run left behind, by default a quiet exit with code 0."""
    return WorkflowResult(
        exit_code=exit_code, output=output, records=records, errors=errors
    )


def process_with_workflow(schema, workflow) -> Submission:
    """Process a Submission with a CSV file and the Workflow, and return it."""
    submission = _make_submission(schema, [("data.csv", b"name\nAlpha\n")], workflow)

    process_submission(submission.pk)

    submission.refresh_from_db()
    return submission


def test_workflow_is_run_on_the_raw_files(simple_schema, workflow, mocker):
    """The Workflow's image and the Raw Files, as name and file pairs, are passed on."""
    run_workflow = mocker.patch(
        "main.tasks.run_workflow", return_value=result(records=b'{"name": "A"}\n')
    )
    submission = _make_submission(
        simple_schema,
        [("b.csv", b"2,2\n"), ("a.csv", b"1,1\n")],
        workflow,
    )

    process_submission(submission.pk)

    run_workflow.assert_called_once()
    image, inputs = run_workflow.call_args.args
    assert image == workflow.image
    contents = {}
    for name, file in inputs:
        with file.open("rb") as opened:
            contents[name] = opened.read()
    assert contents == {"a.csv": b"1,1\n", "b.csv": b"2,2\n"}


def test_workflow_accepted(simple_schema, workflow, mocker):
    """Exit code 0 and valid Records in records.jsonl: Accepted, Records stored."""
    records = b'{"name": "Alpha", "density": 1.5}\n{"name": "Beta"}\n'
    mocker.patch("main.tasks.run_workflow", return_value=result(records=records))

    submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.ACCEPTED
    stored = list(submission.records.order_by("pk"))
    assert [r.data for r in stored] == [
        {"name": "Alpha", "density": 1.5},
        {"name": "Beta"},
    ]
    assert all(r.schema_id == simple_schema.pk for r in stored)
    assert all(r.submission_id == submission.pk for r in stored)


def test_workflow_ignores_errors_txt_after_success(simple_schema, workflow, mocker):
    """With exit code 0, an errors.txt does not change the outcome."""
    mocker.patch(
        "main.tasks.run_workflow",
        return_value=result(records=b'{"name": "A"}\n', errors=b"warning\n"),
    )

    submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.ACCEPTED


@pytest.mark.parametrize(
    "workflow_result",
    [
        result(records=b'{"name": "A"}\n{"density": 1}\n'),
        result(records=b"[1, 2]\n"),
        result(records=b"\n  \n"),
        result(records=b""),
        result(exit_code=1, errors=b"no density in row 2\n"),
        result(exit_code=2, errors=b"bad\n", records=b'{"name": "A"}\n'),
    ],
    ids=[
        "invalid-record",
        "not-an-object",
        "blank-lines-only",
        "empty-file",
        "non-zero-with-errors",
        "non-zero-with-errors-and-records",
    ],
)
def test_workflow_rejected(simple_schema, workflow, mocker, workflow_result):
    """Bad data, no Records, or an errors.txt with a failure: Rejected."""
    mocker.patch("main.tasks.run_workflow", return_value=workflow_result)

    submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.REJECTED
    assert not Record.objects.exists()


@pytest.mark.parametrize(
    "workflow_result",
    [
        result(),
        result(errors=b"oops\n"),
        result(exit_code=1, records=b'{"name": "A"}\n'),
        result(exit_code=137),
    ],
    ids=["no-records", "no-records-with-errors", "non-zero-without-errors", "killed"],
)
def test_workflow_failed(simple_schema, workflow, mocker, workflow_result):
    """A Workflow that doesn't do its job: Failed."""
    mocker.patch("main.tasks.run_workflow", return_value=workflow_result)

    submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()


@pytest.mark.parametrize(
    "error",
    [ImagePullError("Could not pull it"), OutputNotEmptyError("Already has files")],
    ids=["image-pull-error", "output-not-empty"],
)
def test_workflow_that_cannot_run_fails(simple_schema, workflow, mocker, caplog, error):
    """An image that can't be pulled or run: Failed, logged without a traceback."""
    mocker.patch("main.tasks.run_workflow", side_effect=error)

    with caplog.at_level(logging.INFO, logger="main.tasks"):
        submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warning.exc_info is None
    assert warning.getMessage() == f"Submission {submission.pk}: failed. {error}"


def test_run_workflow_without_workflow_is_refused(simple_schema):
    """Running the Workflow of a Submission that has none raises an error."""
    submission = Submission.objects.create(schema=simple_schema)

    with pytest.raises(ValueError, match="has no Workflow"):
        _run_workflow(submission)


def test_workflow_unexpected_error_fails(simple_schema, workflow, mocker, caplog):
    """Something unexpected, such as Docker failing: Failed, logged with a traceback."""
    mocker.patch("main.tasks.run_workflow", side_effect=docker.errors.APIError("boom"))

    with caplog.at_level(logging.INFO, logger="main.tasks"):
        submission = process_with_workflow(simple_schema, workflow)

    assert submission.status == Submission.Status.FAILED
    assert not Record.objects.exists()
    [error] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.exc_info is not None


def test_workflow_failure_is_logged_without_traceback(
    simple_schema, workflow, mocker, caplog
):
    """A Workflow that fails is a warning with the reason, not a traceback."""
    mocker.patch("main.tasks.run_workflow", return_value=result(exit_code=1))

    with caplog.at_level(logging.INFO, logger="main.tasks"):
        submission = process_with_workflow(simple_schema, workflow)

    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warning.exc_info is None
    assert warning.getMessage() == (
        f"Submission {submission.pk}: failed. "
        "The Workflow exited with code 1 without writing errors.txt."
    )


def test_workflow_output_is_logged_with_submission_id(
    simple_schema, workflow, mocker, caplog
):
    """Each line the Workflow printed or wrote to errors.txt is logged, tagged."""
    mocker.patch(
        "main.tasks.run_workflow",
        return_value=result(
            exit_code=1,
            output="starting\nfinished badly\n",
            errors=b"row 2: no density\nrow 3: no name\n",
        ),
    )

    with caplog.at_level(logging.INFO, logger="main.tasks"):
        submission = process_with_workflow(simple_schema, workflow)

    tag = f"Submission {submission.pk}:"
    messages = [record.getMessage() for record in caplog.records]
    assert messages[:6] == [
        f"{tag} running Workflow Parser v1 ({workflow.image}).",
        f"{tag} [output] starting",
        f"{tag} [output] finished badly",
        f"{tag} [errors.txt] row 2: no density",
        f"{tag} [errors.txt] row 3: no name",
        f"{tag} Workflow exited with code 1.",
    ]
    assert messages[6].startswith(f"{tag} rejected.")
    assert "row 2: no density" in messages[6]
