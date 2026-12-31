"""The panel "AI-chosen questions" on the topic page: the button, what it shows, and that a tap costs one
request at most. Every search is answered by a FakeProvider.
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select

from quiz.generation.ai_chosen_job import run_ai_questions
from quiz.generation.job import cards_are_being_made
from quiz.library import delete_note_source
from quiz.llm.base import LLMError, SearchedAnswer
from quiz.llm.fake import FakeProvider
from quiz.models import Card, NoteSource, SourceStatus, Topic
from quiz.web import ai_questions
from quiz.web.routes import topics as topic_routes
from tests.factories import make_ai_chosen_card, make_card, make_source, make_topic
from tests.llm_settings import CLAUDE_MAKES_CARDS, OPENAI_MAKES_CARDS, llm_settings
from tests.progress_page import (
    ask_for_card_lists,
    ask_for_update,
    says_cards_changed,
    update_urls,
    visible_text,
)
from tests.raw_cards import (
    GOOD_ANSWER,
    NO_OTHER_ANSWERS,
    PAGE_TITLES,
    ai_chosen_card,
    importance_answer,
)

BUTTON = "Generate 5 questions"
COST = "Each tap costs extra: Claude charges for searching the internet, on top of its usual price."
SEARCHING = "Searching the internet for questions. This can take a few minutes, and you can leave this page."
INTRODUCTION = (
    "Facts from the internet that your questions don't cover yet, each with a link to its source. "
    "They can be wrong."
)
NO_QUESTIONS = "Add notes first. Your questions show what to look for."
SWITCHED_OFF = "AI-chosen questions are switched off in Settings."
MULTIPLE_CHOICE_OFF = "AI-chosen questions are multiple choice, and those are switched off in Settings."
CARDS_BEING_MADE = "Cards are being made from your notes. You can use this when they are done."
NOTHING_LEFT = "No more questions were found that are good enough. Add notes to this topic to try again."
ONLY_CLAUDE = "This only works when Claude makes your cards. Yours are made with {}."

NOTES = "Things themselves do not touch the soul; our disturbance comes only from our own judgements."
OLD_QUESTION = "Where was garum made?"


def found(*raw_cards: dict) -> SearchedAnswer:
    return SearchedAnswer({"cards": list(raw_cards)}, PAGE_TITLES)


def asking(question: str) -> dict:
    return ai_chosen_card(question=question)


def queue_cards_from_notes(fake_provider: FakeProvider, question: str = "Where is the soul?") -> None:
    """The answers for one short piece of notes that gives one typed card."""
    card = {
        "kind": "free_text",
        "question": question,
        "answer": "Out of reach of things.",
        "choices": [],
        "source_quote": "Things themselves do not touch the soul",
    }
    for answer in [
        {"cards": [card]},
        GOOD_ANSWER,
        importance_answer("2"),
        NO_OTHER_ANSWERS,
        {"cards": []},
    ]:
        fake_provider.queue(answer)


@pytest.fixture
def topic(web_db) -> Topic:
    """A topic with one card from its notes."""
    topic = make_topic(web_db, title="Roman food")
    make_card(web_db, make_source(web_db, topic), question=OLD_QUESTION)
    web_db.commit()
    return topic


@pytest.fixture
def waiting_searches(monkeypatch) -> list[int]:
    """Searches that are started but don't run: the ids of their special sources."""
    started = []
    monkeypatch.setattr(
        topic_routes, "start_ai_questions", lambda request, source_id: started.append(source_id)
    )
    return started


def topic_page(client, topic: Topic) -> str:
    return client.get(f"/topics/{topic.id}").text


def tap(client, topic: Topic) -> Response:
    return client.post(f"/topics/{topic.id}/ai-questions", headers={"HX-Request": "true"})


def search(client, topic: Topic) -> str:
    """Tap the button, and return what the update after it brings."""
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    return ask_for_update(client, page, tapped).text


def finish_search(web_app, source_id: int, *responses: SearchedAnswer | Exception) -> None:
    searcher = FakeProvider(list(responses))
    run_ai_questions(web_app.state.session_factory, lambda: searcher, source_id)


def panel_of(page: str) -> str:
    """The part that changes: the button, or how far the search is."""
    start = page.index('<div id="ai-questions"')
    end = page.find("<details", start)
    return page[start:end] if end != -1 else page[start:]


def panel_text(page: str) -> str:
    return visible_text(panel_of(page))


