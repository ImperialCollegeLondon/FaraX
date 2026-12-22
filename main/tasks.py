"""Background tasks for the main app."""

import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from huey.contrib.djhuey import task

from .models import RawFile, Record, Submission
from .validate import check_candidate_records

logger = logging.getLogger(__name__)

RECORD_BATCH_SIZE = 1000
"""Maximum number of Record rows buffered before flushing with `bulk_create`."""


def _check_raw_file(
    schema: bool | dict[str, object], raw_file: RawFile
) -> list[dict[str, object]]:
    """Read one Raw File from the File Store and check its candidate Records.

    Args:
        schema: The definition of the Submission's Registered Schema.
        raw_file: The Raw File to read and validate.

    Returns:
        The validated candidate Records in this file, or an empty list if the
        file holds no candidate Records.

    Raises:
        ValidationError: If the file fails format, JSON, or schema checks.
    """
    with raw_file.file.open("rb") as stored:
        content = stored.read()
    try:
        return check_candidate_records(schema, [(raw_file.name, content)])
    except ValidationError as error:
        if error.code == "no_candidate_records":
            return []
        raise


def _store_submission_records(submission: Submission) -> int:
    """Validate a Submission's Raw Files one by one and store Records in batches.

    Runs inside a single database transaction so any validation error or
    unexpected failure rolls back batches that were already flushed.

    Args:
        submission: The Submission being processed.

    Returns:
        The total number of Records stored.

    Raises:
        ValidationError: If any Raw File fails validation or all Raw Files
            together hold no candidate Records.
    """
    pending_records: list[Record] = []
    total_records = 0

    with transaction.atomic():
        for raw_file in submission.raw_files.iterator():
            candidates = _check_raw_file(submission.schema.definition, raw_file)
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


def _delete_raw_files(submission: Submission) -> None:
    """Delete a Submission's Raw Files from the File Store, keeping their names.

    The `RawFile` rows stay, with their `name`, but their `file` is cleared.

    A file that cannot be deleted is logged and skipped, so cleaning up never
    changes the outcome of the Submission.

    Args:
        submission: The Rejected or Failed Submission whose Raw Files to remove.
    """
    for raw_file in submission.raw_files.all():
        try:
            raw_file.file.delete(save=True)
        except Exception:
            logger.exception(
                "Could not delete Raw File %s from the File Store.", raw_file.pk
            )


@task()
def process_submission(submission_id: int) -> None:
    """Process a Submission in the background and store its candidate Records.

    Marks the Submission Running, checks its Raw Files one by one against the
    Submission's Registered Schema, and finishes with one of three outcomes:

    - Accepted: all candidate Records are stored in batches within one
      transaction, each linked to the Submission.
    - Rejected: the files fail validation; nothing is stored.
    - Failed: an unexpected error occurred (for example a missing Raw File or a
      database error); nothing is stored.

    The Raw Files of Rejected and Failed Submissions are deleted once the
    Submission finishes; those of Accepted Submissions are kept.

    Args:
        submission_id: Primary key of the Submission to process.
    """
    submission = Submission.objects.select_related("schema").get(pk=submission_id)
    if submission.status != Submission.Status.PENDING:
        logger.warning(
            "Submission %s status is '%s'. Must be 'pending'. Exiting.",
            submission_id,
            submission.status,
        )
        return
    submission.status = Submission.Status.RUNNING
    submission.save(update_fields=["status"])

    try:
        total_records = _store_submission_records(submission)
    except ValidationError as error:
        submission.status = Submission.Status.REJECTED
        submission.save(update_fields=["status"])
        logger.info(
            "Submission %s rejected: %s",
            submission_id,
            " ".join(error.messages),
        )
        _delete_raw_files(submission)
    except Exception:
        submission.status = Submission.Status.FAILED
        submission.save(update_fields=["status"])
        logger.exception("Submission %s failed unexpectedly.", submission_id)
        _delete_raw_files(submission)
    else:
        logger.info(
            "Submission %s accepted (%d record(s) stored).",
            submission_id,
            total_records,
        )
