"""The panel "Timeline" on the topic page: who has it, its button, the questions it makes and its list.
Nothing reads notes but that button.
"""

import re
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select

from quiz.generation import timeline_job
from quiz.generation.background import a_job_is_running, start_thread
from quiz.generation.timeline_job import run_timeline
from quiz.library import count_ai_chosen_cards, known_questions
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.timeline import TIMELINE_SYSTEM_PROMPT
from quiz.models import Card, NoteSource, SourceStatus, TimelineEntry, TimelineStatus, Topic
from quiz.question_types.kinds import Kind
from quiz.timeline.database import mark_timeline_reading_started
from quiz.web import helpers
from quiz.web import timeline_panel as panel_module
from quiz.web.ai_questions_panel import ai_questions_panel
from quiz.web.routes import topic_panels
from tests.factories import make_card, make_source, make_topic, timeline_entry
from tests.held_job import HeldJob, job_threads
from tests.llm_settings import CLAUDE_MAKES_CARDS, OPENAI_MAKES_CARDS, llm_settings
from tests.progress_page import (
    ask_for_card_lists,
    ask_for_update,
    is_grey,
    part_of,
    says_cards_changed,
    send_notes,
    topic_page,
    update_urls,
    visible_text,
)
from tests.quiz_page import QuizPage, start_quiz
from tests.raw_cards import (
    SEARCHED_PAGE,
    ruler,
    search_result,
    things,
    undated_ruler,
    years_found,
)
from tests.timeline_setup import add_notes

BUTTON = "Make timeline questions"
INTRODUCTION = "Questions that ask when people lived or ruled and when things happened, from your notes."
ONCE = "The model that makes your cards reads each of your notes once."
COSTS = "Years that are not in your notes are looked up on the internet, which costs extra."
NO_QUESTIONS_YET = (
    "No questions yet. One takes at least three people, or three events, whose years give a clear order."
)
NO_NEW_QUESTIONS = "No new questions."
QUESTIONS_BELOW = 'Your questions are in "Timeline questions" below, the newest first.'
NOT_MADE_YET = "Your timeline has more questions to make."
QUESTIONS_NOT_MADE = "The questions could not be made. Try again, or look in the log of the app."
NOTHING_FOUND = "No people or events were found in your notes."
TIMELINE_QUESTIONS_STAY = "The timeline questions stay."
SECOND_TIMELINE_LATER = "Questions about two topics come when a second one has a timeline."
WORKING = "Working on your timeline. This can take a few minutes, and you can leave this page."
CARDS_BEING_MADE = "Cards are being made from your notes. You can use this when they are done."

FIRST_NOTES = "Henry VII ruled from 1485 to 1509."
SECOND_NOTES = "Henry VIII ruled from 1509 to 1547."
FIRST = things(ruler("Henry VII", "1485", "1509"))
SECOND = things(ruler("Henry VIII", "1509", "1547"))


def make_history_topic(db, *texts: str) -> Topic:
    topic = make_topic(db, title="England", categories=["history"])
    for text in texts:
        make_source(db, topic, text=text)
    db.commit()
    return topic


@pytest.fixture
def topic(web_db) -> Topic:
    return make_history_topic(web_db, FIRST_NOTES, SECOND_NOTES)


@pytest.fixture
def waiting_readings(monkeypatch) -> list[int]:
    """Readings that are started but don't run: the ids of their topics."""
    started = []
    monkeypatch.setattr(topic_panels, "start_timeline", lambda request, topic_id: started.append(topic_id))
    return started


def tap(client, topic: Topic) -> Response:
    return client.post(f"/topics/{topic.id}/timeline", headers={"HX-Request": "true"})


def read_notes(client, topic: Topic) -> str:
    """Tap the button, and return what the update after it brings."""
    page = topic_page(client, topic.id)
    tapped = tap(client, topic).text
    return ask_for_update(client, page, tapped).text


def finish_reading(web_app, topic_id: int, *responses: dict | Exception) -> None:
    provider = FakeProvider(list(responses))
    run_timeline(web_app.state.session_factory, lambda: provider, topic_id)


def panel_of(page: str) -> str:
    """The part that changes above the list: the button, the spinner or a sentence."""
    return part_of(page, "timeline")


def panel_text(page: str) -> str:
    return visible_text(panel_of(page))


def alone(text: str) -> str:
    """What the panel says when the topic has something on its list and no other topic has a timeline."""
    return f"{text} {SECOND_TIMELINE_LATER}"


def rows_of(page: str) -> str:
    return part_of(page, "timeline-list")


def list_text(page: str) -> str:
    """The title of the folded list and its rows. The style sheet hides a list without rows."""
    return visible_text(f"{part_of(page, 'timeline-title')} {rows_of(page)}")


# --- Who has the panel -----------------------------------------------------------------------------


@pytest.mark.parametrize("categories", [["history"], ["philosophy"]])
def test_a_marked_topic_has_the_panel_above_the_ai_chosen_questions(client, web_db, topic, categories):
    topic.categories = categories
    web_db.commit()

    page = topic_page(client, topic.id)

    assert page.index('id="notes"') < page.index("<h2>Timeline</h2>") < page.index('id="ai-questions"')
    assert f"Timeline {INTRODUCTION} Your notes have not been read yet. {BUTTON} {ONCE}" in (
        visible_text(page)
    )
    assert not is_grey(page, "timeline")
    assert '<ul class="timeline-list" id="timeline-list">' in page
    assert "<li>" not in rows_of(page)
    assert update_urls(page) == []


def test_a_topic_without_a_category_has_no_panel_and_nothing_is_read(client, web_db, topic, fake_provider):
    topic.categories = []
    web_db.commit()

    page = topic_page(client, topic.id)
    response = tap(client, topic)

    assert "Timeline" not in page
    assert 'id="timeline"' not in page
    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}"
    assert fake_provider.calls == []