def is_grey(page: str) -> bool:
    (button,) = re.findall(r"<button[^>]*>", panel_of(page))
    is_disabled = re.search(r"\sdisabled[\s>]", button) is not None
    assert is_disabled == ('aria-describedby="ai-questions-why"' in button)
    return is_disabled


def cards_list(page: str) -> str:
    """The text of the section "AI-chosen cards"."""
    start = page.index('id="cards-ai-chosen"')
    return visible_text(page[start : page.index("</details>", start)])


# --- The panel and one tap -----------------------------------------------------------------------


def test_the_panel_is_between_the_notes_and_the_cards(client, topic):
    page = topic_page(client, topic)

    assert page.index('id="notes"') < page.index('id="ai-questions"') < page.index('id="cards-notes"')
    assert f"AI-chosen questions {INTRODUCTION} {BUTTON} {COST}" in visible_text(page)
    assert '<div aria-live="polite">' in page[page.index('id="notes"') : page.index('id="ai-questions"')]
    assert not is_grey(page)
    assert update_urls(page) == []


def test_the_button_swaps_the_panel_and_cannot_be_pressed_twice(client, topic):
    (button,) = re.findall(r"<button[^>]*>", panel_of(topic_page(client, topic)))

    for attribute in [
        f'hx-post="/topics/{topic.id}/ai-questions"',
        'hx-target="#ai-questions"',
        'hx-swap="outerHTML"',
        'hx-disabled-elt="this"',
    ]:
        assert attribute in button


def test_a_tap_shows_that_the_internet_is_being_searched(client, topic, waiting_searches):
    response = tap(client, topic)

    assert panel_text(response.text) == SEARCHING
    assert "<button" not in response.text
    assert "spinner" in response.text
    assert update_urls(response.text) == [f"/topics/{topic.id}/ai-questions/progress?cards_before=0"]
    assert 'hx-trigger="every 2s"' in response.text
    assert len(waiting_searches) == 1
    assert panel_text(topic_page(client, topic)) == SEARCHING


def test_one_tap_makes_one_request_to_the_card_maker_only(tmp_path):
    from quiz.web.app import create_app

    card_maker = FakeProvider([found(ai_chosen_card()), found(asking("Another one?"))])
    answer_checker = FakeProvider()
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'two.db'}", **CLAUDE_MAKES_CARDS)
    app = create_app(
        settings=settings,
        provider=answer_checker,
        card_maker=card_maker,
        run_jobs_in_background=False,
    )
    with app.state.session_factory() as db:
        topic = make_topic(db)
        make_card(db, make_source(db, topic))
        db.commit()

    tap(TestClient(app), topic)

    assert len(card_maker.calls) == 1
    assert card_maker.calls[0].searched
    assert answer_checker.calls == []


def test_the_update_after_a_search_tells_how_many_are_new_and_lists_them(client, topic, fake_provider):
    fake_provider.queue(found(ai_chosen_card(), asking("Which bread was free?"), asking("Who drank it?")))

    page = topic_page(client, topic)
    tapped = tap(client, topic).text

    response = ask_for_update(client, page, tapped)

    update = response.text
    assert panel_text(update) == f'3 new questions, first in "AI-chosen cards" below. {BUTTON} {COST}'
    assert says_cards_changed(response)
    lists = ask_for_card_lists(client, topic.id, section="ai-chosen")
    assert "AI-chosen cards (3)" in lists
    assert "Which bread was free?" in lists
    assert update_urls(update) == []
    # Neither the lists nor the form for notes are part of it, so what is typed there stays.
    assert 'id="cards-' not in update
    assert "<textarea" not in update


def test_one_new_question(client, topic, fake_provider):
    fake_provider.queue(found(ai_chosen_card()))

    update = search(client, topic)

    assert panel_text(update).startswith('1 new question, first in "AI-chosen cards" below.')


def test_the_message_is_gone_at_the_next_visit(client, topic, fake_provider):
    fake_provider.queue(found(ai_chosen_card()))
    search(client, topic)

    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {COST}"


def test_a_second_tap_uses_the_same_special_source(client, web_db, topic, fake_provider):
    fake_provider.queue(found(ai_chosen_card()))
    fake_provider.queue(found(asking("Another one?")))

    search(client, topic)
    search(client, topic)

    [special] = web_db.scalars(select(NoteSource).where(NoteSource.ai_chosen)).all()
    cards = web_db.scalars(select(Card).where(Card.ai_chosen)).all()
    assert [card.source_id for card in cards] == [special.id, special.id]


