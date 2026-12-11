"""Tests for the background task setup."""

from huey.contrib.djhuey import task


@task()
def simple_task():
    """Simple task to test."""
    return "Print simple output"


def test_task_runs_immediately_without_worker():
    """In the tests a task runs when called and its result is ready at once."""
    assert simple_task()() == "Print simple output"