def test_new_notes_make_no_extra_request(client, web_db, fake_provider):
    plain = make_topic(web_db, title="Plain")
    marked = make_history_topic(web_db)

    send_notes(client, plain.id, FIRST_NOTES)
    requests_of_plain = [call.system for call in fake_provider.calls]
    fake_provider.calls.clear()
    send_notes(client, marked.id, SECOND_NOTES)

    assert len(fake_provider.calls) == len(requests_of_plain)
    assert TIMELINE_SYSTEM_PROMPT not in [call.system for call in fake_provider.calls]
    assert "Your notes have not been read yet." in panel_text(topic_page(client, marked.id))


def test_without_notes_there_is_no_button(client, web_db):
    topic = make_history_topic(web_db)

    assert panel_text(topic_page(client, topic.id)) == "Add notes first."
    assert "<button" not in panel_of(topic_page(client, topic.id))


def test_one_unread_note_among_several(client, web_db, topic):
    web_db.scalars(select(NoteSource)).first().timeline_status = TimelineStatus.READ
    web_db.commit()

    assert panel_text(topic_page(client, topic.id)).startswith("1 of your 2 notes has not been read yet.")


@pytest.mark.parametrize("changes", [{}, OPENAI_MAKES_CARDS, CLAUDE_MAKES_CARDS])
def test_the_button_works_with_every_card_maker(client, web_app, topic, changes):
    web_app.state.settings = llm_settings(**changes)

    assert not is_grey(topic_page(client, topic.id), "timeline")


# --- One tap ---------------------------------------------------------------------------------------


def test_a_tap_shows_that_the_notes_are_being_read(client, topic, waiting_readings):
    response = tap(client, topic)

    assert panel_text(response.text) == WORKING
    assert "spinner" in response.text
    assert "<button" not in response.text
    assert update_urls(response.text) == [f"/topics/{topic.id}/timeline/progress?cards_before=0"]
    assert 'hx-trigger="every 2s"' in response.text
    # HTMX would throw the panel away if it were marked to go to a place of its own.
    assert "hx-swap-oob" not in panel_of(response.text)
    assert waiting_readings == [topic.id]
    assert panel_text(topic_page(client, topic.id)) == WORKING


def test_the_button_swaps_the_panel_and_cannot_be_pressed_twice(client, topic):
    button = panel_of(topic_page(client, topic.id)).split("<button")[1].split(">")[0]

    for attribute in [
        f'hx-post="/topics/{topic.id}/timeline"',
        'hx-target="#timeline"',
        'hx-swap="outerHTML"',
        'hx-disabled-elt="this"',
    ]:
        assert attribute in button


def test_the_update_after_the_reading_brings_the_list(client, topic, fake_provider):
    fake_provider.queue(FIRST)
    fake_provider.queue(SECOND)

    update = read_notes(client, topic)

    assert panel_text(update) == alone(NO_QUESTIONS_YET)
    assert "<button" not in update
    # Only what is inside the folded list is replaced, so it stays open or folded.
    assert "<details" not in update
    assert '<ul class="timeline-list" id="timeline-list" hx-swap-oob="innerHTML">' in update
    assert list_text(update) == (
        "On the timeline (2) from 1485 to 1509 Henry VII Kings of England "
        "from 1509 to 1547 Henry VIII Kings of England"
    )
    assert update_urls(update) == []
    assert list_text(topic_page(client, topic.id)) == list_text(update)


def test_things_without_a_year_are_listed_after_the_others(client, topic, fake_provider):
    undated = ruler("Henry VII", "1485", "1509") | {"when": "", "start": "", "end": ""}
    fake_provider.queue(things(undated))
    fake_provider.queue(SECOND)

    update = read_notes(client, topic)

    assert list_text(update).endswith("Henry VIII Kings of England no year Henry VII Kings of England")
    assert list_text(update).startswith("On the timeline (2) from 1509")


def test_a_reading_that_finds_nothing_says_so(client, topic, fake_provider):
    fake_provider.queue(things())
    fake_provider.queue(things())

    update = read_notes(client, topic)

    assert panel_text(update) == NOTHING_FOUND
    assert "<li>" not in rows_of(update)
    assert panel_text(topic_page(client, topic.id)) == NOTHING_FOUND


def test_nothing_is_changed_while_it_reads(client, topic, waiting_readings):
    page = topic_page(client, topic.id)
    tapped = tap(client, topic).text

    assert ask_for_update(client, page, tapped).status_code == 204


def test_only_unread_notes_are_read_and_marking_again_reads_nothing_twice(
    client, web_db, topic, fake_provider
):
    fake_provider.queue(FIRST)
    fake_provider.queue(SECOND)
    read_notes(client, topic)

    for categories in [[], ["history"]]:
        client.post(f"/topics/{topic.id}", data={"title": "England", "categories": categories})
    tap(client, topic)

    assert len(fake_provider.calls) == 2
    assert list_text(topic_page(client, topic.id)).startswith("On the timeline (2)")

    make_source(web_db, web_db.get(Topic, topic.id), text="More.")
    web_db.commit()
    fake_provider.queue(things())
    tap(client, topic)

    assert len(fake_provider.calls) == 3
    assert "<notes>\nMore.\n</notes>" in fake_provider.calls[2].user


def test_two_taps_at_once_start_one_reading(client, topic, waiting_readings, monkeypatch):
    mark = topic_panels.mark_timeline_reading_started

    def mark_slowly(db, marked_topic):
        # Long enough for the other tap to look at the state too, if nothing holds it back.
        time.sleep(0.2)
        mark(db, marked_topic)

    monkeypatch.setattr(topic_panels, "mark_timeline_reading_started", mark_slowly)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: tap(client, topic), range(2)))

    assert waiting_readings == [topic.id]
    assert [panel_text(response.text) for response in responses] == [WORKING, WORKING]