def test_nothing_is_changed_while_it_searches(client, topic, waiting_searches):
    page = topic_page(client, topic)
    tapped = tap(client, topic).text

    update = ask_for_update(client, page, tapped)

    assert update.status_code == 204


def test_the_number_is_right_when_a_card_was_removed_meanwhile(
    client, web_app, web_db, topic, waiting_searches
):
    special = make_source(web_db, topic, ai_chosen=True)
    removed = make_ai_chosen_card(web_db, special, question="To be removed?")
    web_db.commit()
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    client.post(f"/cards/{removed.id}/remove")
    finish_search(web_app, waiting_searches[0], found(asking("First?"), asking("Second?")))

    update = ask_for_update(client, page, tapped).text

    assert panel_text(update).startswith("2 new questions, ")


@pytest.mark.parametrize("moment", ["before counting", "after counting"])
@pytest.mark.parametrize("is_update", [False, True], ids=["whole page", "update"])
def test_a_search_that_ends_while_the_panel_is_read_is_counted_right(
    client, web_app, topic, waiting_searches, monkeypatch, moment, is_update
):
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    count = ai_questions.count_ai_chosen_cards
    searches_to_finish = list(waiting_searches)

    def count_and_finish(db, topic_id: int) -> int:
        search_to_finish = searches_to_finish.pop() if searches_to_finish else None
        if search_to_finish and moment == "before counting":
            finish_search(web_app, search_to_finish, found(ai_chosen_card()))
        card_count = count(db, topic_id)
        if search_to_finish and moment == "after counting":
            finish_search(web_app, search_to_finish, found(ai_chosen_card()))
        return card_count

    monkeypatch.setattr(ai_questions, "count_ai_chosen_cards", count_and_finish)

    shown = ask_for_update(client, page, tapped).text if is_update else topic_page(client, topic)
    # A page that still says it searches asks once more.
    if update_urls(shown):
        shown = ask_for_update(client, page, shown).text

    assert "Searching" not in panel_text(shown)
    assert "No new questions" not in panel_text(shown)
    if is_update:
        assert panel_text(shown).startswith("1 new question, ")
        assert "Which of these did cooks" in ask_for_card_lists(client, topic.id, section="ai-chosen")
    else:
        assert "Which of these did cooks" in cards_list(shown)


def test_updates_of_a_deleted_topic_leave_the_page(client, topic, waiting_searches):
    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    client.post(f"/topics/{topic.id}/delete")

    update = ask_for_update(client, page, tapped)

    assert update.headers["HX-Redirect"] == "/topics"


def test_a_tap_for_an_unknown_topic_is_404(client, fake_provider):
    assert client.post("/topics/999/ai-questions").status_code == 404
    assert fake_provider.calls == []


# --- Never a second request ----------------------------------------------------------------------


def test_two_taps_at_once_start_one_search(client, web_db, topic, waiting_searches, monkeypatch):
    mark = topic_routes.mark_ai_questions_started

    def mark_slowly(db, marked_topic):
        # Long enough for the other tap to look at the state too, if nothing holds it back.
        time.sleep(0.2)
        return mark(db, marked_topic)

    monkeypatch.setattr(topic_routes, "mark_ai_questions_started", mark_slowly)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: tap(client, topic), range(2)))

    assert len(waiting_searches) == 1
    assert [panel_text(response.text) for response in responses] == [SEARCHING, SEARCHING]
    assert len(web_db.scalars(select(NoteSource).where(NoteSource.ai_chosen)).all()) == 1


def test_a_tap_while_it_searches_starts_nothing(client, topic, waiting_searches):
    tap(client, topic)

    response = tap(client, topic)

    assert panel_text(response.text) == SEARCHING
    assert len(waiting_searches) == 1


def test_loading_the_page_and_asking_for_updates_make_no_request(client, topic, fake_provider):
    topic_page(client, topic)
    client.get(f"/topics/{topic.id}/ai-questions/progress?cards_before=0")

    assert fake_provider.calls == []


def test_a_search_in_the_background_blocks_a_restore(tmp_path):
    from quiz.web.app import create_app

    release = threading.Event()

    class WaitingSearcher(FakeProvider):
        def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
            release.wait(timeout=5)
            return super().search_and_complete_json(system, user, schema)

    searcher = WaitingSearcher([found(ai_chosen_card())])
    settings = llm_settings(database_url=f"sqlite:///{tmp_path / 'thread.db'}", **CLAUDE_MAKES_CARDS)
    app = create_app(settings=settings, provider=searcher)
    with app.state.session_factory() as db:
        topic = make_topic(db)
        make_card(db, make_source(db, topic))
        db.commit()
    client = TestClient(app)

    tap(client, topic)
    threads = [thread for thread in threading.enumerate() if thread.name.startswith("generate-cards-")]
    try:
        assert cards_are_being_made()
        assert client.get(f"/topics/{topic.id}/ai-questions/progress?cards_before=0").status_code == 204
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=5)

    assert not cards_are_being_made()
    assert len(searcher.calls) == 1


