"""Tests for registering schemas through Django Admin."""

import urllib.request
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from main.models import RegisteredSchema

SCHEMA = b'{"type": "object", "minimum": 1.5, "properties": {"a": {"type": "string"}}}'


ADD_URL = reverse("admin:main_registeredschema_add")
LIST_URL = reverse("admin:main_registeredschema_changelist")


def form_errors(response):
    """The errors on the admin form rendered in a response."""
    return response.context["adminform"].form.errors.as_data()


def upload(name, content=SCHEMA):
    """Build add-form data for a schema upload."""
    return {"name": name, "file": SimpleUploadedFile("s.json", content)}


def grant(user, *codenames):
    """Give a user the registered schema permissions with the given codenames."""
    user.user_permissions.set(
        Permission.objects.filter(
            content_type__app_label="main", codename__in=codenames
        )
    )


def test_upload_stores_parsed_json(superuser_client):
    """A valid upload creates a registration whose definition round-trips."""
    response = superuser_client.post(ADD_URL, upload("Co"))

    assert response.status_code == HTTPStatus.FOUND
    schema = RegisteredSchema.objects.get()
    assert schema.name == "Co"
    assert schema.definition == {
        "type": "object",
        "minimum": 1.5,
        "properties": {"a": {"type": "string"}},
    }


def test_change_view_shows_definition_read_only(superuser_client):
    """The change page shows the definition but has no input to edit it."""
    schema = RegisteredSchema.objects.create(name="Co", definition={"type": "string"})

    response = superuser_client.get(
        reverse("admin:main_registeredschema_change", args=[schema.pk])
    )

    assert response.status_code == HTTPStatus.OK
    assert b"&quot;type&quot;: &quot;string&quot;" in response.content
    assert b'name="definition"' not in response.content
    assert b'name="file"' not in response.content


def test_invalid_json_gives_error_and_creates_nothing(superuser_client):
    """A file that is not JSON is reported and nothing is registered."""
    response = superuser_client.post(ADD_URL, upload("Bad", b"{not json"))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["invalid_json"]
    assert not RegisteredSchema.objects.exists()


def test_non_utf8_file_gives_error(superuser_client):
    """A file that is not UTF-8 text is reported."""
    response = superuser_client.post(ADD_URL, upload("Bad", b"\xff\xfe\x00"))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["invalid_json"]
    assert not RegisteredSchema.objects.exists()


def test_null_file_gives_error_and_creates_nothing(superuser_client):
    """A file containing JSON null is reported rather than failing on save."""
    response = superuser_client.post(ADD_URL, upload("Null", b"null"))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["null_schema"]
    assert not RegisteredSchema.objects.exists()


def messages_shown(response):
    """The text of the messages shown on a page reached by following a redirect."""
    return [str(message) for message in response.context["messages"]]


def test_declared_draft_2020_12_accepted_without_notice(superuser_client):
    """A schema declaring Draft 2020-12 is registered with no draft notice."""
    content = b'{"$schema": "https://json-schema.org/draft/2020-12/schema"}'

    response = superuser_client.post(ADD_URL, upload("Co", content), follow=True)

    assert RegisteredSchema.objects.filter(name="Co").exists()
    assert not any("$schema" in message for message in messages_shown(response))


def test_missing_schema_keyword_assumes_2020_12_and_tells_user(superuser_client):
    """Without `$schema`, the upload is registered and the user is told."""
    response = superuser_client.post(ADD_URL, upload("Co"), follow=True)

    assert RegisteredSchema.objects.filter(name="Co").exists()
    assert any(
        "did not declare $schema" in message and "Draft 2020-12" in message
        for message in messages_shown(response)
    )


@pytest.mark.parametrize(
    "declared",
    [
        b'"http://json-schema.org/draft-07/schema#"',
        b'"https://example.com/my-schema"',
    ],
)
def test_other_declared_draft_rejected(superuser_client, declared):
    """Any `$schema` other than Draft 2020-12 is rejected rather than guessed."""
    content = b'{"$schema": ' + declared + b"}"

    response = superuser_client.post(ADD_URL, upload("Bad", content))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["unsupported_draft"]
    assert not RegisteredSchema.objects.exists()


@pytest.mark.parametrize("content", [b"true", b"false"])
def test_boolean_schemas_accepted(superuser_client, content):
    """`true` and `false` are valid Draft 2020-12 schemas."""
    response = superuser_client.post(ADD_URL, upload("Co", content))

    assert response.status_code == HTTPStatus.FOUND
    assert RegisteredSchema.objects.get().definition is (content == b"true")