@pytest.mark.parametrize("status", [SourceStatus.PENDING, SourceStatus.GENERATING])
def test_grey_while_cards_are_made_from_notes(client, web_db, topic, fake_provider, status):
    make_source(web_db, topic, status=status)
    web_db.commit()

    page = topic_page(client, topic.id)
    response = tap(client, topic)

    assert is_grey(page, "timeline")
    assert panel_text(page).endswith(f"{BUTTON} {CARDS_BEING_MADE}")
    assert panel_text(response.text) == panel_text(page)
    assert fake_provider.calls == []


def test_a_search_for_ai_chosen_questions_does_not_make_it_grey(client, web_db, topic):
    make_source(web_db, topic, text="", ai_chosen=True, status=SourceStatus.GENERATING)
    web_db.commit()

    assert not is_grey(topic_page(client, topic.id), "timeline")


def test_when_notes_are_done_the_panel_is_brought_up_to_date(client, web_db, topic):
    notes = make_source(web_db, topic, status=SourceStatus.GENERATING)
    web_db.commit()
    page = topic_page(client, topic.id)
    assert is_grey(page, "timeline")
    notes.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert not is_grey(update, "timeline")
    assert 'hx-swap-oob="true"' in panel_of(update).split(">")[0]
    assert "<details" not in update


def test_an_update_about_notes_brings_no_panel_to_a_topic_without_one(client, web_db):
    notes = make_source(web_db, make_topic(web_db), status=SourceStatus.GENERATING)
    web_db.commit()
    page = client.get(f"/topics/{notes.topic_id}").text
    notes.status = SourceStatus.DONE
    web_db.commit()

    assert 'id="timeline"' not in ask_for_update(client, page).text


@pytest.mark.parametrize("action", ["delete", "unmark"])
def test_updates_of_a_topic_without_a_timeline_leave_the_page(client, topic, waiting_readings, action):
    page = topic_page(client, topic.id)
    tapped = tap(client, topic).text
    if action == "delete":
        client.post(f"/topics/{topic.id}/delete")
    else:
        client.post(f"/topics/{topic.id}", data={"title": "England"})

    update = ask_for_update(client, page, tapped)

    expected = "/topics" if action == "delete" else f"/topics/{topic.id}"
    assert update.headers["HX-Redirect"] == expected


def test_a_tap_for_an_unknown_topic_is_404(client, fake_provider):
    assert client.post("/topics/999/timeline").status_code == 404
    assert fake_provider.calls == []


# --- Notes that change -----------------------------------------------------------------------------


def read_both(client, topic: Topic, fake_provider: FakeProvider) -> None:
    fake_provider.queue(FIRST)
    fake_provider.queue(SECOND)
    read_notes(client, topic)


def saved_names(web_db) -> list[str]:
    web_db.expire_all()
    return list(web_db.scalars(select(TimelineEntry.name).order_by(TimelineEntry.id)))


def test_regenerate_leaves_the_timeline_alone(client, web_db, topic, fake_provider):
    read_both(client, topic, fake_provider)
    notes = web_db.scalars(select(NoteSource)).first()

    client.post(f"/sources/{notes.id}/regenerate")

    assert TIMELINE_SYSTEM_PROMPT not in [call.system for call in fake_provider.calls[2:]]
    assert saved_names(web_db) == ["Henry VII", "Henry VIII"]
    assert BUTTON not in panel_of(topic_page(client, topic.id))


def test_deleted_notes_take_their_part_of_the_list(client, web_db, topic, fake_provider):
    read_both(client, topic, fake_provider)
    notes = web_db.scalars(select(NoteSource)).first()

    client.post(f"/sources/{notes.id}/delete")

    assert saved_names(web_db) == ["Henry VIII"]
    assert list_text(topic_page(client, topic.id)).startswith("On the timeline (1)")


def test_a_deleted_topic_takes_its_list(client, web_db, topic, fake_provider):
    read_both(client, topic, fake_provider)

    client.post(f"/topics/{topic.id}/delete")

    assert saved_names(web_db) == []


# --- Failures --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure, problem",
    [
        (
            LLMError("No answer."),
            "There is a problem with the model that makes the cards. No answer.",
        ),
        (RuntimeError("boom"), "Something went wrong: boom"),
    ],
    ids=["a failed request", "a crash"],
)
def test_a_failure_halfway_is_told_and_the_button_tries_again(
    client, web_db, topic, fake_provider, failure, problem
):
    fake_provider.queue(FIRST)
    fake_provider.queue(failure)

    update = read_notes(client, topic)

    expected = (
        f"Not all your notes were read. {problem} 1 of your 2 notes has not been read yet. {BUTTON} {ONCE} "
        f"{COSTS}"
    )
    assert panel_text(update) == alone(expected)
    assert '<p class="error">' in panel_of(update)
    assert list_text(update).startswith("On the timeline (1)")
    web_db.expire_all()
    assert [source.status for source in web_db.scalars(select(NoteSource))] == [SourceStatus.DONE] * 2

    fake_provider.queue(SECOND)
    update = read_notes(client, topic)

    assert "Not all your notes" not in update
    assert list_text(update).startswith("On the timeline (2)")


def test_a_reading_interrupted_by_a_restart_is_told_and_the_button_works(
    client, web_app, topic, fake_provider, waiting_readings
):
    from quiz.web.app import create_app

    tap(client, topic)

    restarted = create_app(web_app.state.settings, fake_provider, run_jobs_in_background=False)
    page = topic_page(TestClient(restarted), topic.id)

    assert panel_text(page) == (
        "Not all your notes were read. The app was stopped while reading them. "
        f"Your notes have not been read yet. {BUTTON} {ONCE} {COSTS}"
    )
    assert fake_provider.calls == []