# --- Failures ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "response, reason",
    [
        (LLMError("Claude refused to answer this request."), "Claude refused to answer this request."),
        (
            LLMError("The search on the internet found no pages. Try again later."),
            "The search on the internet found no pages. Try again later.",
        ),
        (
            found(ai_chosen_card(page_url="https://example.com/made-up")),
            "None of the model's questions was complete, with a page that the search found.",
        ),
    ],
    ids=["a failed request", "no pages", "only refused cards"],
)
def test_a_failure_is_told_and_the_button_works(client, topic, fake_provider, response, reason):
    fake_provider.queue(response)
    fake_provider.queue(found(ai_chosen_card()))

    update = search(client, topic)

    expected = f"No questions were added. {reason} {BUTTON} {COST}"
    assert panel_text(update) == expected
    assert '<p class="error">' in panel_of(update)
    assert not is_grey(update)
    assert panel_text(topic_page(client, topic)) == expected
    assert len(fake_provider.calls) == 1


def test_the_next_tap_clears_the_error(client, topic, fake_provider):
    fake_provider.queue(LLMError("No answer."))
    fake_provider.queue(found(ai_chosen_card()))
    search(client, topic)

    update = search(client, topic)

    assert "No questions were added." not in update
    assert "No questions were added." not in topic_page(client, topic)


def test_a_search_interrupted_by_a_restart_is_told_and_the_button_works(
    client, web_app, fake_provider, topic, waiting_searches
):
    from quiz.web.app import create_app

    tap(client, topic)

    restarted = create_app(web_app.state.settings, fake_provider, run_jobs_in_background=False)
    page = topic_page(TestClient(restarted), topic)

    assert panel_text(page) == (
        f"No questions were added. The app was stopped before they were ready. {BUTTON} {COST}"
    )
    assert fake_provider.calls == []


# --- Grey ----------------------------------------------------------------------------------------


def assert_grey(client, topic: Topic, fake_provider: FakeProvider, reason: str) -> None:
    """Grey with this reason instead of the cost, and a tap from an old page makes no request."""
    page = topic_page(client, topic)
    assert panel_text(page) == f"{BUTTON} {reason}"
    assert is_grey(page)
    calls_before = len(fake_provider.calls)

    response = tap(client, topic)

    assert panel_text(response.text) == f"{BUTTON} {reason}"
    assert is_grey(response.text)
    assert update_urls(response.text) == []
    assert len(fake_provider.calls) == calls_before


def save_settings(client, kinds: list[str], ai_chosen: bool) -> None:
    """A browser leaves an unticked box out of the form."""
    form = {"questions_per_day": "10", "kinds": kinds, "color_scheme": "violet"}
    client.post("/settings", data=form | ({"ai_chosen": "on"} if ai_chosen else {}))


def switch_off(client) -> None:
    save_settings(client, ["multiple_choice"], ai_chosen=False)


@pytest.mark.parametrize(
    "changes, name",
    [({}, "Ollama"), (OPENAI_MAKES_CARDS, "OpenAI")],
    ids=["Ollama", "OpenAI"],
)
def test_grey_when_the_card_maker_cannot_search(client, web_app, topic, fake_provider, changes, name):
    web_app.state.settings = llm_settings(**changes)

    assert_grey(client, topic, fake_provider, ONLY_CLAUDE.format(name))


def test_grey_when_they_are_switched_off(client, topic, fake_provider):
    switch_off(client)

    assert_grey(client, topic, fake_provider, SWITCHED_OFF)


def test_grey_when_multiple_choice_is_switched_off(client, topic, fake_provider):
    save_settings(client, ["free_text"], ai_chosen=True)

    assert_grey(client, topic, fake_provider, MULTIPLE_CHOICE_OFF)


@pytest.mark.parametrize("status", [SourceStatus.PENDING, SourceStatus.GENERATING])
def test_grey_while_notes_are_being_made_into_cards(client, web_db, topic, fake_provider, status):
    make_source(web_db, topic, status=status)
    web_db.commit()

    assert_grey(client, topic, fake_provider, CARDS_BEING_MADE)


