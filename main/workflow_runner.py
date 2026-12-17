"""Run a Workflow's container and collect what it produced.

This is the only place FaraX talks to Docker. Other ways of running Workflows, such
as Azure Container Apps Jobs, can be added later by changing only this module.

Files are copied into and out of the container through the Docker API instead of
being shared as folders, so this module does not need to run on the same machine as
Docker.

A Workflow reads the Submission's files from `/input` and writes its candidate Records
to `/output/records.jsonl`. To reject the data it writes plain-text messages to
`/output/errors.txt` and exits with a non-zero code. It has no network access and its
container is always removed afterwards.
"""

import tarfile
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from typing import IO

import docker
import docker.errors
from django.core.files.base import File
from docker.models.containers import Container

RECORDS_PATH = "/output/records.jsonl"
ERRORS_PATH = "/output/errors.txt"


@dataclass(frozen=True)
class WorkflowResult:
    """What a finished Workflow run left behind."""

    exit_code: int
    output: str
    """Everything the container printed, both stdout and stderr."""
    records: bytes | None
    """The contents of `/output/records.jsonl`, or None if it wasn't written."""
    errors: bytes | None
    """The contents of `/output/errors.txt`, or None if it wasn't written."""


class ImagePullError(Exception):
    """The Workflow's image couldn't be downloaded."""


class OutputNotEmptyError(Exception):
    """The Workflow's image already has `records.jsonl` or `errors.txt` in `/output`.

    Such files would be mistaken for the Workflow's own output.
    """


def run_workflow(
    image: str, inputs: Iterable[tuple[str, File[bytes]]]
) -> WorkflowResult:
    """Run a Workflow's container on some files and collect its results.

    The image is pulled, a container with no network access is created from it, the
    files are copied to `/input`, and the container is run to completion. The
    container and any anonymous volumes it made are removed whatever happens.

    Args:
        image: The Workflow's image, pinned by digest, with an optional tag, e.g.
            `ghcr.io/org/workflow@sha256:<64 hex characters>`.
        inputs: Pairs of file name and file, which appear in `/input` under that name.

    Returns:
        The exit code, what the container printed, and the output files, if any.

    Raises:
        ImagePullError: If the image can't be pulled.
        OutputNotEmptyError: If the image already has `/output/records.jsonl` or
            `/output/errors.txt`, which the container is not started to avoid
            mistaking them for the Workflow's output.
        ValueError: If the size of an input file can't be found.
    """
    client = docker.from_env()
    repository, digest = _split_image(image)
    try:
        client.images.pull(repository, tag=digest)
    except docker.errors.APIError as error:
        raise ImagePullError(f"Could not pull the image {image}: {error}") from error

    container = client.containers.create(f"{repository}@{digest}", network_mode="none")
    try:
        with _build_input_archive(inputs) as archive:
            container.put_archive("/", archive)
        _check_output_is_empty(container)
        container.start()
        exit_code = container.wait()["StatusCode"]
        output = container.logs(stdout=True, stderr=True).decode(
            "utf-8", errors="replace"
        )
        return WorkflowResult(
            exit_code=exit_code,
            output=output,
            records=_read_output_file(container, RECORDS_PATH),
            errors=_read_output_file(container, ERRORS_PATH),
        )
    finally:
        container.remove(force=True, v=True)


def _check_output_is_empty(container: Container) -> None:
    """Check that the image doesn't already have the files a Workflow writes.

    Copying an empty `/output` folder into a container doesn't clear files that were
    already there, so a Workflow's image could otherwise leave files that would be
    taken for the Workflow's own output.

    Args:
        container: The container, which has not been started.

    Raises:
        OutputNotEmptyError: If `/output/records.jsonl` or `/output/errors.txt`
            exists, naming the files.
    """
    existing = [
        path.removeprefix("/output/")
        for path in (RECORDS_PATH, ERRORS_PATH)
        if _read_output_file(container, path) is not None
    ]
    if existing:
        raise OutputNotEmptyError(
            f"The Workflow's image already has {' and '.join(existing)} in /output."
        )


def _split_image(image: str) -> tuple[str, str]:
    """Split an image reference into its repository and digest, dropping any tag.

    Only a tag in the last part of the path is dropped. A colon earlier in the
    reference belongs to the registry's port.

    Args:
        image: The image reference, ending in `@sha256:<digest>`.

    Returns:
        The repository, without any tag, and the digest, such as
        `sha256:<64 hex characters>`.

    Example:
        >>> _split_image("ghcr.io/org/wf@sha256:abc")
        ('ghcr.io/org/wf', 'sha256:abc')
        >>> _split_image("ghcr.io/org/wf:v1@sha256:abc")
        ('ghcr.io/org/wf', 'sha256:abc')
        >>> _split_image("localhost:5000/wf@sha256:abc")
        ('localhost:5000/wf', 'sha256:abc')
        >>> _split_image("localhost:5000/org/wf:v1@sha256:abc")
        ('localhost:5000/org/wf', 'sha256:abc')
    """
    reference, _, digest = image.partition("@")
    path, slash, name = reference.rpartition("/")
    name = name.split(":")[0]
    return f"{path}{slash}{name}", digest


def _build_input_archive(inputs: Iterable[tuple[str, File[bytes]]]) -> IO[bytes]:
    """Build a tar archive with the input files and an empty output folder.

    The archive is built in a temporary file rather than in memory, as the files can
    be large. It holds a read-only `input/` folder with the files in it, and a
    writable `output/` folder, so the Workflow can write to it as any user.

    Args:
        inputs: Pairs of file name and file. Names must not contain slashes.

    Returns:
        The archive, ready to be read from the start. It is deleted when closed.

    Raises:
        ValueError: If the size of a file can't be found.
    """
    archive_file = tempfile.TemporaryFile()
    with tarfile.open(fileobj=archive_file, mode="w") as archive:
        _add_folder(archive, "input", 0o555)
        for name, file in inputs:
            info = tarfile.TarInfo(f"input/{name}")
            info.mode = 0o444
            if file.size is None:
                raise ValueError(f"The size of the file {name} can't be found.")
            info.size = file.size
            with file.open("rb") as content:
                archive.addfile(info, content)
        _add_folder(archive, "output", 0o777)
    archive_file.seek(0)
    return archive_file


def _add_folder(archive: tarfile.TarFile, name: str, mode: int) -> None:
    """Add an empty folder to a tar archive.

    Args:
        archive: The archive to add to.
        name: The path of the folder in the archive.
        mode: The permissions of the folder, e.g. `0o777`.
    """
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = mode
    archive.addfile(info)


def _read_output_file(container: Container, path: str) -> bytes | None:
    """Copy a file out of a container.

    Args:
        container: The container, which has finished running.
        path: The absolute path of the file in the container.

    Returns:
        The contents of the file, or None if there is no such file.
    """
    try:
        stream, _ = container.get_archive(path)
        with tempfile.TemporaryFile() as archive_file:
            for chunk in stream:
                archive_file.write(chunk)
            archive_file.seek(0)
            with tarfile.open(fileobj=archive_file, mode="r") as archive:
                content = archive.extractfile(archive.getmembers()[0])
                return None if content is None else content.read()
    except docker.errors.NotFound:
        return None
