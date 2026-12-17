"""Tests for running Workflow containers, with Docker replaced by mocks."""

import io
import tarfile
from collections.abc import Iterator

import docker.errors
import pytest
from django.core.files.base import ContentFile, File
from django.core.files.uploadedfile import SimpleUploadedFile
from docker.models.containers import Container

from main import workflow_runner
from main.models import RawFile, Submission
from main.workflow_runner import (
    ImagePullError,
    OutputNotEmptyError,
    WorkflowResult,
    run_workflow,
)

DIGEST = f"sha256:{'a' * 64}"
IMAGE = f"ghcr.io/some-org/some-workflow@{DIGEST}"


def tar_stream(
    name: str, content: bytes, chunk_size: int = 1024
) -> tuple[Iterator[bytes], dict[str, object]]:
    """Build what `container.get_archive` returns for a file.

    Args:
        name: The name of the file in the archive.
        content: The content of the file.
        chunk_size: The size of the pieces the archive is returned in.

    Returns:
        An iterator over the pieces of a tar archive holding the file, and an empty
        dictionary of file information.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    data = buffer.getvalue()
    return iter(data[i : i + chunk_size] for i in range(0, len(data), chunk_size)), {}


def files_put_into(container) -> dict[str, tuple[int, bytes | None]]:
    """Record what is copied into a mock container with `put_archive`.

    The runner deletes the archive once it has been copied, so it can only be read
    while `put_archive` is running.

    Args:
        container: The mock container.

    Returns:
        A dictionary that is filled in as `put_archive` is called. It maps the path of
        each file or folder in the archive to its permissions and its content, which
        is None for a folder.
    """
    copied: dict[str, tuple[int, bytes | None]] = {}

    def read_archive(path: str, data: io.BufferedIOBase) -> bool:
        with tarfile.open(fileobj=data, mode="r") as archive:
            for member in archive.getmembers():
                file = archive.extractfile(member)
                copied[member.name] = (member.mode, file.read() if file else None)
        return True

    container.put_archive.side_effect = read_archive
    return copied


def outputs_of(container, files: dict[str, bytes], in_image: bool = False) -> None:
    """Make a mock container hold files in `/output`, and nothing else.

    The files appear once the container has been started, as if the Workflow wrote
    them, unless `in_image` is True, when they are there from the start, as if they
    came with the image.

    Args:
        container: The mock container.
        files: The content of each file, by name, e.g. `records.jsonl`.
        in_image: Whether the files are there before the container is started.
    """

    def get_archive(path: str) -> tuple[Iterator[bytes], dict[str, object]]:
        name = path.removeprefix("/output/")
        if name not in files or not (in_image or container.start.called):
            raise docker.errors.NotFound(f"no such file: {path}")
        return tar_stream(name, files[name])

    container.get_archive.side_effect = get_archive


@pytest.fixture
def container(mocker):
    """A mock container that exits with code 0, prints nothing and has no outputs.

    It is created with `create_autospec`, so using a method it doesn't have, or with
    the wrong arguments, fails the test.
    """
    container = mocker.create_autospec(Container, instance=True)
    container.wait.return_value = {"StatusCode": 0}
    container.logs.return_value = b""
    container.get_archive.side_effect = docker.errors.NotFound("no such file")
    return container


@pytest.fixture
def client(mocker, container):
    """A mock Docker client that makes `container`, and is used by the runner."""
    client = mocker.MagicMock()
    client.containers.create.return_value = container
    mocker.patch.object(workflow_runner.docker, "from_env", return_value=client)
    return client


def inputs(contents: dict[str, bytes]):
    """Build `(name, file)` pairs from file names and their contents."""
    return [(name, ContentFile(data, name=name)) for name, data in contents.items()]


def test_run_workflow(client, container):
    """The image is pulled by digest and run offline on the files, then removed."""
    copied = files_put_into(container)
    container.logs.return_value = b"hello\n"
    outputs_of(container, {"records.jsonl": b'{"name": "A"}\n'})

    result = run_workflow(IMAGE, inputs({"a.csv": b"x,y\r\n1,2\r\n", "b.json": b"{}"}))

    assert result == WorkflowResult(
        exit_code=0, output="hello\n", records=b'{"name": "A"}\n', errors=None
    )
    client.images.pull.assert_called_once_with(
        "ghcr.io/some-org/some-workflow", tag=DIGEST
    )
    client.containers.create.assert_called_once_with(IMAGE, network_mode="none")
    container.put_archive.assert_called_once()
    assert container.put_archive.call_args.args[0] == "/"
    assert copied == {
        "input": (0o555, None),
        "input/a.csv": (0o444, b"x,y\r\n1,2\r\n"),
        "input/b.json": (0o444, b"{}"),
        "output": (0o777, None),
    }
    container.start.assert_called_once_with()
    container.logs.assert_called_once_with(stdout=True, stderr=True)
    container.remove.assert_called_once_with(force=True, v=True)


def test_run_workflow_with_raw_files(
    client, container, simple_schema, settings, tmp_path
) -> None:
    """Files from the File Store can be passed straight in as they are."""
    settings.MEDIA_ROOT = tmp_path
    copied = files_put_into(container)
    submission = Submission.objects.create(schema=simple_schema)
    raw = RawFile.objects.create(
        submission=submission,
        file=SimpleUploadedFile("a.csv", b"1,2"),
        name="a.csv",
    )

    run_workflow(IMAGE, [(raw.name, raw.file)])

    assert copied["input/a.csv"] == (0o444, b"1,2")


def test_large_files_are_copied_whole(client, container):
    """Files and outputs bigger than one chunk are passed on unchanged."""
    big = bytes(range(256)) * 100
    copied = files_put_into(container)
    outputs_of(container, {"records.jsonl": big})

    result = run_workflow(IMAGE, inputs({"a.bin": big}))

    assert copied["input/a.bin"] == (0o444, big)
    assert result.records == big


@pytest.mark.parametrize(
    ("image", "repository"),
    [
        (
            f"ghcr.io/some-org/some-workflow:v1@{DIGEST}",
            "ghcr.io/some-org/some-workflow",
        ),
        (f"localhost:5000/wf@{DIGEST}", "localhost:5000/wf"),
        (f"localhost:5000/org/wf:v1@{DIGEST}", "localhost:5000/org/wf"),
    ],
    ids=["tag", "registry-port", "registry-port-and-tag"],
)
def test_image_reference_is_split(client, image, repository):
    """The tag is dropped, but the colon of a registry port is kept."""
    run_workflow(image, inputs({"a.csv": b"1"}))

    client.images.pull.assert_called_once_with(repository, tag=DIGEST)
    client.containers.create.assert_called_once_with(
        f"{repository}@{DIGEST}", network_mode="none"
    )


def test_invalid_image_is_refused_before_using_docker(client):
    """An image not pinned by digest raises a ValueError and nothing is pulled."""
    with pytest.raises(ValueError, match="not an image reference pinned by digest"):
        run_workflow("ghcr.io/some-org/some-workflow:latest", inputs({"a.csv": b"1"}))

    client.images.pull.assert_not_called()
    client.containers.create.assert_not_called()


def test_pull_failure(client, container):
    """An image that can't be pulled is reported and no container is created."""
    client.images.pull.side_effect = docker.errors.ImageNotFound("no such image")

    with pytest.raises(ImagePullError, match="some-workflow"):
        run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    client.containers.create.assert_not_called()