def test_grey_without_any_question(client, web_db, fake_provider):
    topic = make_topic(web_db)
    make_source(web_db, topic)
    web_db.commit()

    assert_grey(client, topic, fake_provider, NO_QUESTIONS)


def test_removed_and_left_out_questions_are_questions(client, web_db):
    topic = make_topic(web_db)
    make_card(web_db, make_source(web_db, topic)).suspended = True
    web_db.commit()

    assert not is_grey(topic_page(client, topic))


def test_the_first_reason_wins(client, web_app, web_db, fake_provider):
    topic = make_topic(web_db)
    make_source(web_db, topic, status=SourceStatus.GENERATING)
    make_source(web_db, topic, ai_chosen=True).nothing_left = True
    web_db.commit()

    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {CARDS_BEING_MADE}"

    save_settings(client, ["free_text"], ai_chosen=True)
    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {MULTIPLE_CHOICE_OFF}"

    save_settings(client, ["free_text"], ai_chosen=False)
    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {SWITCHED_OFF}"

    web_app.state.settings = llm_settings()
    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {ONLY_CLAUDE.format('Ollama')}"


def test_without_questions_comes_before_nothing_left(client, web_db):
    topic = make_topic(web_db)
    make_source(web_db, topic, ai_chosen=True).nothing_left = True
    web_db.commit()

    assert panel_text(topic_page(client, topic)) == f"{BUTTON} {NO_QUESTIONS}"


# --- Nothing left --------------------------------------------------------------------------------


@pytest.fixture
def nothing_left(client, topic, fake_provider) -> None:
    """A search has found nothing new for the topic."""
    fake_provider.queue(found(asking(OLD_QUESTION)))
    search(client, topic)


def test_nothing_new_makes_it_grey_also_after_a_reload_and_a_restart(client, web_app, topic, fake_provider):
    from quiz.web.app import create_app

    fake_provider.queue(found())

    update = search(client, topic)

    assert panel_text(update) == f"{BUTTON} {NOTHING_LEFT}"
    assert is_grey(update)
    assert_grey(client, topic, fake_provider, NOTHING_LEFT)
    restarted = create_app(web_app.state.settings, fake_provider, run_jobs_in_background=False)
    assert_grey(TestClient(restarted), topic, fake_provider, NOTHING_LEFT)


def test_two_new_ones_do_not_make_it_grey(client, topic, fake_provider):
    fake_provider.queue(found(asking("First?"), asking("Second?")))

    update = search(client, topic)

    assert not is_grey(update)


def test_new_cards_from_added_notes_make_it_work_again(client, topic, fake_provider, nothing_left):
    queue_cards_from_notes(fake_provider)

    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES})

    assert not is_grey(topic_page(client, topic))


def test_new_cards_from_regenerate_make_it_work_again(client, web_db, topic, fake_provider, nothing_left):
    [notes] = web_db.scalars(select(NoteSource).where(NoteSource.ai_chosen.is_(False))).all()
    notes.text = NOTES
    web_db.commit()
    queue_cards_from_notes(fake_provider)

    client.post(f"/sources/{notes.id}/regenerate")

    assert not is_grey(topic_page(client, topic))


def test_new_cards_from_notes_that_then_crashed_make_it_work_again(
    client, topic, fake_provider, nothing_left
):
    queue_cards_from_notes(fake_provider)
    # The two answers to the card requests stay, and the request after them breaks the job.
    fake_provider.responses[2:] = [RuntimeError("boom")]

    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES})

    page = topic_page(client, topic)
    assert "Something went wrong: boom" in page
    assert not is_grey(page)


def test_notes_that_give_no_cards_leave_it_grey(client, topic, fake_provider, nothing_left):
    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES})

    page = topic_page(client, topic)

    assert panel_text(page) == f"{BUTTON} {NOTHING_LEFT}"


def test_nothing_new_but_other_questions_meanwhile_does_not_make_it_grey(
    client, web_app, topic, waiting_searches
):
    def add_a_card() -> None:
        with web_app.state.session_factory() as db:
            make_card(db, make_source(db, db.get(Topic, topic.id)), question="Added during it?")
            db.commit()

    class SearcherWithANewCard(FakeProvider):
        def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
            add_a_card()
            return super().search_and_complete_json(system, user, schema)

    page = topic_page(client, topic)
    tapped = tap(client, topic).text
    searcher = SearcherWithANewCard([found()])
    run_ai_questions(web_app.state.session_factory, lambda: searcher, waiting_searches[0])

    update = ask_for_update(client, page, tapped).text

    assert panel_text(update) == f"No new questions this time. {BUTTON} {COST}"
    assert not is_grey(update)


