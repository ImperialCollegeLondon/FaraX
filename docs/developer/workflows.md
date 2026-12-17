# Proposed Workflow and Submission design

!!! note
This is the agreed design for
[A04](https://github.com/ImperialCollegeLondon/FaraX/issues/4). Only parts of it are
implemented so far; the [Architecture](architecture.md) page describes what exists.
Terms such as Workflow, Submission, candidate Record, Accepted,
Rejected and Failed are defined in the glossary (`GLOSSARY.md`).

## Overview

An Admin makes a Submission in Django Admin by choosing a Registered Schema, optionally
one of that schema's Workflows, and one or more files. A background worker runs the
Workflow, if any, and FaraX validates the resulting candidate Records against the
schema. The Submission is accepted or rejected as a whole.

```mermaid
flowchart TD
    A[Admin creates Submission in Django Admin: schema + optional Workflow + files] --> B[Raw Files saved to File Store, status Pending]
    B --> C[huey task enqueued on commit, PostgresHuey]
    C --> D[Worker: status Running]
    D -->|no Workflow| V
    D -->|Workflow| E[Pull public image by digest, run with no network, global time/memory/CPU limits]
    E -->|exit 0 + records.jsonl| V[FaraX validates every candidate Record against the Registered Schema]
    E -->|non-zero + errors.txt| R[Rejected]
    E -->|non-zero, missing output, timeout, pull error| F[Failed]
    V -->|all valid, at least one| OK[Accepted: Records stored in one transaction, linked to Submission]
    V -->|any invalid or none| R
    R --> X[Raw Files deleted]
    F --> X
```

## Workflows

A Workflow is a container image, recorded by its digest
(`<registry>/<name>@sha256:<64 hex digits>`), so it can be written in any language and
carries its own dependencies (see
[ADR 0005](../adr/0005-workflows-as-container-images.md)). Its source code can live
anywhere, as long as the image is public for the PoC. Private registries are deferred.

Admins register Workflows in Django Admin with a name, the image reference and exactly
one Registered Schema. A schema can have many Workflows. Registration only checks the
format of the image reference; it doesn't pull the image. As with
[ADR 0004](../adr/0004-immutable-registered-schemas.md), the image and schema can't be
changed after registration, and a Workflow can only be deleted while no Submission uses
it.

## Workflow contract

The contract uses only files and an exit code, so it doesn't depend on where the
container runs:

- The Submission's files are placed read-only in `/input` with their original names.
  A Submission can't contain two files with the same name.
- The Workflow writes its candidate Records to `/output/records.jsonl`, one JSON object
  per line ([JSON Lines](https://jsonlines.org/)).
- Exit code `0` means success. To reject the data, the Workflow writes plain-text
  messages, one per line, to `/output/errors.txt` and exits with a non-zero code. Each
  line becomes a Rejection Reason shown to the Submitter, so it should say where the
  problem is in the input, such as the file name and row.
- The Workflow has no network access and never talks to the database, the File Store,
  FaraX's API or the Docker daemon.

The outcome is decided as follows:

| Workflow result                                               | Submission outcome |
| ------------------------------------------------------------- | ------------------ |
| Exit `0` and `records.jsonl` passes validation                | Accepted           |
| Exit `0` and any candidate Record fails validation            | Rejected           |
| Exit `0` and `records.jsonl` is empty                         | Rejected           |
| Exit `0` and `records.jsonl` is missing                       | Failed             |
| Non-zero exit with `errors.txt`                               | Rejected           |
| Non-zero exit without `errors.txt`                            | Failed             |
| Time limit or memory limit exceeded, or image can't be pulled | Failed             |

The contract will also be documented for Workflow authors in `docs/workflows.md`, with a
minimal example Workflow in `workflows/example/`, when it is implemented.

## Submissions

A Submission records its Registered Schema, its Workflow (if any), its Raw Files and its
status: Pending, Running, Accepted, Rejected or Failed. Only members of the Admin group
can make and view Submissions. A data migration gives the group the permissions it
needs. A05 adds the Submitter, when the Submission was made and finished, and the
Rejection Reasons of a Rejected Submission, and lets scripts make Submissions through
an API (see the [API design](api.md)).

A Submission without a Workflow accepts two kinds of files:

- `.jsonl` files, with one candidate Record per line. This is the preferred format for
  many Records. Blank lines are skipped.
- `.json` files, holding one candidate Record or a list of them. The list form is useful
  when Records are too big to read on one line.

A Submission can contain one or both file types.

Extensions are not case-sensitive. The Submission is Rejected if any file has another
extension or isn't valid JSON, if any candidate Record isn't a JSON object or doesn't
match the schema, or if there are no candidate Records at all (see
[Checking candidate Records](architecture.md#checking-candidate-records)). It goes
through the queue like any other Submission.

All candidate Records are stored in one transaction, and only if every one passes
validation. Each stored Record links to its Submission. That link is optional on
`Record`, so Records added directly in Django Admin, which remain synchronous, have no
Submission. Raw Files of Accepted Submissions are kept (see
[ADR 0003](../adr/0003-raw-files-in-file-store.md)); those of Rejected and Failed
Submissions are deleted as soon as the Submission finishes. Resubmitting always creates
a new Submission. Nothing is retried automatically.

## Background execution

Submissions are processed by [huey] with PostgreSQL storage, in a separate `worker`
Compose service (see [ADR 0006](../adr/0006-huey-for-background-workflows.md)). The
task is enqueued with `transaction.on_commit` once the Submission is saved. Local
development without PostgreSQL uses `SqliteHuey`.

The worker runs Workflow containers with the host's Docker daemon, so it mounts
`/var/run/docker.sock` and the `media` volume. Access to the Docker socket effectively
gives it root on the host; this is accepted for the PoC and must be addressed before
production. The worker copies the input files into the container and copies the output
back out through the Docker API rather than sharing folders, which keeps other platforms
(for example Azure Container Apps Jobs) possible later.

Global worker settings control the maximum run time, memory and CPUs of a Workflow run
and the number of simultaneous runs (one by default). The worker enforces the time limit
by waiting for the container and killing it when the limit is reached; Docker enforces
memory and CPU limits. The worker writes each run's stdout, stderr and `errors.txt` to
its own log, tagged with the Submission ID, so Admins can read them with
`docker compose logs worker`.

If the worker dies mid-run, the Submission stays Running. Admins can use a
"Mark as failed" action in Django Admin, available only on Running Submissions.

## Verification

Tests use huey's immediate mode and a fake runner that simulates Workflow outputs, exit
codes and timeouts without Docker. Running the researchers' exemplar Workflows end to
end is a manual check, recorded in the pull request.

## Deferred

- User-friendly error reporting to submitters until the MVP, apart from the Rejection
  Reasons that A05 adds (see the [API design](api.md#rejection-reasons) and
  [#63](https://github.com/ImperialCollegeLondon/FaraX/issues/63)).
- Single-entry Submissions ([B03](https://github.com/ImperialCollegeLondon/FaraX/issues/11))
  and Submissions by non-Admin users.
- What happens when a run finishes after its Submission was marked as failed.
- Workflow parameters, chains of Workflows, private registries and other platforms for
  running Workflows.
- Schema evolution, data migration and reprocessing.

[huey]: https://huey.readthedocs.io/
