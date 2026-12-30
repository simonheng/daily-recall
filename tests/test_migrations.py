"""Updating a database made by the first version of the app, and calling init_db() on every start."""

from datetime import date

import pytest
from sqlalchemy import inspect, text

from quiz.db import init_db, make_engine, make_session_factory
from quiz.library import delete_topic
from quiz.models import Card, NoteSource, Review, StudyDay, Topic
from quiz.preferences import load_preferences
from quiz.question_types.kinds import Kind
from tests.old_databases import BEFORE_TOPICS_TABLES, FIRST_VERSION_ROWS, FIRST_VERSION_TABLES


@pytest.fixture
def empty_engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'quiz.db'}")
    yield engine
    engine.dispose()


@pytest.fixture
def first_version_engine(empty_engine):
    with empty_engine.begin() as connection:
        for statement in FIRST_VERSION_TABLES + FIRST_VERSION_ROWS:
            connection.execute(text(statement))
    return empty_engine


def all_rows(engine) -> dict[str, list]:
    with engine.connect() as connection:
        return {
            table_name: connection.execute(text(f"SELECT * FROM {table_name}")).all()
            for table_name in inspect(connection).get_table_names()
        }


def table_definitions(engine) -> dict[str, list[tuple]]:
    """Name, type and nullability of every column, per table."""
    inspector = inspect(engine)
    return {
        table_name: [
            (column["name"], str(column["type"]), column["nullable"])
            for column in inspector.get_columns(table_name)
        ]
        for table_name in inspector.get_table_names()
    }


def test_flashcards_become_free_text_and_keep_everything_else(first_version_engine):
    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        former_flashcard, multiple_choice = db.query(Card).order_by(Card.id).all()
        assert former_flashcard.kind == Kind.FREE_TEXT
        assert former_flashcard.question == "Who was Ashur?"
        assert former_flashcard.answer == "A god and a city."
        assert former_flashcard.fsrs_state == '{"card_id": 1}'
        assert former_flashcard.review_count == 2
        assert (former_flashcard.content, former_flashcard.other_source_id) == (None, None)

        assert multiple_choice.kind == Kind.MULTIPLE_CHOICE
        assert multiple_choice.choices == ["Nineveh", "Ur", "Uruk", "Babylon"]


def test_review_history_and_study_days_are_kept(first_version_engine):
    before = all_rows(first_version_engine)

    init_db(first_version_engine)

    after = all_rows(first_version_engine)
    # Reviews from before the feedback was saved get an empty one.
    assert after["reviews"] == [(*review, "") for review in before["reviews"]]
    assert after["study_days"] == before["study_days"]
    with make_session_factory(first_version_engine)() as db:
        assert [review.rating for review in db.get(Card, 1).reviews] == [1, 3]
        assert db.get(StudyDay, date(2026, 12, 5)).cards_reviewed == 2


def test_running_again_changes_nothing(first_version_engine):
    init_db(first_version_engine)
    after_first_run = all_rows(first_version_engine)

    init_db(first_version_engine)

    assert all_rows(first_version_engine) == after_first_run


def test_an_update_that_stopped_halfway_is_finished(first_version_engine):
    with first_version_engine.begin() as connection:
        connection.execute(text("ALTER TABLE cards ADD COLUMN content JSON"))

    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        assert db.get(Card, 1).other_source_id is None
        assert db.get(Card, 1).kind == Kind.FREE_TEXT


def test_a_database_from_before_the_shared_quiz_gets_its_table_and_keeps_everything(first_version_engine):
    init_db(first_version_engine)
    with first_version_engine.begin() as connection:
        connection.execute(text("DROP TABLE daily_quizzes"))
    before = all_rows(first_version_engine)

    init_db(first_version_engine)

    after = all_rows(first_version_engine)
    assert after.pop("daily_quizzes") == []
    assert after == before


def test_settings_from_before_the_colour_schemes_are_kept_and_get_violet(empty_engine):
    preferences_table = next(sql for sql in BEFORE_TOPICS_TABLES if "CREATE TABLE preferences" in sql)
    with empty_engine.begin() as connection:
        connection.execute(text(preferences_table))
        connection.execute(text("""INSERT INTO preferences VALUES (1, 7, '["defend_view"]')"""))

    init_db(empty_engine)
    init_db(empty_engine)

    with make_session_factory(empty_engine)() as db:
        preferences = load_preferences(db)
        assert (preferences.questions_per_day, preferences.switched_off_kinds) == (7, [Kind.DEFEND_VIEW])
        assert preferences.color_scheme == "violet"


