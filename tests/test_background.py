"""Tests for quiz/generation/background.py: the threads of the jobs, and what a restart leaves."""

from quiz.generation.background import (
    INTERRUPTED_MESSAGE,
    a_job_is_running,
    mark_interrupted_sources_failed,
    start_thread,
)
from quiz.generation.card_job import run_generation
from quiz.llm.fake import FakeProvider
from quiz.models import NoteSource, SourceStatus
from tests.factories import make_source, make_topic
from tests.held_job import HeldJob


def test_a_job_is_running_as_long_as_its_thread_does(session_factory):
    with session_factory() as db:
        source = make_source(db, make_topic(db), status=SourceStatus.PENDING)
        db.commit()
        source_id = source.id
    held = HeldJob()

    def wait_for_the_test() -> FakeProvider:
        held.wait()
        raise RuntimeError("enough")

    assert not a_job_is_running()
    with held.released_at_the_end():
        args = (session_factory, wait_for_the_test, wait_for_the_test, source_id)
        start_thread(run_generation, args, key=source_id)
        assert a_job_is_running()

    assert not a_job_is_running()


def test_sources_left_generating_by_a_restart_are_marked_failed(session_factory):
    with session_factory() as db:
        topic = make_topic(db)
        interrupted = make_source(db, topic, status=SourceStatus.GENERATING)
        finished = make_source(db, topic, status=SourceStatus.DONE)
        db.commit()
        interrupted_id, finished_id = interrupted.id, finished.id

    mark_interrupted_sources_failed(session_factory)

    with session_factory() as db:
        interrupted, finished = db.get(NoteSource, interrupted_id), db.get(NoteSource, finished_id)
        assert (interrupted.status, interrupted.error) == (SourceStatus.FAILED, INTERRUPTED_MESSAGE)
        assert finished.status == SourceStatus.DONE
