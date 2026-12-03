import re

import pytest
from django.core.exceptions import ValidationError

from main.validate import validate_record


def test_validate_record_error(simple_jsonschema):
    """Raises Django ValidationError with a sane message."""
    instance = {"name": ""}
    with pytest.raises(
        ValidationError, match=re.escape("Field - $.name: '' should be non-empty")
    ):
        validate_record(instance, simple_jsonschema)