def test_a_reading_in_the_background_blocks_a_restore(tmp_path):
    from quiz.web.app import create_app

    held = HeldJob()
    provider = FakeProvider([FIRST], before_answer=held.wait)
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'thread.db'}")
    app = create_app(settings=settings, provider=provider)
    with app.state.session_factory() as db:
        topic = make_history_topic(db, FIRST_NOTES)
        make_card(db, db.get(NoteSource, 1))
        db.commit()
    client = TestClient(app)

    with held.released_at_the_end():
        tap(client, topic)
        assert len(job_threads()) == 1
        assert a_job_is_running()
        assert client.get(f"/topics/{topic.id}/timeline/progress").status_code == 204

    assert len(provider.calls) == 1
    assert list_text(topic_page(client, topic.id)).startswith("On the timeline (1)")


def test_cards_made_from_notes_with_the_number_of_a_topic_are_not_its_timeline_job(
    client, web_app, web_db, fake_provider
):
    england = make_history_topic(web_db)
    other_notes = make_source(web_db, make_topic(web_db))
    make_source(web_db, england, text=FIRST_NOTES)
    web_db.commit()
    assert other_notes.id == england.id
    held = HeldJob()
    fake_provider.before_answer = held.wait
    web_app.state.run_jobs_in_background = True

    with held.released_at_the_end():
        client.post(f"/sources/{other_notes.id}/regenerate", headers={"HX-Request": "true"})
        assert len(job_threads()) == 1

        assert not timeline_job.is_running(england.id)
        assert not is_grey(topic_page(client, england.id), "timeline")
        tap(client, england)
        assert len(job_threads()) == 2


def test_a_reading_that_finishes_elsewhere_is_shown(client, web_app, topic, waiting_readings):
    page = topic_page(client, topic.id)
    tapped = tap(client, topic).text
    finish_reading(web_app, topic.id, FIRST, SECOND)

    update = ask_for_update(client, page, tapped).text

    assert list_text(update).startswith("On the timeline (2)")


# --- The questions ---------------------------------------------------------------------------------

THREE_NOTES = (
    "Henry VII ruled from 1485 to 1509. Henry VIII ruled from 1509 to 1547. "
    "Edward VI ruled from 1547 to 1553."
)
THREE = things(
    ruler("Henry VII", "1485", "1509"),
    ruler("Henry VIII", "1509", "1547"),
    ruler("Edward VI", "1547", "1553"),
)


@pytest.fixture
def three_kings(web_db) -> Topic:
    return make_history_topic(web_db, THREE_NOTES)


def title_of_questions(page: str) -> str:
    return re.search(r'<span id="cards-timeline-title"[^>]*>(.*?)</span>', page).group(1)


def questions_of(web_db) -> list[Card]:
    web_db.expire_all()
    return list(web_db.scalars(select(Card).where(Card.kind == Kind.TIMELINE_ORDER).order_by(Card.id)))


def test_one_tap_reads_the_notes_and_makes_the_questions(client, web_db, three_kings, fake_provider):
    fake_provider.queue(THREE)
    page = topic_page(client, three_kings.id)

    update = ask_for_update(client, page, tap(client, three_kings).text)

    assert panel_text(update.text) == alone('1 new question, first in "Timeline questions" below.')
    # The page then asks for its lists again, which have the new question.
    assert says_cards_changed(update)
    assert [card.question for card in questions_of(web_db)] == ["Kings of England: who ruled when?"]
    assert title_of_questions(topic_page(client, three_kings.id)) == "Timeline questions (1)"
    assert len(fake_provider.calls) == 1


def test_several_new_questions_are_counted(client, web_db, fake_provider):
    popes = [
        ruler("Pope A", "1001", "1002", group="Popes"),
        ruler("Pope B", "1003", "1004", group="Popes"),
        ruler("Pope C", "1005", "1006", group="Popes"),
    ]
    text = THREE_NOTES + " " + " ".join(f"{pope['quote']}." for pope in popes)
    topic = make_history_topic(web_db, text)
    fake_provider.queue(things(*THREE["things"], *popes))

    update = read_notes(client, topic)

    assert panel_text(update) == alone('2 new questions, first in "Timeline questions" below.')


def test_with_too_little_it_says_why_there_are_no_questions(client, web_db, topic, fake_provider):
    fake_provider.queue(FIRST)
    fake_provider.queue(SECOND)

    assert panel_text(read_notes(client, topic)) == alone(NO_QUESTIONS_YET)
    # Also after a reload.
    assert panel_text(topic_page(client, topic.id)) == alone(NO_QUESTIONS_YET)

    make_source(web_db, web_db.get(Topic, topic.id), text="More notes.")
    web_db.commit()

    # The unread notes may bring what is missing.
    assert "No questions yet" not in panel_text(topic_page(client, topic.id))


def test_questions_are_made_from_what_was_read_before_a_failure(client, web_db, three_kings, fake_provider):
    make_source(web_db, web_db.get(Topic, three_kings.id), text=SECOND_NOTES)
    web_db.commit()
    fake_provider.queue(THREE)
    fake_provider.queue(LLMError("No answer."))

    update = read_notes(client, three_kings)

    assert panel_text(update).startswith(
        '1 new question, first in "Timeline questions" below. Not all your notes were read.'
    )
    assert len(questions_of(web_db)) == 1


def test_a_failure_without_new_questions_does_not_speak_of_them(client, topic, fake_provider):
    fake_provider.queue(LLMError("No answer."))

    update = read_notes(client, topic)

    assert panel_text(update).startswith("Not all your notes were read.")
    assert NO_QUESTIONS_YET not in panel_text(update)
    assert "new question" not in panel_text(update)


def test_questions_that_could_not_be_saved_are_said_to_have_failed(
    client, web_db, three_kings, fake_provider, monkeypatch
):
    def crash(*args, **kwargs):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(timeline_job, "make_card", crash)
    fake_provider.queue(THREE)

    update = read_notes(client, three_kings)

    assert panel_text(update) == alone(f"{QUESTIONS_NOT_MADE} {NOT_MADE_YET} {BUTTON}")
    assert f'<p class="error">{QUESTIONS_NOT_MADE}</p>' in panel_of(update)
    assert questions_of(web_db) == []
    # After a reload nothing tells the failure apart from questions that are still to be made.
    assert panel_text(topic_page(client, three_kings.id)) == alone(f"{NOT_MADE_YET} {BUTTON}")

    monkeypatch.undo()

    update = read_notes(client, three_kings)

    assert panel_text(update) == alone('1 new question, first in "Timeline questions" below.')