@pytest.mark.parametrize("content", [b'{"type": "banana"}', b"[]"])
def test_invalid_schema_rejected(superuser_client, content):
    """JSON that is not a valid Draft 2020-12 schema is rejected."""
    response = superuser_client.post(ADD_URL, upload("Bad", content))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["invalid_schema"]
    assert not RegisteredSchema.objects.exists()


def test_invalid_schema_error_says_where_and_why(superuser_client):
    """The error names the location of the problem and what is wrong."""
    content = b'{"properties": {"a": {"type": "banana"}}}'

    response = superuser_client.post(ADD_URL, upload("Bad", content))

    [message] = form_errors(response)["file"][0].messages
    assert "$.properties.a.type" in message
    assert "banana" in message


@pytest.mark.parametrize(
    "content",
    [
        b'{"type": "object", "type": "string"}',
        b'{"properties": {"a": {"type": "string", "type": "number"}}}',
    ],
)
def test_duplicate_keys_rejected_at_any_depth(superuser_client, content):
    """A key repeated within one object is rejected, however deeply nested."""
    response = superuser_client.post(ADD_URL, upload("Bad", content))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["duplicate_key"]
    assert not RegisteredSchema.objects.exists()


@pytest.mark.parametrize("number", [b"NaN", b"Infinity", b"-Infinity"])
def test_nan_and_infinity_rejected(superuser_client, number):
    """Numbers that PostgreSQL cannot store are rejected before saving."""
    content = b'{"maximum": ' + number + b"}"

    response = superuser_client.post(ADD_URL, upload("Bad", content))

    assert response.status_code == HTTPStatus.OK
    [error] = form_errors(response)["file"]
    assert error.code == "non_standard_number"
    assert number.decode() in error.messages[0]
    assert not RegisteredSchema.objects.exists()


def test_references_accepted_without_fetching(superuser_client, monkeypatch):
    """Local and remote `$ref`s are allowed and nothing is fetched."""

    def no_network(*args, **kwargs):
        raise AssertionError("registration tried to fetch a URL")

    # The only way the jsonschema library fetches a remote reference.
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    content = (
        b'{"$defs": {"id": {"type": "string"}}, "properties": {'
        b'"a": {"$ref": "#/$defs/id"}, '
        b'"b": {"$ref": "https://example.com/remote.json"}}}'
    )

    response = superuser_client.post(ADD_URL, upload("Co", content))

    assert response.status_code == HTTPStatus.FOUND
    assert RegisteredSchema.objects.filter(name="Co").exists()


def test_name_is_trimmed(superuser_client):
    """Surrounding whitespace is removed from the name."""
    superuser_client.post(ADD_URL, upload("  Co  "))

    assert RegisteredSchema.objects.get().name == "Co"


def test_blank_name_rejected(superuser_client):
    """A whitespace-only name is rejected."""
    response = superuser_client.post(ADD_URL, upload("   "))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["name"]] == ["required"]
    assert not RegisteredSchema.objects.exists()


def test_name_length_limit_applies_after_trimming(superuser_client):
    """255 characters plus padding is accepted; 256 characters is not."""
    superuser_client.post(ADD_URL, upload(" " + "a" * 255 + " "))
    response = superuser_client.post(ADD_URL, upload("b" * 256))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["name"]] == ["max_length"]
    assert list(RegisteredSchema.objects.values_list("name", flat=True)) == ["a" * 255]


def test_names_unique_but_case_sensitive(superuser_client):
    """`Co` and `CO` can coexist but an exact duplicate cannot."""
    superuser_client.post(ADD_URL, upload("Co"))
    superuser_client.post(ADD_URL, upload("CO"))
    response = superuser_client.post(ADD_URL, upload("Co"))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["name"]] == ["unique"]
    assert sorted(RegisteredSchema.objects.values_list("name", flat=True)) == [
        "CO",
        "Co",
    ]


def test_anonymous_redirected_to_login(client, db):
    """Anonymous users cannot reach the schema pages."""
    for method in (client.get, client.post):
        response = method(ADD_URL)
        assert response.status_code == HTTPStatus.FOUND
        assert reverse("admin:login") in response["Location"]
    assert not RegisteredSchema.objects.exists()


def test_non_staff_redirected_to_login(client, django_user_model):
    """Logged-in non-staff users cannot reach the schema pages."""
    user = django_user_model.objects.create_user(username="u")
    user.user_permissions.set(
        Permission.objects.filter(codename__contains="registered")
    )
    client.force_login(user)

    assert client.get(LIST_URL).status_code == HTTPStatus.FOUND
    assert client.post(ADD_URL, upload("Co")).status_code == HTTPStatus.FOUND
    assert not RegisteredSchema.objects.exists()


