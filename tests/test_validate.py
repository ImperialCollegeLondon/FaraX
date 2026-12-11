import re

import pytest
from django.core.exceptions import ValidationError

from main.validate import validate_record, validate_workflow_image

VALID_DIGEST = "a" * 64


def test_validate_record_error(simple_jsonschema):
    """Raises Django ValidationError with a sane message."""
    instance = {"name": ""}
    with pytest.raises(
        ValidationError, match=re.escape("Field - $.name: '' should be non-empty")
    ):
        validate_record(instance, simple_jsonschema)


@pytest.mark.parametrize(
    "image",
    [
        f"ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:v1.2.3-rc1@sha256:{VALID_DIGEST}",
        f"registry.example.com:5000/org/sub/workflow:1.0@sha256:{VALID_DIGEST}",
        f"localhost:5000/my-workflow@sha256:{VALID_DIGEST}",
        f"some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"alpine:3.20@sha256:{VALID_DIGEST}",
        f"ghcr.io/org/my_workflow.v1@sha256:{'0123456789abcdef' * 4}",
    ],
)
def test_validate_workflow_image_accepts_digest_references(image):
    """Valid digest-pinned container image references are accepted."""
    validate_workflow_image(image)


@pytest.mark.parametrize(
    "image",
    [
        "",
        "   ",
        "ghcr.io/some-org/some-workflow",
        "ghcr.io/some-org/some-workflow:latest",
        "ghcr.io/some-org/some-workflow:v1.0",
        f"ghcr.io/some-org/some-workflow:@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:.v1@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow:{'a' * 129}@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow@sha256:{'a' * 63}",
        f"ghcr.io/some-org/some-workflow@sha256:{'a' * 65}",
        f"ghcr.io/some-org/some-workflow@sha256:{'A' * 64}",
        f"ghcr.io/some-org/some-workflow@sha256:{'g' * 64}",
        f"ghcr.io/some-org/some-workflow@sha512:{'a' * 128}",
        f"@sha256:{VALID_DIGEST}",
        f"ghcr.io/Some-Org/workflow@sha256:{VALID_DIGEST}",
        f" ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io/some-org/some-workflow@sha256:{VALID_DIGEST} ",
        f"ghcr.io/some-org/some workflow@sha256:{VALID_DIGEST}",
        f"ghcr.io//some-workflow@sha256:{VALID_DIGEST}",
    ],
)
def test_validate_workflow_image_rejects_invalid_references(image):
    """Non-digest, tagged, or malformed image references are rejected."""
    with pytest.raises(ValidationError) as excinfo:
        validate_workflow_image(image)

    assert excinfo.value.code == "invalid_image"
    assert "sha256" in excinfo.value.messages[0]