def test_the_panel_waits_until_the_questions_are_saved(tmp_path, monkeypatch):
    from quiz.web.app import create_app

    held = HeldJob()
    add_cards = timeline_job.add_timeline_cards

    def add_slowly(session_factory, topic_id):
        held.wait()
        return add_cards(session_factory, topic_id)

    monkeypatch.setattr(timeline_job, "add_timeline_cards", add_slowly)
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'thread.db'}")
    app = create_app(settings=settings, provider=FakeProvider([THREE]))
    with app.state.session_factory() as db:
        topic = make_history_topic(db, THREE_NOTES)
    client = TestClient(app)
    page = topic_page(client, topic.id)

    with held.released_at_the_end():
        tapped = tap(client, topic).text
        assert held.reached.wait(timeout=5)
        # All notes are read by now.
        assert ask_for_update(client, page, tapped).status_code == 204
        assert panel_text(topic_page(client, topic.id)) == WORKING

    assert panel_text(ask_for_update(client, page, tapped).text).startswith("1 new question")


@pytest.mark.parametrize("moment", ["before counting", "after counting"])
def test_a_job_that_ends_while_the_panel_is_read_is_counted_right(
    client, web_app, web_db, monkeypatch, moment
):
    topic = make_topic(web_db, categories=["history"])
    kings = [("Henry VII", 1485, 1509), ("Henry VIII", 1509, 1547), ("Edward VI", 1547, 1553)]
    notes = add_notes(web_db, topic, *[timeline_entry(*king) for king in kings])
    notes.timeline_status = TimelineStatus.READ
    web_db.commit()
    # A job that has read the notes and still has their question to save.
    jobs = [topic.id]
    monkeypatch.setattr(timeline_job, "is_running", lambda topic_id: topic_id in jobs)
    page = topic_page(client, topic.id)
    count = panel_module.count_timeline_cards

    def finish_the_job() -> None:
        if jobs:
            timeline_job.add_timeline_cards(web_app.state.session_factory, jobs.pop())

    def count_and_finish(db, topic_id: int) -> int:
        if moment == "before counting":
            finish_the_job()
        card_count = count(db, topic_id)
        finish_the_job()
        return card_count

    monkeypatch.setattr(panel_module, "count_timeline_cards", count_and_finish)

    shown = ask_for_update(client, page)
    # A page that is still told that the job runs asks once more.
    if shown.status_code == 204:
        shown = ask_for_update(client, page)

    assert panel_text(shown.text).startswith("1 new question")


def test_the_questions_stay_when_the_topic_is_unmarked_and_no_more_are_made(
    client, web_db, three_kings, fake_provider
):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)

    client.post(f"/topics/{three_kings.id}", data={"title": "England"})

    assert title_of_questions(topic_page(client, three_kings.id)) == "Timeline questions (1)"


def test_regenerate_leaves_the_questions_and_does_not_count_them_as_new(
    client, web_db, three_kings, fake_provider
):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)
    (question,) = questions_of(web_db)
    notes = web_db.scalars(select(NoteSource)).one()

    response = client.post(f"/sources/{notes.id}/regenerate")
    page = client.get(response.headers["HX-Redirect"]).text

    assert [card.id for card in questions_of(web_db)] == [question.id]
    # The fake provider has no more answers, so no cards could be made from the notes.
    assert "card ready" not in visible_text(page)
    assert "Making cards stopped early" not in page
    assert "No cards made:" in visible_text(page)


def test_deleted_notes_take_their_questions(client, web_db, three_kings, fake_provider):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)
    notes = web_db.scalars(select(NoteSource)).one()

    client.post(f"/sources/{notes.id}/delete")

    assert questions_of(web_db) == []


def test_the_card_list_shows_a_timeline_question_with_its_answer(client, three_kings, fake_provider):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)

    text = visible_text(topic_page(client, three_kings.id))

    assert "Place in time Kings of England: who ruled when?" in text
    assert "from 1485 to 1509 → Henry VII" in text


def test_the_type_can_be_switched_off(client, web_db, three_kings, fake_provider):
    make_card(web_db, web_db.get(NoteSource, 1), question="Who built Nonsuch Palace?")
    web_db.commit()
    fake_provider.queue(THREE)
    read_notes(client, three_kings)
    settings_page = client.get("/settings").text
    assert 'value="timeline_order" checked' in settings_page
    assert "Place in time" in visible_text(settings_page)

    kinds = [kind for kind in Kind if kind != Kind.TIMELINE_ORDER]
    client.post("/settings", data={"questions_per_day": "10", "kinds": kinds, "color_scheme": "violet"})
    quiz = start_quiz(client).text

    assert "Card 1 of 1" in quiz
    assert "Who built Nonsuch Palace?" in quiz


def test_new_notes_without_new_questions_say_so_when_the_list_has_enough(
    client, web_db, three_kings, fake_provider
):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)
    make_source(web_db, web_db.get(Topic, three_kings.id), text=SECOND_NOTES)
    web_db.commit()
    fake_provider.queue(SECOND)

    update = read_notes(client, three_kings)

    assert panel_text(update) == alone(f"{NO_NEW_QUESTIONS} {QUESTIONS_BELOW}")


def test_the_panel_says_where_the_questions_are_also_after_a_reload(
    client, web_db, three_kings, fake_provider
):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)

    assert panel_text(topic_page(client, three_kings.id)) == alone(QUESTIONS_BELOW)

    (question,) = questions_of(web_db)
    client.post(f"/cards/{question.id}/remove")

    # A removed question is not made again, and is not in the list.
    assert panel_text(topic_page(client, three_kings.id)) == SECOND_TIMELINE_LATER
    assert "<button" not in panel_of(topic_page(client, three_kings.id))