def test_reviews_from_before_the_feedback_are_kept_however_often_the_app_starts(empty_engine):
    reviews = [
        (number, 1, 1 + number % 4, f"Answer {number}", f"2026-12-{number:02} 08:00:00.000000")
        for number in range(1, 25)
    ]
    reviews_table = next(sql for sql in BEFORE_TOPICS_TABLES if "CREATE TABLE reviews" in sql)
    with empty_engine.begin() as connection:
        connection.execute(text(reviews_table))
        for review in reviews:
            connection.execute(text(f"INSERT INTO reviews VALUES {review}"))

    init_db(empty_engine)
    init_db(empty_engine)

    assert all_rows(empty_engine)["reviews"] == [(*review, "") for review in reviews]


def test_an_older_version_of_the_app_can_still_save_answers(first_version_engine):
    init_db(first_version_engine)

    with first_version_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reviews (card_id, rating, answer_text, reviewed_at) "
                "VALUES (1, 3, 'Ashur', '2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(first_version_engine)() as db:
        assert db.get(Card, 1).reviews[-1].feedback == ""


def test_updated_database_can_store_and_delete_a_comparison(first_version_engine):
    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        second_topic = Topic(title="Persians")
        second_source = NoteSource(topic=second_topic, name="Pasted notes", text="Notes")
        db.add(second_source)
        db.flush()
        card = db.get(Card, 1)
        card.other_source_id = second_source.id
        card.content = {"other_quote": "Notes"}
        db.commit()

        delete_topic(db, second_topic)
        db.commit()

        assert [card.id for card in db.query(Card)] == [2]
        assert [review.card_id for review in db.query(Review)] == [2]


def test_new_database_starts_empty_and_can_be_started_again(empty_engine):
    init_db(empty_engine)
    init_db(empty_engine)

    assert set(all_rows(empty_engine)) == {
        "topics",
        "note_sources",
        "cards",
        "reviews",
        "study_days",
        "preferences",
        "daily_quizzes",
    }
    assert not any(all_rows(empty_engine).values())


def test_updated_and_new_databases_have_the_same_columns(first_version_engine, tmp_path):
    new_engine = make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    init_db(new_engine)
    init_db(first_version_engine)

    updated_tables = table_definitions(first_version_engine)
    new_tables = table_definitions(new_engine)
    new_engine.dispose()
    # The updated table has the added columns at the end, so compare without order.
    assert {name: set(columns) for name, columns in updated_tables.items()} == {
        name: set(columns) for name, columns in new_tables.items()
    }


def test_existing_cards_are_not_set_aside_and_removed_ones_stay_removed(first_version_engine):
    with first_version_engine.begin() as connection:
        connection.execute(text("UPDATE cards SET suspended = 1 WHERE id = 2"))

    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        cards = db.query(Card).order_by(Card.id).all()
        assert [(card.set_aside, card.suspended) for card in cards] == [(False, False), (False, True)]


def test_cards_set_aside_before_there_were_reasons_count_as_small_details(first_version_engine):
    """An empty other answer is what says "a small detail"."""
    with first_version_engine.begin() as connection:
        for statement in [
            "ALTER TABLE cards ADD COLUMN content JSON",
            "ALTER TABLE cards ADD COLUMN other_source_id INTEGER REFERENCES note_sources (id)",
            "ALTER TABLE cards ADD COLUMN set_aside BOOLEAN NOT NULL DEFAULT 0",
            "UPDATE cards SET set_aside = 1 WHERE id = 2",
        ]:
            connection.execute(text(statement))

    init_db(first_version_engine)
    after_first_start = all_rows(first_version_engine)
    init_db(first_version_engine)

    assert all_rows(first_version_engine) == after_first_start
    with make_session_factory(first_version_engine)() as db:
        cards = db.query(Card).order_by(Card.id).all()
        assert [(card.set_aside, card.other_answer) for card in cards] == [(False, ""), (True, "")]


def test_an_older_version_of_the_app_can_still_add_cards(empty_engine):
    init_db(empty_engine)

    with empty_engine.begin() as connection:
        # Without the columns it does not know.
        connection.execute(
            text(
                "INSERT INTO cards (topic_id, source_id, kind, question, answer, source_quote, "
                "fsrs_state, due, review_count, suspended, created_at) "
                "VALUES (1, 1, 'free_text', 'Q', 'A', 'quote', '{}', "
                "'2026-12-06 08:00:00.000000', 0, 0, '2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(empty_engine)() as db:
        card = db.get(Card, 1)
        assert (card.set_aside, card.other_answer) == (False, "")