# --- The special source is not notes -------------------------------------------------------------


def special_source(web_db, topic: Topic, status: str = SourceStatus.DONE, error: str = "") -> NoteSource:
    source = make_source(web_db, topic, text="", status=status, ai_chosen=True)
    source.name = "The special source"
    source.error = error
    web_db.commit()
    return source


@pytest.mark.parametrize(
    "status, error",
    [(SourceStatus.GENERATING, ""), (SourceStatus.FAILED, "No answer."), (SourceStatus.DONE, "")],
)
def test_the_list_of_notes_and_making_cards_never_show_it(client, web_db, topic, status, error):
    special = special_source(web_db, topic, status, error)

    for page in [topic_page(client, topic), client.get(f"/topics/{topic.id}?added={special.id}").text]:
        assert "The special source" not in page
        assert "making-panel" not in page
        assert "No cards made" not in page
        assert page.count('class="source-name"') == 1
        assert "<h2>Add notes</h2>" in page


def test_an_update_about_notes_never_lists_it(client, web_db, topic):
    notes = make_source(web_db, topic, status=SourceStatus.GENERATING)
    special_source(web_db, topic)
    page = topic_page(client, topic)
    notes.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert "The special source" not in update


@pytest.mark.parametrize("action", ["regenerate", "delete"])
def test_it_cannot_be_regenerated_or_deleted(client, web_db, topic, fake_provider, action):
    special = special_source(web_db, topic)
    make_ai_chosen_card(web_db, special)
    web_db.commit()

    response = client.post(f"/sources/{special.id}/{action}")

    assert response.status_code == 404
    web_db.expire_all()
    assert len(web_db.scalars(select(Card).where(Card.ai_chosen)).all()) == 1
    assert fake_provider.calls == []


def test_deleting_all_notes_keeps_the_ai_chosen_cards_and_the_button_works(client, web_db, topic):
    special = special_source(web_db, topic)
    make_ai_chosen_card(web_db, special)
    web_db.commit()
    [notes] = web_db.scalars(select(NoteSource).where(NoteSource.ai_chosen.is_(False))).all()

    delete_note_source(web_db, notes)
    web_db.commit()

    page = topic_page(client, topic)
    assert "AI-chosen cards (1)" in cards_list(page)
    assert not is_grey(page)


def test_deleting_the_topic_deletes_it_and_its_cards(client, web_db, topic):
    make_ai_chosen_card(web_db, special_source(web_db, topic))
    web_db.commit()

    client.post(f"/topics/{topic.id}/delete")

    web_db.expire_all()
    assert web_db.scalars(select(NoteSource)).all() == []
    assert web_db.scalars(select(Card)).all() == []


# --- Together with notes -------------------------------------------------------------------------


def test_when_notes_are_done_the_panel_is_brought_up_to_date(client, web_db):
    topic = make_topic(web_db)
    notes = make_source(web_db, topic, status=SourceStatus.GENERATING)
    web_db.commit()
    page = topic_page(client, topic)
    assert panel_text(page) == f"{BUTTON} {CARDS_BEING_MADE}"
    make_card(web_db, notes)
    notes.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert panel_text(update) == f"{BUTTON} {COST}"
    assert not is_grey(update)
    (tag,) = re.findall(r'<div id="ai-questions"[^>]*>', update)
    assert 'hx-swap-oob="true"' in tag


def test_a_search_that_still_runs_stays_one_when_notes_are_done(client, web_db, topic, waiting_searches):
    tap(client, topic)
    notes = make_source(web_db, topic, status=SourceStatus.GENERATING)
    web_db.commit()
    page = topic_page(client, topic)
    assert panel_text(page) == SEARCHING
    notes.status = SourceStatus.DONE
    web_db.commit()

    (notes_url, _) = update_urls(page)
    update = client.get(notes_url, headers={"HX-Request": "true"}).text

    assert panel_text(update) == SEARCHING
    assert len(waiting_searches) == 1


def test_only_the_panel_of_an_update_about_notes_goes_to_its_own_place(client, topic, waiting_searches):
    """HTMX would throw away a part marked like that in the panel's own update."""
    page = topic_page(client, topic)
    tapped = tap(client, topic).text

    assert "hx-swap-oob" not in panel_of(page)
    assert "hx-swap-oob" not in tapped
