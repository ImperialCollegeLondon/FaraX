# FaraX

FaraX is a data management platform for synthesisability in data-driven materials
discovery. It ingests, validates, stores and visualises research data.

## Language

**Staff**:
A user account that can access Django's Admin page. Staff can only do what their permissions allow, so a staff user with no permissions can log in but cannot manage anything.

**Admin**:
A staff user in the Admin group who can manage user accounts, Registered Schemas,
Workflows, and make Submissions, but cannot manage superuser accounts.

**Raw File**:
A research-data file exactly as uploaded by a user for ingestion, before any processing.
It is never modified after upload.
_Avoid_: Artifact, raw data, upload

**File Store**:
The place where Raw Files are kept, separate from the database.
_Avoid_: Datastore, blob store

**Registered Schema**:
A definition of the permitted structure and content of research data that is available
for use in FaraX.
It is registered by an administrator uploading a JSON file; only the parsed JSON is
stored, and the upload is not a Raw File.

**Submission**:
A request to add data to FaraX, made up of a chosen Registered Schema, optionally a
Workflow, and one or more Raw Files submitted together by an Admin. The Workflow, if
any, must be registered for the chosen Registered Schema, and a Workflow used by a
Submission cannot be deleted. The Raw Files are
saved unchanged in the File Store, and no two files in a Submission may have the same
name. A Submission starts as Pending and is processed in the background, moving to
Running and finishing as Accepted, Rejected or Failed. It is accepted or rejected as a
whole, and every Record it produces belongs to it. Once created, a Submission cannot be
changed or deleted by Admins.
_Avoid_: Upload, ingestion job, batch

**Record**:
A JSON data object that conforms to a Registered Schema and is checked against it before
being stored.

A Record either comes from a Submission or is added directly by uploading a JSON file in
Django Admin; in the latter case only the parsed JSON is stored, and the upload is not a
Raw File.

**Candidate Record**:
A JSON data object, produced by a Workflow or included in a Submission's files, that
becomes a Record only if it passes validation against the Submission's Registered
Schema.

**Workflow**:
A self-contained program, packaged with its own dependencies and registered for one
Registered Schema, that reads a Submission's files and writes candidate Records for that
schema. To report bad data it writes error messages and exits with an error.
Input that already has the shape of a Record can be submitted without a Workflow.
_Avoid_: Pipeline, processing step, processor, script

**Accepted**:
The outcome of a Submission whose candidate Records all passed validation and were
stored.

**Rejected**:
The outcome of a Submission whose data is at fault: its Workflow reported a problem with
the input, or a candidate Record failed validation. Nothing from it is stored.
_Avoid_: Invalid, errored

**Failed**:
The outcome of a Submission that couldn't be processed for reasons other than its data,
such as a Workflow crashing, exceeding a limit or an image that can't be pulled. Nothing
from it is stored.
_Avoid_: Error, crashed
