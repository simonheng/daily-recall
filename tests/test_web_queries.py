"""Pages ask the database as often with much in it as with little: a query for each topic or answer would make
them slow as the notes pile up.

The tests compare two counts, so that a new feature does not break them. Only the last one has a limit.
"""

from quiz.models import Rating, Review, TimelineStatus, Topic
from quiz.question_types.kinds import Kind
from quiz.web.helpers import current_quiz_day
from tests.factories import make_card, make_example_card, make_source, make_topic, timeline_entry
from tests.timeline_setup import add_notes

# A topic page without a timeline, with nothing going on, asks no more than this.
MOST_QUERIES_OF_A_TOPIC_PAGE = 15


def add_topics(web_db, count: int) -> None:
    for number in range(count):
        make_card(web_db, make_source(web_db, make_topic(web_db, title=f"Topic {number}")))
    web_db.commit()


def add_topic_with_timeline(web_db, title: str) -> Topic:
    """A topic of history whose notes were read, with one king on its timeline."""
    topic = make_topic(web_db, title=title, categories=["history"])
    notes = add_notes(web_db, topic, timeline_entry(f"King of {title}", 1500, 1510))
    notes.timeline_status = TimelineStatus.READ
    web_db.commit()
    return topic


def add_answers(web_db, count: int) -> None:
    """Answers of today, each to a card of a topic of its own."""
    for number in range(count):
        topic = make_topic(web_db, title=f"Answered {number}")
        card = make_card(web_db, make_source(web_db, topic))
        web_db.add(Review(card_id=card.id, rating=Rating.GOOD))
    web_db.commit()


def test_the_list_of_topics_asks_as_much_with_7_topics_as_with_2(web_db, queries_of):
    add_topics(web_db, 2)
    with_2 = queries_of("/topics")
    add_topics(web_db, 5)

    assert queries_of("/topics") == with_2


def test_a_topic_page_asks_as_much_with_5_other_timelines_as_with_1(web_db, queries_of):
    topic = add_topic_with_timeline(web_db, "England")
    add_topic_with_timeline(web_db, "France")
    with_1 = queries_of(f"/topics/{topic.id}")
    for title in ["Spain", "Sweden", "Persia", "Rome"]:
        add_topic_with_timeline(web_db, title)

    assert queries_of(f"/topics/{topic.id}") == with_1


def test_a_poll_while_the_timeline_job_runs_asks_as_much_with_5_other_timelines_as_with_none(
    web_db, queries_of
):
    topic = add_topic_with_timeline(web_db, "England")
    topic.notes[0].timeline_status = TimelineStatus.READING
    web_db.commit()
    url = f"/topics/{topic.id}/timeline/progress"
    with_none = queries_of(url)
    for title in ["France", "Spain", "Sweden", "Persia", "Rome"]:
        add_topic_with_timeline(web_db, title)

    assert queries_of(url) == with_none


def test_a_day_of_the_history_asks_as_much_with_10_answers_as_with_2(web_db, queries_of):
    # A comparison asks for its other topic too, so one is there both times.
    comparison = make_example_card(web_db, Kind.COMPARE_TOPICS)
    web_db.add(Review(card_id=comparison.id, rating=Rating.GOOD))
    add_answers(web_db, 1)
    url = "/history/" + current_quiz_day().isoformat()
    with_2 = queries_of(url)
    add_answers(web_db, 8)

    assert queries_of(url) == with_2


def test_a_topic_page_with_nothing_going_on_asks_little(web_db, queries_of):
    topic = make_topic(web_db)
    for _ in range(3):
        make_card(web_db, make_source(web_db, topic))
    web_db.commit()

    assert queries_of(f"/topics/{topic.id}") <= MOST_QUERIES_OF_A_TOPIC_PAGE
