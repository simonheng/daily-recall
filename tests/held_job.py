"""Keeps a job waiting in its background thread, so that a test can look at what is there meanwhile."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from quiz.generation.background import THREAD_NAME_PREFIX
from quiz.llm.fake import FakeCall

# Nothing waits longer, so that a failing test never hangs.
TIMEOUT_SECONDS = 5


def job_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name.startswith(THREAD_NAME_PREFIX)]


class HeldJob:
    """Give one of the `wait` methods to the job, and start the job inside released_at_the_end()."""

    def __init__(self) -> None:
        # Set when the job has come to where it waits.
        self.reached = threading.Event()
        self._release = threading.Event()

    def wait(self, *_args: object) -> None:
        """For `before_answer` of FakeProvider, or in place of a function that the job calls."""
        self.reached.set()
        self._release.wait(timeout=TIMEOUT_SECONDS)

    def wait_at_a_search(self, call: FakeCall) -> None:
        """For `before_answer` of FakeProvider: the other requests are answered at once."""
        if call.searched:
            self.wait()

    @contextmanager
    def released_at_the_end(self) -> Iterator[None]:
        """Lets the job go on and waits until it is done. Fails when no job was running."""
        try:
            yield
        finally:
            threads = job_threads()
            self._release.set()
            for thread in threads:
                thread.join(timeout=TIMEOUT_SECONDS)
        assert threads, "No job was running in the background."
