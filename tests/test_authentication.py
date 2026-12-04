"""Tests for local application authentication."""

from http import HTTPStatus

from django.urls import reverse


def test_home_requires_login(client):
    """The logged-in page redirects anonymous visitors to sign-in."""
    response = client.get(reverse("home"))

    assert response.status_code == HTTPStatus.FOUND
    assert response["Location"].startswith(reverse("login"))


def test_home_hides_admin_link_from_normal_user(client, django_user_model):
    """A non-staff user sees the logged-in page without an Admin link."""
    user = django_user_model.objects.create_user(username="alice")
    client.force_login(user)

    response = client.get(reverse("home"))

    assert response.status_code == HTTPStatus.OK
    assert b"You are logged in" in response.content
    assert b"Open the admin view" not in response.content


def test_home_shows_admin_link_to_admin(client, group_admin):
    """An Admin sees a link to the Django Admin view."""
    client.force_login(group_admin)

    response = client.get(reverse("home"))

    assert response.status_code == HTTPStatus.OK
    assert b"Open the admin view" in response.content
    assert reverse("admin:index").encode() in response.content


def test_successsful_authentication(client, django_user_model):
    """Successful sign-in authenticates the user and keeps a safe destination."""
    django_user_model.objects.create_user(username="alice", password="secret")
    destination = reverse("admin:main_user_changelist")

    response = client.post(
        reverse("login"),
        {"username": "alice", "password": "secret", "next": destination},
    )

    assert response.status_code == HTTPStatus.FOUND
    assert response["Location"] == destination
    assert client.session["_auth_user_id"]


def test_invalid_login_does_not_authenticate(client, django_user_model):
    """Invalid credentials leave the visitor signed out."""
    django_user_model.objects.create_user(username="alice", password="secret")

    response = client.post(
        reverse("login"), {"username": "alice", "password": "incorrect"}
    )

    assert response.status_code == HTTPStatus.OK
    assert b"incorrect" in response.content
    assert "_auth_user_id" not in client.session


def test_succesful_logout(client, django_user_model):
    """Test logout renders the logged-out state."""
    user = django_user_model.objects.create_user(username="alice", password="secret")
    client.force_login(user)

    response = client.post(reverse("logout"))

    assert response.status_code == HTTPStatus.OK
    assert b"Signed out" in response.content
    assert b"Sign in again" in response.content
    assert "_auth_user_id" not in client.session


def test_password_change_requires_login(client):
    """Anonymous visitors are redirected to sign-in."""
    response = client.get(reverse("password_change"))

    assert response.status_code == HTTPStatus.FOUND
    assert response["Location"].startswith(reverse("login"))


def test_password_change_succeeds(client, django_user_model):
    """A new password works, the old one does not, and the user stays signed in."""
    user = django_user_model.objects.create_user(
        username="alice", password="old-Pass-123"
    )
    client.force_login(user)

    response = client.post(
        reverse("password_change"),
        {
            "old_password": "old-Pass-123",
            "new_password1": "new-Pass-456!x",
            "new_password2": "new-Pass-456!x",
        },
    )

    assert response.status_code == HTTPStatus.FOUND
    assert response["Location"] == reverse("home")
    home = client.get(reverse("home"))
    assert home.status_code == HTTPStatus.OK
    assert b"Your password has been changed." in home.content
    client.logout()
    assert not client.login(username="alice", password="old-Pass-123")
    assert client.login(username="alice", password="new-Pass-456!x")
