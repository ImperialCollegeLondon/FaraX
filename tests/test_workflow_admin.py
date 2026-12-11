"""Tests for registering Workflows through Django Admin."""

from http import HTTPStatus

from django.contrib.auth.models import Permission
from django.urls import reverse

from main.models import RegisteredSchema, Workflow

VALID_IMAGE = f"ghcr.io/some-org/some-workflow@sha256:{'a' * 64}"
OTHER_IMAGE = f"ghcr.io/some-org/other-workflow@sha256:{'b' * 64}"

ADD_URL = reverse("admin:main_workflow_add")
LIST_URL = reverse("admin:main_workflow_changelist")


def form_errors(response):
    """The errors on the admin form rendered in a response."""
    return response.context["adminform"].form.errors.as_data()


def test_register_workflow_through_admin(superuser_client, simple_schema):
    """A valid Workflow can be registered through Django Admin."""
    response = superuser_client.post(
        reverse("admin:main_workflow_add"),
        {
            "name": "Parser v1",
            "image": VALID_IMAGE,
            "schema": simple_schema.pk,
        },
    )

    assert response.status_code == HTTPStatus.FOUND
    workflow = Workflow.objects.get()
    assert workflow.name == "Parser v1"
    assert workflow.image == VALID_IMAGE
    assert workflow.schema == simple_schema


def test_invalid_image_rejected_in_admin_form(superuser_client, simple_schema):
    """A tagged image reference is rejected with a clear error on the image field."""
    response = superuser_client.post(
        reverse("admin:main_workflow_add"),
        {
            "name": "Bad Workflow",
            "image": "ghcr.io/some-org/some-workflow:latest",
            "schema": simple_schema.pk,
        },
    )

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["image"]] == ["invalid_image"]
    assert not Workflow.objects.exists()


def test_change_view_shows_image_and_schema_read_only(superuser_client, simple_schema):
    """The change page shows image and schema read-only with no inputs to edit them."""
    workflow = Workflow.objects.create(
        name="Parser v1", image=VALID_IMAGE, schema=simple_schema
    )

    response = superuser_client.get(
        reverse("admin:main_workflow_change", args=[workflow.pk])
    )

    assert response.status_code == HTTPStatus.OK
    assert VALID_IMAGE.encode() in response.content
    assert simple_schema.name.encode() in response.content
    assert b'name="image"' not in response.content
    assert b'name="schema"' not in response.content


def test_change_view_renames_and_ignores_posted_image_and_schema(
    superuser_client, simple_schema
):
    """Renaming works; posted image and schema values do not change the stored ones."""
    other_schema = RegisteredSchema.objects.create(name="Other", definition={})
    workflow = Workflow.objects.create(
        name="Parser v1", image=VALID_IMAGE, schema=simple_schema
    )

    response = superuser_client.post(
        reverse("admin:main_workflow_change", args=[workflow.pk]),
        {
            "name": "Parser v1 (renamed)",
            "image": OTHER_IMAGE,
            "schema": other_schema.pk,
        },
    )

    assert response.status_code == HTTPStatus.FOUND
    workflow.refresh_from_db()
    assert workflow.name == "Parser v1 (renamed)"
    assert workflow.image == VALID_IMAGE
    assert workflow.schema == simple_schema


def test_delete_workflow_through_admin(superuser_client, simple_schema):
    """A Workflow can be deleted through Django Admin."""
    workflow = Workflow.objects.create(
        name="Parser v1", image=VALID_IMAGE, schema=simple_schema
    )

    response = superuser_client.post(
        reverse("admin:main_workflow_delete", args=[workflow.pk]), {"post": "yes"}
    )

    assert response.status_code == HTTPStatus.FOUND
    assert not Workflow.objects.exists()


def test_schema_deletion_blocked_in_admin_when_workflows_exist(
    superuser_client, simple_schema
):
    """Django Admin refuses to delete a RegisteredSchema that has Workflows."""
    Workflow.objects.create(name="Parser v1", image=VALID_IMAGE, schema=simple_schema)

    response = superuser_client.post(
        reverse("admin:main_registeredschema_delete", args=[simple_schema.pk]),
        {"post": "yes"},
    )

    assert response.status_code == HTTPStatus.OK
    assert RegisteredSchema.objects.filter(pk=simple_schema.pk).exists()


def test_group_admin_can_view_add_change_and_delete_workflows(
    client, group_admin, simple_schema
):
    """Members of the Admin group have full CRUD access to Workflows."""
    client.force_login(group_admin)

    assert client.get(LIST_URL).status_code == HTTPStatus.OK
    add_response = client.post(
        ADD_URL,
        {"name": "Parser v1", "image": VALID_IMAGE, "schema": simple_schema.pk},
    )
    assert add_response.status_code == HTTPStatus.FOUND
    workflow = Workflow.objects.get()

    change_url = reverse("admin:main_workflow_change", args=[workflow.pk])
    assert client.get(change_url).status_code == HTTPStatus.OK
    assert (
        client.post(change_url, {"name": "Parser v2"}).status_code == HTTPStatus.FOUND
    )
    workflow.refresh_from_db()
    assert workflow.name == "Parser v2"

    delete_url = reverse("admin:main_workflow_delete", args=[workflow.pk])
    assert client.post(delete_url, {"post": "yes"}).status_code == HTTPStatus.FOUND
    assert not Workflow.objects.exists()


def test_anonymous_redirected_to_login(client, simple_schema):
    """Anonymous users cannot reach the workflow admin pages."""
    for method in (client.get, client.post):
        response = method(ADD_URL)
        assert response.status_code == HTTPStatus.FOUND
        assert reverse("admin:login") in response["Location"]
    assert not Workflow.objects.exists()


def test_non_staff_cannot_access_workflows(client, django_user_model, simple_schema):
    """Logged-in non-staff users cannot reach the workflow admin pages."""
    user = django_user_model.objects.create_user(username="u")
    user.user_permissions.set(Permission.objects.filter(codename__contains="workflow"))
    client.force_login(user)

    assert client.get(LIST_URL).status_code == HTTPStatus.FOUND
    assert (
        client.post(
            ADD_URL,
            {"name": "Parser v1", "image": VALID_IMAGE, "schema": simple_schema.pk},
        ).status_code
        == HTTPStatus.FOUND
    )
    assert not Workflow.objects.exists()


def test_staff_without_permission_forbidden(staff_client, simple_schema):
    """Staff without workflow permissions get 403 on all workflow admin URLs."""
    workflow = Workflow.objects.create(
        name="Parser v1", image=VALID_IMAGE, schema=simple_schema
    )
    change_url = reverse("admin:main_workflow_change", args=[workflow.pk])
    delete_url = reverse("admin:main_workflow_delete", args=[workflow.pk])

    assert staff_client.get(LIST_URL).status_code == HTTPStatus.FORBIDDEN
    assert staff_client.get(ADD_URL).status_code == HTTPStatus.FORBIDDEN
    assert (
        staff_client.post(
            ADD_URL,
            {"name": "Other", "image": OTHER_IMAGE, "schema": simple_schema.pk},
        ).status_code
        == HTTPStatus.FORBIDDEN
    )
    assert staff_client.get(change_url).status_code == HTTPStatus.FORBIDDEN
    assert (
        staff_client.post(delete_url, {"post": "yes"}).status_code
        == HTTPStatus.FORBIDDEN
    )
    assert Workflow.objects.count() == 1