def test_staff_without_permission_forbidden(staff_client):
    """Staff without schema permissions get 403 on direct URLs."""
    schema = RegisteredSchema.objects.create(name="Co", definition={})
    change_url = reverse("admin:main_registeredschema_change", args=[schema.pk])

    assert staff_client.get(LIST_URL).status_code == HTTPStatus.FORBIDDEN
    assert staff_client.get(ADD_URL).status_code == HTTPStatus.FORBIDDEN
    assert staff_client.post(ADD_URL, upload("X")).status_code == HTTPStatus.FORBIDDEN
    assert staff_client.get(change_url).status_code == HTTPStatus.FORBIDDEN
    assert RegisteredSchema.objects.count() == 1


def test_staff_with_add_permission_can_register(staff_user, staff_client):
    """Staff with the add permission can register a schema."""
    grant(staff_user, "add_registeredschema", "view_registeredschema")

    response = staff_client.post(ADD_URL, upload("Co"))

    assert response.status_code == HTTPStatus.FOUND
    assert RegisteredSchema.objects.filter(name="Co").exists()


def test_staff_with_view_permission_only_cannot_add(staff_user, staff_client):
    """Staff with only view permission can inspect but not register."""
    grant(staff_user, "view_registeredschema")
    schema = RegisteredSchema.objects.create(name="Co", definition={"a": 1})
    change_url = reverse("admin:main_registeredschema_change", args=[schema.pk])

    assert staff_client.get(change_url).status_code == HTTPStatus.OK
    assert staff_client.get(ADD_URL).status_code == HTTPStatus.FORBIDDEN
    assert staff_client.post(ADD_URL, upload("X")).status_code == HTTPStatus.FORBIDDEN
    assert RegisteredSchema.objects.count() == 1


def padded_schema(size):
    """A valid JSON schema file padded with spaces to exactly `size` bytes."""
    return b"{}" + b" " * (size - 2)


def test_upload_at_size_limit_accepted(superuser_client):
    """A file of exactly the default limit of 512,000 bytes is registered."""
    response = superuser_client.post(ADD_URL, upload("Co", padded_schema(512_000)))

    assert response.status_code == HTTPStatus.FOUND
    assert RegisteredSchema.objects.filter(name="Co").exists()


def test_upload_over_size_limit_rejected(superuser_client):
    """A file one byte over the default limit is reported and nothing is saved."""
    response = superuser_client.post(ADD_URL, upload("Co", padded_schema(512_001)))

    assert response.status_code == HTTPStatus.OK
    assert [e.code for e in form_errors(response)["file"]] == ["too_large"]
    assert b"512,000 bytes" in response.content
    assert not RegisteredSchema.objects.exists()


def test_configured_size_limit_respected(superuser_client, settings):
    """A non-default limit accepts files up to it and rejects larger ones."""
    settings.SCHEMA_UPLOAD_MAX_BYTES = 10
    superuser_client.post(ADD_URL, upload("Fits", padded_schema(10)))
    response = superuser_client.post(ADD_URL, upload("Over", padded_schema(11)))

    assert [e.code for e in form_errors(response)["file"]] == ["too_large"]
    assert list(RegisteredSchema.objects.values_list("name", flat=True)) == ["Fits"]


def test_change_view_renames_and_ignores_posted_definition(superuser_client):
    """Renaming works; a posted definition does not change the stored one."""
    schema = RegisteredSchema.objects.create(name="Co", definition={"type": "string"})

    response = superuser_client.post(
        reverse("admin:main_registeredschema_change", args=[schema.pk]),
        {"name": "Cobalt", "definition": '{"type": "number"}'},
    )

    assert response.status_code == HTTPStatus.FOUND
    schema.refresh_from_db()
    assert schema.name == "Cobalt"
    assert schema.definition == {"type": "string"}


def test_deleted_name_can_be_reused_with_new_identifier(superuser_client):
    """After deletion the name can be registered again under a new identifier."""
    old = RegisteredSchema.objects.create(name="Co", definition={"type": "string"})

    response = superuser_client.post(
        reverse("admin:main_registeredschema_delete", args=[old.pk]), {"post": "yes"}
    )
    assert response.status_code == HTTPStatus.FOUND
    assert not RegisteredSchema.objects.exists()

    superuser_client.post(ADD_URL, upload("Co"))

    assert RegisteredSchema.objects.get(name="Co").pk != old.pk
