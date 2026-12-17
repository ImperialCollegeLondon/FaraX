# Django Ninja for the API

FaraX needs an HTTP API so that scripts can submit data (A05), and later possibly so
that other components can use it. We build it with [Django Ninja], mounted at
`/api/v1/`. It produces an OpenAPI specification and interactive documentation from
the code, without extra work, and describes requests and responses with type hints
(Pydantic), which suits FaraX's strict typing. It runs inside the existing Django
project, so it uses the same models, permissions and settings as Django Admin.

## Considered Options

- **Django REST Framework**: rejected. It is more widely used, but its OpenAPI support
  needs a third-party package (such as `drf-spectacular`), and its serializers and
  viewsets are more machinery than a handful of endpoints need.
- **Plain Django views**: rejected because we would have to write and maintain the
  OpenAPI specification by hand.

## Consequences

- Clients will depend on the shape of the API, so changes to it must be made carefully,
  with a new version under `/api/v2/` if existing clients would break.
- For the PoC, clients log in with their FaraX username and password using HTTP Basic
  authentication. This is a stopgap that needs nothing new in the database; a safer
  method, such as API tokens, must replace it for the MVP (see the
  [API design](../developer/api.md#logging-in)).

[Django Ninja]: https://django-ninja.dev/
