"""Shared fixtures for the test suite."""

import pytest
from django.contrib.auth.models import Group

from main.models import RegisteredSchema, Workflow


@pytest.fixture(autouse=True)
def run_huey():
    """Run background tasks straight away, without a worker."""
    from huey.contrib.djhuey import HUEY

    HUEY.immediate = True
    yield HUEY
    HUEY.immediate = False


@pytest.fixture(autouse=True)
def no_real_docker(monkeypatch):
    """Stop any test reaching a real Docker daemon.

    Tests of the runner replace this with a mock of `docker.from_env`, which works
    because it is patched after this autouse fixture has run.
    """
    from main import workflow_runner

    def refuse():
        raise RuntimeError("Tests must not use a real Docker daemon; mock it instead")

    monkeypatch.setattr(workflow_runner.docker, "from_env", refuse)


@pytest.fixture
def superuser_client(client, django_user_model):
    """A client logged in as a superuser."""
    user = django_user_model.objects.create_superuser(username="root")
    client.force_login(user)
    return client


@pytest.fixture
def staff_user(django_user_model):
    """An active staff user with no permissions."""
    return django_user_model.objects.create_user(username="staff", is_staff=True)


@pytest.fixture
def staff_client(client, staff_user):
    """A client logged in as `staff_user`."""
    client.force_login(staff_user)
    return client


@pytest.fixture
def group_admin(django_user_model):
    """A staff user in the Admin group who is not a superuser."""
    user = django_user_model.objects.create_user(
        username="admin", password="secret", is_staff=True
    )
    user.groups.add(Group.objects.get(name="Admin"))
    return user


@pytest.fixture
def simple_jsonschema():
    """A simple JSON schema for testing."""
    return {
        "type": "object",
        "minimum": 1.5,
        "properties": {
            "name": {"type": "string", "minLength": 1},
            "density": {"type": "number"},
        },
        "required": ["name"],
    }


@pytest.fixture
def simple_schema(simple_jsonschema, db):
    """A simple RegisteredSchema for testing."""
    return RegisteredSchema.objects.create(name="Simple", definition=simple_jsonschema)


@pytest.fixture
def workflow(simple_schema):
    """A Workflow registered for `simple_schema`."""
    return Workflow.objects.create(
        name="Parser v1",
        image=f"ghcr.io/some-org/some-workflow@sha256:{'a' * 64}",
        schema=simple_schema,
    )
