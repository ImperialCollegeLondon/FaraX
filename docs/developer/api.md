# Proposed API design

!!! note
This is the agreed design for
[A05](https://github.com/ImperialCollegeLondon/FaraX/issues/5). None of it is
implemented yet. It builds on the
[Workflow and Submission design](workflows.md), and terms such as Submission,
Submitter, Rejection Reason, Accepted, Rejected and Failed are defined in the glossary
(`GLOSSARY.md`).

## Overview

The API is a second way to make a Submission, for scripts rather than people clicking
through Django Admin. It creates exactly the same Submission as Django Admin does, and
the worker processes it in exactly the same way (see the
[Workflow and Submission design](workflows.md)). The API adds nothing to processing.

A client sends a Registered Schema, optionally one of its Workflows, and one or more
files. FaraX saves them and replies straight away with the Submission's ID. The client
then asks for the Submission's status until it is Accepted, Rejected or Failed.

```mermaid
sequenceDiagram
    participant S as Script
    participant A as FaraX API
    participant W as Worker
    S->>A: POST /api/v1/submissions (schema, workflow, files)
    A->>A: Quick checks, save Submission and Raw Files (Pending)
    A-->>S: 202, Submission ID and status
    A->>W: Queue the Submission once saved
    W->>W: Run Workflow if any, check candidate Records
    loop Until Accepted, Rejected or Failed
        S->>A: GET /api/v1/submissions/{id}
        A-->>S: Status
    end
    opt Rejected
        S->>A: GET /api/v1/submissions/{id}/rejection-reasons
        A-->>S: Rejection Reasons, one per line
    end
```

The API is built with [Django Ninja], which produces an OpenAPI specification
automatically (see [ADR 0007](../adr/0007-django-ninja-for-the-api.md)).

## Endpoints

Everything is under `/api/v1/`. Putting the version in the address now means a
different version can be added later without breaking existing scripts.

| Method and address                         | What it does                                               | Permission needed            |
| ------------------------------------------ | ---------------------------------------------------------- | ---------------------------- |
| `GET /schemas`                             | Lists Registered Schemas: ID and name.                     | `main.view_registeredschema` |
| `GET /schemas/{id}`                        | One Registered Schema, with its `definition`.              | `main.view_registeredschema` |
| `GET /schemas/{id}/workflows`              | The Workflows registered for a schema: ID, name and image. | `main.view_workflow`         |
| `POST /submissions`                        | Makes a Submission.                                        | `main.add_submission`        |
| `GET /submissions/{id}`                    | The status of any Submission.                              | `main.view_submission`       |
| `GET /submissions/{id}/rejection-reasons`  | The Rejection Reasons of a Rejected Submission.            | `main.view_submission`       |

Schemas and Workflows are identified by their numeric IDs, not their names, because
names can be corrected after registration. The schema lookup endpoints exist so that
scripts can find those IDs, and can check their data against a schema's definition
before submitting it.

The interactive documentation is at `/api/v1/docs` and the OpenAPI specification at
`/api/v1/openapi.json`. Both need a staff login in the browser, like the rest of FaraX.

The API is only for making Submissions and checking on them. Reading Records and listing
Submissions belong to later tickets (A06, A07, A08 and B02).

## Logging in

For the PoC, each request carries the user's FaraX username and password with
[HTTP Basic authentication][basic] (an `Authorization: Basic …` header), checked with
Django's `authenticate()`. HTTPS is provided by Caddy in the deployment. The interactive
documentation's "Authorize" button supports this too.

Access is decided by Django permissions, the same way as in Django Admin, rather than
by checking for the Admin group by name. Members of the Admin group have all the
permissions in the table above, and superusers have every permission. Anyone else gets
`403`. As permissions are checked on every request, removing someone from the Admin
group stops their scripts straight away.

This is a stopgap, chosen because it needs nothing new in the database. Its weaknesses
are accepted for the PoC and must be fixed for the MVP:

- Scripts have to store a real password.
- Nothing slows down repeated guesses at a password.
- Every request checks the password hash, which takes some tens of milliseconds.

## Making a Submission

`POST /api/v1/submissions` takes multipart form data:

| Field      | Required | Value                                                |
| ---------- | -------- | ---------------------------------------------------- |
| `schema`   | Yes      | ID of a Registered Schema.                           |
| `workflow` | No       | ID of a Workflow registered for that schema, if any. |
| `files`    | Yes      | One or more files. Repeat the field for each file.   |

For example:

```bash
curl -u alice https://farax.example.org/api/v1/submissions \
  -F schema=3 -F workflow=7 -F files=@batch1.csv -F files=@batch2.csv
```

Some problems are refused straight away with `422` and nothing is saved, because they
can be found cheaply without reading the files:

- the schema or Workflow doesn't exist,
- the Workflow is registered for a different schema,
- there are no files,
- two files have the same name,
- the files together are larger than the upload limit (see below).

These are exactly the checks Django Admin makes, because both use the same code (see
[One way to create a Submission](#one-way-to-create-a-submission)). Everything about
the content of the files is checked by the worker, and can make the Submission
Rejected. That includes file types: without a Workflow only `.json` and `.jsonl` files
are accepted, so a CSV file always needs a Workflow.

Otherwise FaraX saves the Submission and its Raw Files, queues it, and replies `202`
with the same body as the status endpoint. Every request creates a new Submission, so
sending the same files twice makes two Submissions.

## Checking a Submission

`GET /api/v1/submissions/{id}` returns:

| Field          | Value                                                          |
| -------------- | -------------------------------------------------------------- |
| `id`           | The Submission's ID.                                           |
| `schema`       | ID of its Registered Schema.                                   |
| `workflow`     | ID of its Workflow, or `null`.                                 |
| `status`       | `pending`, `running`, `accepted`, `rejected` or `failed`.      |
| `files`        | The names of its files.                                        |
| `submitted_by` | The Submitter's username.                                      |
| `created_at`   | When it was made.                                              |
| `finished_at`  | When it became Accepted, Rejected or Failed, otherwise `null`. |
| `record_count` | If Accepted, how many Records were stored, otherwise `null`.   |
| `message`      | If Failed, a fixed explanation (see below), otherwise `null`.  |

Anyone allowed to view Submissions can view any Submission, as in Django Admin.

The Rejection Reasons of a Rejected Submission are not part of this response, as there
can be many of them. They have their own endpoint (see
[Rejection Reasons](#rejection-reasons)).

## Rejection Reasons

A Rejected Submission keeps a list of Rejection Reasons, so its Submitter can correct the
data and submit it again. The reasons are only about the data, which is what the
Submitter can fix. Each reason is one line of plain text, and they are stored together
in a text file in the File Store, as they can be many and are never searched. The file
is kept when the Submission's Raw Files are deleted.

`GET /api/v1/submissions/{id}/rejection-reasons` returns that file as `text/plain`, one
reason per line, or `404` if the Submission is unknown or not Rejected. Django Admin
shows the first lines on the Submission's page, with a link to the whole file.

Where the reasons come from depends on whether the Submission has a Workflow, as FaraX
only understands the files itself when there isn't one.

Without a Workflow, FaraX reads the files as candidate Records. To be useful, a
Submitter should see every problem at once, and where each one is. So, unlike
`check_candidate_records` today, which stops at the first file with a problem, every
file is checked and each problem becomes one reason, starting with where it is:

```text
data.jsonl, line 12: At $.density: 'x' is not of type 'number'
data.json, item 3: At $: 'name' is a required property
notes.txt: Only .json and .jsonl files can be read.
```

Lines and list items are counted from 1. A `.json` file holding a single object has no
item number.

With a Workflow, the input can be in any format, and only the Workflow understands it:

- if it rejects the data, each non-blank line of its `errors.txt` is a reason, as the
  Workflow wrote it. The [Workflow contract](workflows.md#workflow-contract) asks for
  each line to say where the problem is in the input;
- problems in the candidate Records it writes are reported as
  `Workflow output, line 12: …`, because the Submitter never sees `records.jsonl`.

There is a limit on the number of reasons kept, set by
`DJANGO_REJECTION_REASONS_MAX` (10,000 by default). Beyond it, the last line is
`…and N more problems.`, so one huge bad file can't produce a huge file of reasons.

A Failed Submission is not the data's fault, and the details may expose how FaraX or the
Workflow works, so they stay in the worker's log. The status endpoint gives the same
`message` for every Failed Submission:

> The Submission could not be processed, for a reason unrelated to its data. An Admin
> can find the details in the worker's log under Submission _id_.

## One way to create a Submission

Today the code that creates a Submission is in `SubmissionAdmin.save_model`. It moves
into a single function, for example `create_submission(schema, workflow, files,
submitted_by)`, which both Django Admin and the API call. It makes the quick checks
listed above, saves the Submission and its Raw Files in one transaction and queues the
Submission once that transaction is committed. Keeping this in one place means the two
ways in can't drift apart.

A Submission also records:

- its Submitter (`submitted_by`), a required link to the user who made it. A user with
  Submissions can't be deleted, so it is always known who submitted what; deactivate
  the user instead;
- `created_at`, when it was made;
- `finished_at`, set whenever it becomes Accepted, Rejected or Failed, including through
  the "Mark as failed" action.

Django Admin shows these read-only, sets the Submitter to whoever is logged in, and can
filter the list of Submissions by Submitter.

## Upload limit

`DJANGO_SUBMISSION_UPLOAD_MAX_BYTES` limits the total size of a Submission's files, in
both Django Admin and the API. It defaults to `100_000_000` (100 MB) and must be a
positive whole number; Django refuses to start otherwise, as with the other upload
limits (see [Upload limits](index.md#upload-limits)).

Large uploads take time. Gunicorn's default 30-second worker timeout would cut off a
100 MB upload over a connection slower than about 3.3 MB/s, so the deployment raises it
to 300 seconds with `--timeout 300`.

## Verification

Tests use Django's test client with Basic authentication headers and huey's immediate
mode, so they need no worker and no Docker. Submitting the researchers' test files
(large and small) through the API and checking the outcome is a manual check, recorded
in its own pull request.

## Deferred

- A safer way to log in to the API, such as API tokens, for the MVP.
- Whether FaraX's own user interfaces (for example B04) submit through this API or call
  `create_submission` directly. This is decided when the user interface is built.
- Listing Submissions, and reading Records, through the API.
- Warnings about extra or missing optional fields. The Registered Schema alone decides
  what is accepted.

[basic]: https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Authentication#basic_authentication_scheme
[Django Ninja]: https://django-ninja.dev/
