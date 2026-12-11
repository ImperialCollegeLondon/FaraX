# huey for background tasks, queued in the database

FaraX processes work outside the web request that creates it. For example, a Submission
is saved as Pending when it is created and a background worker later picks it up and
processes it. The worker is built on [huey](https://huey.readthedocs.io/). huey keeps its queue in the database FaraX already
uses: PostgreSQL when `POSTGRES_DB` is set, otherwise a SQLite file (see
[ADR 0002](0002-postgresql-with-sqlite-for-local-development.md)). The worker is a Docker Compose service using the same image
and settings as the web service, and it shares the File Store volume.

Tests use huey's immediate mode, which runs tasks straight away without a worker.

## Consequences

- With PostgreSQL, the queue tables are created by `manage.py create_huey_tables`, not
  by huey on import, so Django commands such as `check` don't need a database. The `web`
  and `worker` services both run it on start, so the tables exist whichever starts first.