def delete_the_notes_of_the_only_question(client, web_db, topic: Topic, fake_provider) -> None:
    """Two notes with the same kings. The question belongs to the first, which is then deleted."""
    make_source(web_db, web_db.get(Topic, topic.id), text=THREE_NOTES)
    web_db.commit()
    fake_provider.queue(THREE)
    fake_provider.queue(THREE)
    read_notes(client, topic)
    first_notes = web_db.scalars(select(NoteSource).order_by(NoteSource.id)).first()
    client.post(f"/sources/{first_notes.id}/delete")


@pytest.mark.parametrize("changes", [{}, CLAUDE_MAKES_CARDS], ids=["no search", "can search"])
def test_the_button_makes_the_questions_that_are_missing_without_reading(
    client, web_app, web_db, three_kings, fake_provider, changes
):
    web_app.state.settings = llm_settings(**changes)
    delete_the_notes_of_the_only_question(client, web_db, three_kings, fake_provider)
    assert questions_of(web_db) == []

    page = topic_page(client, three_kings.id)

    assert panel_text(page) == alone(f"{NOT_MADE_YET} {BUTTON}")
    assert not is_grey(page, "timeline")

    response = tap(client, three_kings)

    # The job makes them, and the next update of the page brings them.
    assert panel_text(response.text) == WORKING
    update = ask_for_update(client, page, response.text)
    assert panel_text(update.text) == alone('1 new question, first in "Timeline questions" below.')
    assert says_cards_changed(update)
    assert update_urls(update.text) == []
    # No model is asked, so it costs nothing.
    assert len(fake_provider.calls) == 2
    assert len(questions_of(web_db)) == 1
    assert "<button" not in panel_of(topic_page(client, three_kings.id))


def test_the_missing_questions_are_not_made_while_cards_are_made(client, web_db, three_kings, fake_provider):
    delete_the_notes_of_the_only_question(client, web_db, three_kings, fake_provider)
    notes = make_source(web_db, web_db.get(Topic, three_kings.id), status=SourceStatus.GENERATING)
    notes.timeline_status = TimelineStatus.READ
    web_db.commit()

    page = topic_page(client, three_kings.id)
    tap(client, three_kings)

    assert is_grey(page, "timeline")
    assert panel_text(page) == alone(f"{NOT_MADE_YET} {BUTTON} {CARDS_BEING_MADE}")
    assert questions_of(web_db) == []


def regenerate_questions(page: str) -> list[str]:
    """What "Regenerate cards" asks before it does anything, once per notes."""
    return re.findall(r'hx-post="/sources/\d+/regenerate"\s+hx-confirm="([^"]*)"', page)


def test_regenerate_says_that_the_timeline_questions_stay(client, three_kings, fake_provider):
    (before,) = regenerate_questions(topic_page(client, three_kings.id))
    assert TIMELINE_QUESTIONS_STAY not in before

    fake_provider.queue(THREE)
    read_notes(client, three_kings)

    for shown in (topic_page(client, three_kings.id), ask_for_card_lists(client, three_kings.id)):
        (question,) = regenerate_questions(shown)
        assert question.endswith(TIMELINE_QUESTIONS_STAY)


# --- With "Place in time" off --------------------------------------------------------------------

PLACE_IN_TIME_OFF = 'Switch on "Place in time" in Settings to make timeline questions.'


def switch_place_in_time_off(client) -> None:
    kinds = [kind for kind in Kind if kind != Kind.TIMELINE_ORDER]
    form = {"questions_per_day": "10", "kinds": kinds, "color_scheme": "violet", "ai_chosen": "on"}
    client.post("/settings", data=form)


def test_grey_with_place_in_time_off_and_nothing_is_read(client, topic, fake_provider):
    switch_place_in_time_off(client)

    page = topic_page(client, topic.id)
    response = tap(client, topic)

    assert is_grey(page, "timeline")
    assert panel_text(page).endswith(f"{BUTTON} {PLACE_IN_TIME_OFF}")
    assert panel_text(response.text) == panel_text(page)
    assert fake_provider.calls == []


def test_grey_with_place_in_time_off_and_nothing_is_searched(client, web_app, web_db, fake_provider):
    topic = make_history_topic(web_db, "Stephen was a king.")
    read_without_searching(web_app, web_db, topic, things(undated_ruler("Stephen")))
    switch_place_in_time_off(client)

    page = topic_page(client, topic.id)
    tap(client, topic)

    assert is_grey(page, "timeline")
    assert panel_text(page).endswith(alone(f"{BUTTON} {PLACE_IN_TIME_OFF}"))
    assert fake_provider.calls == []


# --- Years that the notes don't have ---------------------------------------------------------------

BROKE_OFF = "The connection to Claude broke off during the search. It may still have cost money."
NOT_FROM_YOUR_NOTES = "* AI-chosen. The years with a link are not from your notes. They can be wrong."
ONE_MISSING = "1 person or period on your timeline has no year yet."
TWO_MISSING = "2 people or periods on your timeline have no year yet."
LINK = f'<a href="{SEARCHED_PAGE}" target="_blank" rel="noopener noreferrer">List of kings</a> (example.com)'

KINGS_NOTES = "Henry VII ruled from 1485 to 1509. Stephen was a king. John was a king."
KINGS = things(ruler("Henry VII", "1485", "1509"), undated_ruler("Stephen"), undated_ruler("John"))
FOUND = search_result(years_found("Stephen", "1135", "1154"), years_found("John", "1199", "1216"))
QUESTION = "Kings of England: who ruled when?"


@pytest.fixture
def kings(web_db) -> Topic:
    return make_history_topic(web_db, KINGS_NOTES)


def switch_ai_chosen_questions(client, on: bool) -> None:
    form = {"questions_per_day": "10", "kinds": list(Kind), "color_scheme": "violet"}
    client.post("/settings", data=form | ({"ai_chosen": "on"} if on else {}))


