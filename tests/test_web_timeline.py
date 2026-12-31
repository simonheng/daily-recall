"""The panel "Timeline" on the topic page: who has it, its button and its list. Nothing reads notes but that
button.
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select

from quiz.generation.timeline_job import run_timeline
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.timeline import TIMELINE_SYSTEM_PROMPT
from quiz.models import NoteSource, SourceStatus, TimelineEntry, TimelineStatus, Topic
from quiz.web.routes import topics as topic_routes
from tests.factories import make_card, make_source, make_topic
from tests.llm_settings import CLAUDE_MAKES_CARDS, OPENAI_MAKES_CARDS, llm_settings
from tests.progress_page import ask_for_update, update_urls, visible_text
from tests.raw_cards import ruler, things

BUTTON = "Find people and events"
INTRODUCTION = "The people, events and empires in your notes, with their years."
ONCE = "The model that makes your cards reads these notes once."
READING = "Reading your notes. This can take a few minutes, and you can leave this page."
CARDS_BEING_MADE = "Cards are being made from your notes. You can use this when they are done."

FIRST_NOTES = "Henry VII ruled from 1485 to 1509."
SECOND_NOTES = "Henry VIII ruled from 1509 to 1547."
FIRST = things(ruler("Henry VII", "1485", "1509"))
SECOND = things(ruler("Henry VIII", "1509", "1547"))


def make_history_topic(db, *texts: str) -> Topic:
    topic = make_topic(db, title="England")
    topic.categories = ["history"]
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
    monkeypatch.setattr(topic_routes, "start_timeline", lambda request, topic_id: started.append(topic_id))
    return started


def topic_page(client, topic: Topic) -> str:
    return client.get(f"/topics/{topic.id}").text


def tap(client, topic: Topic) -> Response:
    return client.post(f"/topics/{topic.id}/timeline", headers={"HX-Request": "true"})


def read_notes(client, topic: Topic) -> str:
    """Tap the button, and return what the update after it brings."""
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    return ask_for_update(client, page, tapped).text


def finish_reading(web_app, topic_id: int, *responses: dict | Exception) -> None:
    provider = FakeProvider(list(responses))
    run_timeline(web_app.state.session_factory, lambda: provider, topic_id)


def panel_of(page: str) -> str:
    """The part that changes above the list: the button, the spinner or a sentence."""
    return re.search(r'<div id="timeline".*?</div>', page, re.DOTALL).group(0)


def panel_text(page: str) -> str:
    return visible_text(panel_of(page))


def rows_of(page: str) -> str:
    return re.search(r'<ul class="timeline-list" id="timeline-list"[^>]*>(.*?)</ul>', page, re.DOTALL).group(
        1
    )


def list_text(page: str) -> str:
    """The title of the folded list and its rows. The style sheet hides a list without rows."""
    title = re.search(r'<span id="timeline-title"[^>]*>(.*?)</span>', page).group(1)
    return visible_text(f"{title} {rows_of(page)}")


def is_grey(page: str) -> bool:
    return "disabled aria-describedby" in panel_of(page)


# --- Who has the panel -----------------------------------------------------------------------------


@pytest.mark.parametrize("categories", [["history"], ["philosophy"]])
def test_a_marked_topic_has_the_panel_above_the_ai_chosen_questions(client, web_db, topic, categories):
    topic.categories = categories
    web_db.commit()

    page = topic_page(client, topic)

    assert page.index('id="notes"') < page.index("<h2>Timeline</h2>") < page.index('id="ai-questions"')
    assert f"Timeline {INTRODUCTION} 2 of your 2 notes have not been read yet. {BUTTON} {ONCE}" in (
        visible_text(page)
    )
    assert not is_grey(page)
    assert "<li>" not in rows_of(page)
    assert update_urls(page) == []


def test_a_topic_without_a_category_has_no_panel_and_nothing_is_read(client, web_db, topic, fake_provider):
    topic.categories = []
    web_db.commit()

    page = topic_page(client, topic)
    response = tap(client, topic)

    assert "Timeline" not in page
    assert 'id="timeline"' not in page
    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}"
    assert fake_provider.calls == []


def test_new_notes_make_no_extra_request(client, web_db, fake_provider):
    plain = make_topic(web_db, title="Plain")
    marked = make_history_topic(web_db)

    client.post(f"/topics/{plain.id}/notes", data={"pasted_text": FIRST_NOTES})
    requests_of_plain = [call.system for call in fake_provider.calls]
    fake_provider.calls.clear()
    client.post(f"/topics/{marked.id}/notes", data={"pasted_text": SECOND_NOTES})

    assert len(fake_provider.calls) == len(requests_of_plain)
    assert TIMELINE_SYSTEM_PROMPT not in [call.system for call in fake_provider.calls]
    assert "Your notes have not been read yet." in panel_text(topic_page(client, marked))


def test_without_notes_there_is_no_button(client, web_db):
    topic = make_history_topic(web_db)

    assert panel_text(topic_page(client, topic)) == "Add notes first."
    assert "<button" not in panel_of(topic_page(client, topic))


def test_one_unread_note_among_several(client, web_db, topic):
    web_db.scalars(select(NoteSource)).first().timeline_status = TimelineStatus.READ
    web_db.commit()

    assert panel_text(topic_page(client, topic)).startswith("1 of your 2 notes has not been read yet.")


@pytest.mark.parametrize("changes", [{}, OPENAI_MAKES_CARDS, CLAUDE_MAKES_CARDS])
def test_the_button_works_with_every_card_maker(client, web_app, topic, changes):
    web_app.state.settings = llm_settings(**changes)

    assert not is_grey(topic_page(client, topic))


# --- One tap ---------------------------------------------------------------------------------------


def test_a_tap_shows_that_the_notes_are_being_read(client, topic, waiting_readings):
    response = tap(client, topic)

    assert panel_text(response.text) == READING
    assert "spinner" in response.text
    assert "<button" not in response.text
    assert update_urls(response.text) == [f"/topics/{topic.id}/timeline/progress"]
    assert 'hx-trigger="every 2s"' in response.text
    # HTMX would throw the panel away if it were marked to go to a place of its own.
    assert "hx-swap-oob" not in panel_of(response.text)
    assert waiting_readings == [topic.id]
    assert panel_text(topic_page(client, topic)) == READING


def test_the_button_swaps_the_panel_and_cannot_be_pressed_twice(client, topic):
    button = panel_of(topic_page(client, topic)).split("<button")[1].split(">")[0]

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

    assert panel_text(update) == ""
    assert "<button" not in update
    # Only what is inside the folded list is replaced, so it stays open or folded.
    assert "<details" not in update
    assert '<ul class="timeline-list" id="timeline-list" hx-swap-oob="innerHTML">' in update
    assert list_text(update) == (
        "On the timeline (2) from 1485 to 1509 Henry VII Kings of England "
        "from 1509 to 1547 Henry VIII Kings of England"
    )
    assert update_urls(update) == []
    assert list_text(topic_page(client, topic)) == list_text(update)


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

    assert panel_text(update) == "No people or events were found in your notes."
    assert "<li>" not in rows_of(update)
    assert panel_text(topic_page(client, topic)) == panel_text(update)


def test_nothing_is_changed_while_it_reads(client, topic, waiting_readings):
    page = topic_page(client, topic)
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
    assert list_text(topic_page(client, topic)).startswith("On the timeline (2)")

    make_source(web_db, web_db.get(Topic, topic.id), text="More.")
    web_db.commit()
    fake_provider.queue(things())
    tap(client, topic)

    assert len(fake_provider.calls) == 3
    assert "<notes>\nMore.\n</notes>" in fake_provider.calls[2].user


def test_two_taps_at_once_start_one_reading(client, topic, waiting_readings, monkeypatch):
    mark = topic_routes.mark_timeline_reading_started

    def mark_slowly(db, marked_topic):
        # Long enough for the other tap to look at the state too, if nothing holds it back.
        time.sleep(0.2)
        mark(db, marked_topic)

    monkeypatch.setattr(topic_routes, "mark_timeline_reading_started", mark_slowly)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: tap(client, topic), range(2)))

    assert waiting_readings == [topic.id]
    assert [panel_text(response.text) for response in responses] == [READING, READING]


@pytest.mark.parametrize("status", [SourceStatus.PENDING, SourceStatus.GENERATING])
def test_grey_while_cards_are_made_from_notes(client, web_db, topic, fake_provider, status):
    make_source(web_db, topic, status=status)
    web_db.commit()

    page = topic_page(client, topic)
    response = tap(client, topic)

    assert is_grey(page)
    assert panel_text(page).endswith(f"{BUTTON} {CARDS_BEING_MADE}")
    assert panel_text(response.text) == panel_text(page)
    assert fake_provider.calls == []


def test_a_search_for_ai_chosen_questions_does_not_make_it_grey(client, web_db, topic):
    make_source(web_db, topic, text="", ai_chosen=True, status=SourceStatus.GENERATING)
    web_db.commit()

    assert not is_grey(topic_page(client, topic))


def test_when_notes_are_done_the_panel_is_brought_up_to_date(client, web_db, topic):
    notes = make_source(web_db, topic, status=SourceStatus.GENERATING)
    web_db.commit()
    page = topic_page(client, topic)
    assert is_grey(page)
    notes.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert not is_grey(update)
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
    page = topic_page(client, topic)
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
    assert BUTTON not in panel_of(topic_page(client, topic))


def test_deleted_notes_take_their_part_of_the_list(client, web_db, topic, fake_provider):
    read_both(client, topic, fake_provider)
    notes = web_db.scalars(select(NoteSource)).first()

    client.post(f"/sources/{notes.id}/delete")

    assert saved_names(web_db) == ["Henry VIII"]
    assert list_text(topic_page(client, topic)).startswith("On the timeline (1)")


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
        f"Not all your notes were read. {problem} 1 of your 2 notes has not been read yet. {BUTTON} {ONCE}"
    )
    assert panel_text(update) == expected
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
    page = topic_page(TestClient(restarted), topic)

    assert panel_text(page) == (
        "Not all your notes were read. The app was stopped while reading them. "
        f"2 of your 2 notes have not been read yet. {BUTTON} {ONCE}"
    )
    assert fake_provider.calls == []


def test_a_reading_in_the_background_blocks_a_restore(tmp_path):
    from quiz.web.app import create_app

    release = threading.Event()

    class Waiting(FakeProvider):
        def complete_json(self, system: str, user: str, schema: dict) -> dict:
            release.wait(timeout=5)
            return super().complete_json(system, user, schema)

    provider = Waiting([FIRST])
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'thread.db'}")
    app = create_app(settings=settings, provider=provider)
    with app.state.session_factory() as db:
        topic = make_history_topic(db, FIRST_NOTES)
        make_card(db, db.get(NoteSource, 1))
        db.commit()
    client = TestClient(app)

    tap(client, topic)
    threads = [thread for thread in threading.enumerate() if thread.name.startswith("generate-cards-")]
    try:
        assert len(threads) == 1
        assert client.get(f"/topics/{topic.id}/timeline/progress").status_code == 204
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=5)

    assert len(provider.calls) == 1
    assert list_text(topic_page(client, topic)).startswith("On the timeline (1)")


def test_a_reading_that_finishes_elsewhere_is_shown(client, web_app, topic, waiting_readings):
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    finish_reading(web_app, topic.id, FIRST, SECOND)

    update = ask_for_update(client, page, tapped).text

    assert list_text(update).startswith("On the timeline (2)")
