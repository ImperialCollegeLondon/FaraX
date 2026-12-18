import pytest
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError

from main.models import Record, RegisteredSchema, Submission

DATA = {"name": "Sample", "density": 1.23}


def test_record_valid(simple_schema):
    """A record with valid data against the schema should save successfully."""
    record = Record.objects.create(schema=simple_schema, data=DATA)
    assert record.pk is not None
    assert record.submission is None


@pytest.mark.parametrize("key,value", [("name", ""), ("density", "not a number")])
def test_record_invalid_value(key, value, simple_schema):
    """A record with an invalid name should raise a ValidationError."""
    data = DATA | {key: value}
    record = Record(schema=simple_schema, data=data)
    with pytest.raises(ValidationError):
        record.save()


def test_schema_with_records_cannot_be_deleted(simple_schema):
    """A schema referenced by a record is protected from deletion."""
    Record.objects.create(schema=simple_schema, data=DATA)
    with pytest.raises(ProtectedError):
        simple_schema.delete()
    assert RegisteredSchema.objects.filter(pk=simple_schema.pk).exists()


def test_submission_with_records_cannot_be_deleted(simple_schema):
    """A submission referenced by a record is protected from deletion."""
    submission = Submission.objects.create(schema=simple_schema)
    record = Record.objects.create(
        schema=simple_schema, submission=submission, data=DATA
    )
    assert record.submission == submission
    with pytest.raises(ProtectedError):
        submission.delete()
    assert Submission.objects.filter(pk=submission.pk).exists()