def fail_the_search(client, kings: Topic, fake_provider) -> str:
    """Tap, with notes that are read and a search that breaks off. Returns the update after it."""
    fake_provider.queue(KINGS)
    fake_provider.queue(LLMError(BROKE_OFF))
    return read_notes(client, kings)


def searches(fake_provider) -> int:
    return sum(call.searched for call in fake_provider.calls)


def read_without_searching(web_app, web_db, topic: Topic, *responses: dict) -> None:
    """The notes are read, and the years they don't have are still to be looked up."""
    mark_timeline_reading_started(web_db, web_db.get(Topic, topic.id))
    web_db.commit()
    finish_reading(web_app, topic.id, *responses)


def test_the_button_says_that_looking_up_years_costs_extra(client, kings):
    assert panel_text(topic_page(client, kings.id)).endswith(f"{BUTTON} {ONCE} {COSTS}")


@pytest.mark.parametrize("why", ["can't search", "switched off"])
def test_without_a_search_all_works_as_before(client, web_app, kings, fake_provider, why):
    if why == "switched off":
        switch_ai_chosen_questions(client, False)
    else:
        web_app.state.settings = llm_settings(**OPENAI_MAKES_CARDS)
    assert panel_text(topic_page(client, kings.id)).endswith(f"{BUTTON} {ONCE}")
    fake_provider.queue(KINGS)

    update = read_notes(client, kings)

    assert searches(fake_provider) == 0
    assert panel_text(update) == alone(NO_QUESTIONS_YET)
    assert "<button" not in panel_of(topic_page(client, kings.id))
    assert "no year Stephen" in list_text(update)


def test_the_years_that_are_found_are_on_the_list_with_their_links(client, kings, fake_provider):
    fake_provider.queue(KINGS)
    fake_provider.queue(FOUND)

    update = read_notes(client, kings)

    assert panel_text(update) == alone('1 new question, first in "Timeline questions" below.')
    assert searches(fake_provider) == 1
    assert list_text(update) == (
        "On the timeline (3) "
        "1135 - 1154 Stephen Kings of England Years from: List of kings (example.com) "
        "1199 - 1216 John Kings of England Years from: List of kings (example.com) "
        "from 1485 to 1509 Henry VII Kings of England"
    )
    assert rows_of(update).count(LINK) == 2
    # The link says that the year is not from the notes. The cards are marked.
    assert "AI-chosen" not in rows_of(update)
    assert list_text(topic_page(client, kings.id)) == list_text(update)


def test_a_failed_search_keeps_the_button_and_says_why(client, web_db, kings, fake_provider):
    update = fail_the_search(client, kings, fake_provider)

    expected = f"No years were added. {BROKE_OFF} {TWO_MISSING} {BUTTON} {COSTS}"
    assert panel_text(update) == alone(expected)
    assert not is_grey(update, "timeline")
    # Also after a reload, and nothing is searched again by itself.
    assert panel_text(topic_page(client, kings.id)) == alone(expected)
    assert searches(fake_provider) == 1


def test_a_tap_that_searches_nothing_drops_why_the_last_search_failed(client, web_db, kings, fake_provider):
    fail_the_search(client, kings, fake_provider)
    make_source(web_db, kings, text=SECOND_NOTES)
    web_db.commit()
    fake_provider.queue(LLMError("No answer."))

    update = read_notes(client, kings)

    assert searches(fake_provider) == 1
    assert "Not all your notes were read." in panel_text(update)
    assert "No years were added" not in panel_text(update)


@pytest.fixture
def held_jobs(web_app, monkeypatch) -> Iterator[list[int]]:
    """Jobs that a tap starts in their real thread, where they stay at work: the ids of their topics. That the
    thread runs is all that says that years are looked up.
    """
    started, held = [], HeldJob()

    def start_and_note(run, args, key):
        _session_factory, _make_card_maker, topic_id, _can_search = args
        started.append(topic_id)
        return start_thread(run, args, key)

    monkeypatch.setattr(helpers, "start_thread", start_and_note)
    monkeypatch.setattr(timeline_job, "run_timeline", held.wait)
    web_app.state.run_jobs_in_background = True
    with held.released_at_the_end():
        yield started


def test_a_tap_that_only_searches_says_so(client, web_app, web_db, kings, held_jobs):
    read_without_searching(web_app, web_db, kings, KINGS)

    response = tap(client, kings)

    assert panel_text(response.text) == WORKING
    assert update_urls(response.text) == [f"/topics/{kings.id}/timeline/progress?cards_before=0"]
    assert panel_text(topic_page(client, kings.id)) == WORKING
    assert held_jobs == [kings.id]
    assert a_job_is_running()


def test_a_reload_during_the_search_after_the_reading_says_that_it_works(tmp_path):
    from quiz.web.app import create_app

    held = HeldJob()
    provider = FakeProvider([KINGS, FOUND], before_answer=held.wait_at_a_search)
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'thread.db'}", **CLAUDE_MAKES_CARDS)
    app = create_app(settings=settings, provider=provider)
    with app.state.session_factory() as db:
        topic = make_history_topic(db, KINGS_NOTES)
    client = TestClient(app)

    with held.released_at_the_end():
        tap(client, topic)
        assert held.reached.wait(timeout=5)
        assert panel_text(topic_page(client, topic.id)) == WORKING

    assert panel_text(topic_page(client, topic.id)) == alone(QUESTIONS_BELOW)


def test_the_button_looks_up_years_without_reading_again(client, web_app, web_db, kings, fake_provider):
    read_without_searching(web_app, web_db, kings, KINGS)
    fake_provider.queue(FOUND)
    assert panel_text(topic_page(client, kings.id)) == alone(f"{TWO_MISSING} {BUTTON} {COSTS}")

    update = read_notes(client, kings)

    assert [call.searched for call in fake_provider.calls] == [True]
    assert panel_text(update) == alone('1 new question, first in "Timeline questions" below.')
    assert "<button" not in panel_of(topic_page(client, kings.id))


