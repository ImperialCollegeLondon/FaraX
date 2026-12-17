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
A set of one or more Raw Files that an Admin submits together for a Registered Schema
and which are processed via a specified workflow, which is optional. A Submission accepts only Raw Files.
They are saved unchanged in the File Store, and no two files in a Submission may have
the same name.
It has a status: Pending, Running, Accepted, Rejected or Failed. A new Submission is
Pending; nothing processes Submissions yet, so the other statuses are not used.
Once created, a Submission cannot be changed or deleted by Admins.

**Record**:
A JSON data object that conforms to a Registered Schema and is checked against it before
being stored.
_Avoid_: Metadata, entry

A Record either comes from a Submission or is added directly by uploading a JSON file in
Django Admin; in the latter case only the parsed JSON is stored, and the upload is not a
Raw File.

**Candidate Record**:
A JSON data object, produced by a Workflow or included in a Submission's files, that
becomes a Record only if it passes validation against the Submission's Registered
Schema.

**Workflow**:
A self-contained program, packaged with its own dependencies and registered for one
Registered Schema, that turns submitted input into candidate Records for that schema.
Input that already has the shape of a Record can be submitted without a Workflow.
_Avoid_: Pipeline, processing step, processor, script

**Submission**:
A request to add data to FaraX, made up of a chosen Registered Schema, optionally a
Workflow, and one or more input files. It is accepted or rejected as a whole, and every
Record it produces belongs to it.
_Avoid_: Upload, ingestion job, batch

**Accepted**:
The outcome of a Submission whose candidate Records all passed validation and were
stored.

**Rejected**:
The outcome of a Submission whose data is at fault: its Workflow reported a problem with
the input, or a candidate Record failed validation. Nothing from it is stored except its
Rejection Reasons.
_Avoid_: Invalid, errored

**Rejection Reason**:
A line of text kept with a Rejected Submission that tells its Submitter what is wrong
with the data, and where, so it can be corrected and submitted again. Without a
Workflow FaraX writes them; with one, they come from the Workflow.
_Avoid_: Error message, validation error

**Submitter**:
The user who made a Submission.
_Avoid_: Owner, uploader

**Failed**:
The outcome of a Submission that couldn't be processed for reasons other than its data,
such as a Workflow crashing, exceeding a limit or an image that can't be pulled. Nothing
from it is stored.
_Avoid_: Error, crashed
