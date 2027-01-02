"""Shared test fixtures: an in-memory database per test, and a web app with a fake LLM."""

import os
import time
from collections.abc import Callable, Iterator, MutableSequence
from pathlib import Path
from random import Random

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from quiz.config import Settings
from quiz.db import init_db, make_session_factory
from quiz.llm.fake import FakeProvider
from quiz.models import Base, Review

# Importing quiz.web.app builds its module-level `app` from the settings. Point that at a throwaway in-memory
# database, so tests never touch data/, and at the mock, so that it starts with any .env: variables win over
# the file. quiz.web.app is therefore imported only inside the web_app fixture, after these lines have run.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["CARD_LLM_PROVIDER"] = "mock"
os.environ["ANSWER_LLM_PROVIDER"] = "mock"


class NoShuffle(Random):
    """Leaves equally urgent cards in the order they were made."""

    def shuffle(self, x: MutableSequence) -> None:
        pass


@pytest.fixture(autouse=True)
def cards_in_the_order_made(monkeypatch) -> None:
    """A quiz draws the order of equally urgent cards (quiz/sessions.py). Most tests need to know which card
    comes first, so here the draw leaves them as they are. Tests of the order itself give build_daily_session
    a Random of their own, or ask for `real_draws`.
    """
    monkeypatch.setattr("quiz.sessions.Random", NoShuffle)


@pytest.fixture
def real_draws(cards_in_the_order_made, monkeypatch) -> None:
    """Quizzes are drawn at random, as in the app."""
    monkeypatch.setattr("quiz.sessions.Random", Random)


@pytest.fixture(params=["UTC", "Europe/Amsterdam", "Pacific/Auckland", "Pacific/Kiritimati", "Etc/GMT+12"])
def time_zone(request, monkeypatch) -> Iterator[str]:
    """Run the test with the computer's clock in this time zone. Make local times inside the test."""
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield request.param
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def temporary_folder(tmp_path, monkeypatch) -> Path:
    """Where temporary files and folders go during the test, also those of the app."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(folder))
    return folder


@pytest.fixture
def engine():
    # StaticPool keeps one connection, so every session (and thread) sees the same in-memory database.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    init_db(engine)
    yield engine
    Base.metadata.drop_all(engine)


@pytest.fixture
def session_factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def db(session_factory) -> Session:
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def fake_provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def web_app(tmp_path, fake_provider):
    """The app on a temporary database file. Card generation runs inside the request, not in a thread."""
    from quiz.web.app import create_app

    # Without a developer's own .env, whose settings could change the outcome.
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}")
    return create_app(settings=settings, provider=fake_provider, run_jobs_in_background=False)


@pytest.fixture
def client(web_app) -> TestClient:
    return TestClient(web_app)


@pytest.fixture
def web_db(web_app) -> Session:
    """A session on the web app's database, for setting up and checking data."""
    session = web_app.state.session_factory()
    yield session
    session.close()


@pytest.fixture
def queries_of(web_app, client) -> Callable[[str], int]:
    """Call it with an address to get the page, and how many statements that sent to the database."""
    engine = web_app.state.session_factory.kw["bind"]

    def count_queries(url: str) -> int:
        statements: list[str] = []

        def note(_connection, _cursor, statement: str, *_args: object) -> None:
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", note)
        try:
            response = client.get(url)
        finally:
            event.remove(engine, "before_cursor_execute", note)
        assert response.status_code in (200, 204)
        return len(statements)

    return count_queries


@pytest.fixture
def saved_reviews(web_db) -> Callable[[], list[Review]]:
    """Call it to get the reviews in the web app's database at that moment, oldest first."""

    def load_reviews() -> list[Review]:
        web_db.expire_all()
        return list(web_db.scalars(select(Review).order_by(Review.id)))

    return load_reviews