def test_two_taps_at_once_start_one_search(client, web_app, web_db, kings, held_jobs, monkeypatch):
    read_without_searching(web_app, web_db, kings, KINGS)
    mark = topic_panels.mark_timeline_reading_started

    def mark_slowly(db, marked_topic):
        time.sleep(0.2)
        mark(db, marked_topic)

    monkeypatch.setattr(topic_panels, "mark_timeline_reading_started", mark_slowly)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: tap(client, kings), range(2)))

    assert held_jobs == [kings.id]
    assert [panel_text(response.text) for response in responses] == [WORKING, WORKING]


def test_a_search_switched_off_after_the_page_was_loaded_does_not_happen(
    client, web_app, web_db, kings, fake_provider
):
    read_without_searching(web_app, web_db, kings, KINGS)
    assert BUTTON in panel_text(topic_page(client, kings.id))
    switch_ai_chosen_questions(client, False)

    response = tap(client, kings)

    assert fake_provider.calls == []
    assert panel_text(response.text) == alone(NO_QUESTIONS_YET)


def test_one_missing_year_is_said_in_the_singular(client, web_app, web_db, kings):
    read_without_searching(web_app, web_db, kings, things(undated_ruler("Stephen")))

    assert panel_text(topic_page(client, kings.id)).startswith(ONE_MISSING)


def test_the_line_about_no_questions_waits_until_all_is_looked_up(client, web_db, kings, fake_provider):
    update = fail_the_search(client, kings, fake_provider)
    assert "No questions yet" not in panel_text(update)

    fake_provider.queue(search_result())
    update = read_notes(client, kings)

    assert panel_text(update) == alone(NO_QUESTIONS_YET)
    assert panel_text(topic_page(client, kings.id)) == alone(NO_QUESTIONS_YET)


def test_no_questions_although_three_things_have_a_year(client, web_db, fake_provider):
    topic = make_history_topic(web_db, THREE_NOTES)
    one_of_each_group = [
        thing | {"group": group}
        for thing, group in zip(THREE["things"], ["Tudors", "Kings", "Princes"], strict=True)
    ]
    fake_provider.queue(things(*one_of_each_group))

    assert panel_text(read_notes(client, topic)) == alone(NO_QUESTIONS_YET)


# --- A question with a year from the internet ------------------------------------------------------


def make_question_with_searched_years(client, kings: Topic, fake_provider) -> None:
    fake_provider.queue(KINGS)
    fake_provider.queue(FOUND)
    read_notes(client, kings)


def answer_rightly(page: QuizPage) -> QuizPage:
    for name in ["Stephen", "John", "Henry VII"]:
        page = page.tap(name)
    return page.tap("Check")


def test_the_question_is_marked_and_the_answer_has_the_links(client, web_db, kings, fake_provider):
    make_question_with_searched_years(client, kings, fake_provider)
    (question,) = questions_of(web_db)
    assert question.ai_chosen

    page = start_quiz(client)

    assert "* AI-chosen" in page.text
    assert SEARCHED_PAGE not in page.html

    page = answer_rightly(page)

    assert page.html.count(LINK) == 2
    assert page.text.count("Years from:") == 2
    assert NOT_FROM_YOUR_NOTES in page.text
    assert "Stephen was a king" in page.text


def test_the_history_shows_the_links_of_the_years(client, kings, fake_provider):
    make_question_with_searched_years(client, kings, fake_provider)
    answer_rightly(start_quiz(client))

    (day,) = set(re.findall(r'href="(/history/[0-9-]+)"', client.get("/history").text))
    history = client.get(day).text

    assert history.count(LINK) == 2
    text = visible_text(history)
    assert "Right answer and your notes" in text
    assert "1135 - 1154: List of kings (example.com)" in text
    assert NOT_FROM_YOUR_NOTES in text
    assert "This is not from your notes" not in text


def test_a_question_without_searched_years_is_as_before(client, three_kings, fake_provider):
    fake_provider.queue(THREE)
    read_notes(client, three_kings)

    page = start_quiz(client)
    for name in ["Henry VII", "Henry VIII", "Edward VI"]:
        page = page.tap(name)
    page = page.tap("Check")

    assert "AI-chosen" not in page.text


def test_such_a_question_is_not_asked_while_ai_chosen_questions_are_off(client, kings, fake_provider):
    make_question_with_searched_years(client, kings, fake_provider)
    switch_ai_chosen_questions(client, False)

    assert client.post("/quiz/start").text.count("Card 1 of") == 0

    switch_ai_chosen_questions(client, True)
    assert QUESTION in start_quiz(client).text


def test_such_a_question_stays_with_the_timeline_and_is_not_an_ai_chosen_question(
    client, web_db, kings, fake_provider
):
    make_source(web_db, kings, text="Notes with a card.")
    web_db.commit()
    fake_provider.queue(KINGS)
    fake_provider.queue(things())
    fake_provider.queue(FOUND)
    read_notes(client, kings)

    page = topic_page(client, kings.id)

    assert title_of_questions(page) == "Timeline questions (1)"
    assert "AI-chosen cards (0)" in visible_text(page)
    assert count_ai_chosen_cards(web_db, kings.id) == 0
    assert known_questions(web_db, kings.id) == [QUESTION]
    ai_panel = ai_questions_panel(llm_settings(**CLAUDE_MAKES_CARDS), web_db, web_db.get(Topic, kings.id))
    assert (ai_panel.why_grey, ai_panel.card_count) == ("", 0)


def test_a_search_that_adds_no_question_says_so(client, web_app, web_db, fake_provider):
    topic = make_history_topic(web_db, THREE_NOTES + " Stephen was a king.")
    read_without_searching(web_app, web_db, topic, things(*THREE["things"], undated_ruler("Stephen")))
    fake_provider.queue(search_result())

    update = read_notes(client, topic)

    assert panel_text(update) == alone(f"{NO_NEW_QUESTIONS} {QUESTIONS_BELOW}")
