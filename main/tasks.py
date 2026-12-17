"""Background tasks for the main app.

`process_submission` runs a Submission's Workflow, if it has one, and stores the
candidate Records that result. Every log message it writes starts with
`Submission <id>:`, so the log of one Submission can be found by searching for that.
"""

import logging
from collections.abc import Iterable, Iterator

from django.core.exceptions import ValidationError
from django.db import transaction
from huey.contrib.djhuey import task

from .models import Record, Submission
from .validate import check_candidate_records
from .workflow_runner import (
    ImagePullError,
    OutputNotEmptyError,
    WorkflowResult,
    run_workflow,
)

logger = logging.getLogger(__name__)

RECORD_BATCH_SIZE = 1000
"""Maximum number of Record rows buffered before flushing with `bulk_create`."""

WORKFLOW_RECORDS_NAME = "records.jsonl"
"""The name given to the Workflow's output when its Records are checked."""


class WorkflowFailedError(Exception):
    """The Workflow could not do its job, so the Submission has Failed.

    This is for problems that are not the fault of the submitted data, such as a
    Workflow that crashes or doesn't write its output. Bad data is a
    `ValidationError` instead.
    """


def _read_raw_files(submission: Submission) -> Iterator[tuple[str, bytes]]:
    """Read a Submission's Raw Files from the File Store, one at a time.

    Args:
        submission: The Submission being processed.

    Yields:
        The name and content of each Raw File.
    """
    # Not `.iterator()`: on PostgreSQL that keeps a cursor open on the server, which
    # the rollback of a Rejected Submission closes before this generator is cleaned
    # up, making the next query fail. The rows are small; contents are read one by one.
    for raw_file in submission.raw_files.order_by("pk"):
        with raw_file.file.open("rb") as stored:
            yield raw_file.name, stored.read()