def test_missing_outputs_are_none(client):
    """Outputs the Workflow didn't write are None."""
    result = run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    assert result.records is None
    assert result.errors is None


def test_failure_with_errors(client, container):
    """A non-zero exit code is returned with the messages the Workflow wrote."""
    container.wait.return_value = {"StatusCode": 3}
    container.logs.return_value = b"bad \xff data"
    outputs_of(container, {"errors.txt": b"line 2: no density\n"})

    result = run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    assert result.exit_code == 3
    assert result.errors == b"line 2: no density\n"
    assert result.records is None
    assert result.output == "bad \ufffd data"


def test_error_while_waiting_still_removes_container(client, container):
    """The container is removed even if waiting for it fails."""
    container.wait.side_effect = RuntimeError("connection lost")

    with pytest.raises(RuntimeError, match="connection lost"):
        run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    container.remove.assert_called_once_with(force=True, v=True)


def test_file_without_size_is_refused(client, container, mocker):
    """A file whose size can't be found is refused, and the container removed."""
    file = mocker.Mock(spec=File, size=None)

    with pytest.raises(ValueError, match="size of the file a\\.csv"):
        run_workflow(IMAGE, [("a.csv", file)])

    container.start.assert_not_called()
    container.remove.assert_called_once_with(force=True, v=True)


def test_error_while_starting_still_removes_container(client, container):
    """The container is removed even if it can't be started."""
    container.start.side_effect = RuntimeError("no such device")

    with pytest.raises(RuntimeError, match="no such device"):
        run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    container.remove.assert_called_once_with(force=True, v=True)


@pytest.mark.parametrize(
    "existing", [["records.jsonl"], ["errors.txt"], ["records.jsonl", "errors.txt"]]
)
def test_image_with_output_files_is_refused(client, container, existing):
    """An image that already has output files is refused, before it is started."""
    outputs_of(container, {name: b"old" for name in existing}, in_image=True)

    with pytest.raises(OutputNotEmptyError, match=" and ".join(existing)):
        run_workflow(IMAGE, inputs({"a.csv": b"1"}))

    container.start.assert_not_called()
    container.remove.assert_called_once_with(force=True, v=True)
