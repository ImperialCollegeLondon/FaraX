# Huey with PostgreSQL storage runs Workflows in the background

Workflows run outside the web request, in a separate worker. We use [huey] with its
PostgreSQL storage (`PostgresHuey`), so the queue lives in the database FaraX already
has and no extra service (such as Redis) is needed. Local development without
PostgreSQL uses `SqliteHuey`, matching ADR 0002, and tests use huey's immediate mode.

Limits on a run (time, memory, CPUs) and the number of simultaneous runs are global
worker settings. The worker enforces the time limit by waiting for the Workflow container
and killing it when the limit is reached, keeping huey's own task `timeout` as a
backstop. Docker enforces memory and CPU limits. huey's `timeout` needs process workers
and doesn't stop the container by itself. Workflows are never retried automatically.

## Considered Options

- **Django's built-in tasks framework (`django.tasks`)**: rejected. Django provides no
  production worker, and the database backend (`django-tasks-db`) is in beta without
  confirmed support for Django 6.1.
- **huey with Redis**: rejected for now because it adds a service to every deployment.
- **huey with SQLite or file storage in production**: rejected because the storage
  would have to be shared between containers and doesn't suit managed hosting.
- **Celery**: rejected as too much infrastructure and configuration for the PoC.

## Consequences

huey keeps no lease on a running task. If the worker dies mid-run, its Submission stays
Running. For the PoC this is left to Admins to resolve.

[huey]: https://huey.readthedocs.io/