def _log_lines(submission_id: int, source: str, text: bytes | str) -> None:
    """Write each line of some text to the log, tagged with the Submission.

    Args:
        submission_id: Primary key of the Submission.
        source: Where the text came from, e.g. `output`.
        text: The text. Bytes are decoded as UTF-8, replacing invalid bytes.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    for line in text.splitlines():
        logger.info("Submission %s: [%s] %s", submission_id, source, line)


def _run_workflow(submission: Submission) -> list[tuple[str, bytes]]:
    """Run a Submission's Workflow on its Raw Files and return the Records it wrote.

    This must not be called inside a database transaction, as a run can be long.

    Args:
        submission: The Submission being processed, which has a Workflow.

    Returns:
        The name and content of the file of candidate Records the Workflow wrote.

    Raises:
        ValidationError: If the Workflow rejected the data: it exited with a
            non-zero code after writing `errors.txt`.
        WorkflowFailedError: If the image couldn't be pulled, or already has output
            files, or the Workflow exited with a non-zero code without writing
            `errors.txt`, or exited successfully without writing `records.jsonl`.
        ValueError: If the Submission has no Workflow.
    """
    workflow = submission.workflow
    if workflow is None:
        raise ValueError(f"Submission {submission.pk} has no Workflow.")
    logger.info(
        "Submission %s: running Workflow %s (%s).",
        submission.pk,
        workflow.name,
        workflow.image,
    )
    inputs = [(raw.name, raw.file) for raw in submission.raw_files.order_by("name")]
    try:
        result = run_workflow(workflow.image, inputs)
    except (ImagePullError, OutputNotEmptyError) as error:
        raise WorkflowFailedError(str(error)) from error

    _log_run(submission.pk, result)
    return _interpret_result(result)


def _log_run(submission_id: int, result: WorkflowResult) -> None:
    """Write what a Workflow printed, wrote to `errors.txt` and exited with to the log.

    Args:
        submission_id: Primary key of the Submission.
        result: What the Workflow run left behind.
    """
    _log_lines(submission_id, "output", result.output)
    if result.errors is not None:
        _log_lines(submission_id, "errors.txt", result.errors)
    logger.info(
        "Submission %s: Workflow exited with code %d.", submission_id, result.exit_code
    )


def _interpret_result(result: WorkflowResult) -> list[tuple[str, bytes]]:
    """Decide from what a Workflow left behind whether it succeeded.

    Args:
        result: What the Workflow run left behind.

    Returns:
        The name and content of the file of candidate Records, if the Workflow exited
        with code 0 and wrote `records.jsonl`. Any `errors.txt` is ignored then.

    Raises:
        ValidationError: If the Workflow exited with a non-zero code after writing
            `errors.txt`, meaning it rejected the data.
        WorkflowFailedError: If the Workflow exited with a non-zero code without
            writing `errors.txt`, or with code 0 without writing `records.jsonl`.
    """
    if result.exit_code != 0:
        if result.errors is None:
            raise WorkflowFailedError(
                f"The Workflow exited with code {result.exit_code} "
                "without writing errors.txt."
            )
        messages = result.errors.decode("utf-8", errors="replace").splitlines()
        raise ValidationError(
            f"The Workflow rejected the data (exit code {result.exit_code}). "
            + " ".join(messages),
            code="workflow_rejected",
        )
    if result.records is None:
        raise WorkflowFailedError(
            "The Workflow exited with code 0 but wrote no records.jsonl."
        )
    return [(WORKFLOW_RECORDS_NAME, result.records)]


def _check_file(
    schema: bool | dict[str, object], name: str, content: bytes
) -> list[dict[str, object]]:
    """Check the candidate Records in one file.

    Args:
        schema: The definition of the Submission's Registered Schema.
        name: The name of the file, whose extension says how to read it.
        content: The content of the file.

    Returns:
        The validated candidate Records in this file, or an empty list if the
        file holds no candidate Records.

    Raises:
        ValidationError: If the file fails format, JSON, or schema checks.
    """
    try:
        return check_candidate_records(schema, [(name, content)])
    except ValidationError as error:
        if error.code == "no_candidate_records":
            return []
        raise


def _store_submission_records(
    submission: Submission, files: Iterable[tuple[str, bytes]]
) -> int:
    """Validate files one by one and store their Records in batches.

    Runs inside a single database transaction so any validation error or
    unexpected failure rolls back batches that were already flushed. The files are
    read as the iterable is consumed, so a generator keeps only one in memory.

    Args:
        submission: The Submission being processed.
        files: The name and content of each file of candidate Records.

    Returns:
        The total number of Records stored.

    Raises:
        ValidationError: If any file fails validation or all files together hold no
            candidate Records.
    """
    pending_records: list[Record] = []
    total_records = 0

    with transaction.atomic():
        for name, content in files:
            candidates = _check_file(submission.schema.definition, name, content)
            for data in candidates:
                pending_records.append(
                    Record(
                        schema=submission.schema,
                        submission=submission,
                        data=data,
                    )
                )
                total_records += 1
                if len(pending_records) >= RECORD_BATCH_SIZE:
                    Record.objects.bulk_create(pending_records)
                    pending_records.clear()

        if total_records == 0:
            raise ValidationError(
                "The files hold no candidate Records.", code="no_candidate_records"
            )
        if pending_records:
            Record.objects.bulk_create(pending_records)
            pending_records.clear()

        submission.status = Submission.Status.ACCEPTED
        submission.save(update_fields=["status"])

    return total_records


@task()
def process_submission(submission_id: int) -> None:
    """Process a Submission in the background and store its candidate Records.

    Marks the Submission Running. If it has a Workflow, runs it on the Raw Files and
    takes its `records.jsonl` as the candidate Records. Otherwise the Raw Files are
    the candidate Records. Either way they are checked against the Submission's
    Registered Schema, and the Submission finishes with one of three outcomes:

    - Accepted: all candidate Records are valid and are stored in batches within
      one transaction, each linked to the Submission.
    - Rejected: the files, or the Workflow's `records.jsonl`, fail validation, there
      are no candidate Records, or the Workflow exited with a non-zero code after
      writing `errors.txt`. Nothing is stored.
    - Failed: the Workflow's image couldn't be pulled or already has output files, it
      exited with a non-zero code without writing `errors.txt`, it exited with code 0
      without writing `records.jsonl`, or something unexpected went wrong (for example
      a missing Raw File, Docker being unavailable or a database error). Nothing is
      stored.

    The Workflow runs outside any database transaction, as it can take a long time.

    Args:
        submission_id: Primary key of the Submission to process.
    """
    submission = Submission.objects.select_related("schema", "workflow").get(
        pk=submission_id
    )
    submission.status = Submission.Status.RUNNING
    submission.save(update_fields=["status"])

    try:
        files = (
            _read_raw_files(submission)
            if submission.workflow is None
            else _run_workflow(submission)
        )
        total_records = _store_submission_records(submission, files)
    except ValidationError as error:
        submission.status = Submission.Status.REJECTED
        submission.save(update_fields=["status"])
        logger.info(
            "Submission %s: rejected. %s", submission_id, " ".join(error.messages)
        )
    except WorkflowFailedError as error:
        submission.status = Submission.Status.FAILED
        submission.save(update_fields=["status"])
        logger.warning("Submission %s: failed. %s", submission_id, error)
    except Exception:
        submission.status = Submission.Status.FAILED
        submission.save(update_fields=["status"])
        logger.exception("Submission %s: failed unexpectedly.", submission_id)
    else:
        logger.info(
            "Submission %s: accepted (%d record(s) stored).",
            submission_id,
            total_records,
        )
