import html
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import select

from quiz.models import Card, NoteSource, Review, SourceStatus, StudyDay, Topic
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS, TIMELINE_KINDS
from quiz.web.routes import topics as topic_routes
from tests.factories import make_card, make_example_card, make_source, make_topic
from tests.progress_page import (
    ask_for_card_lists,
    ask_for_update,
    says_cards_changed,
    update_urls,
    visible_text,
)
from tests.raw_cards import GOOD_ANSWER, NO_OTHER_ANSWERS, importance_answer

NOTES = "Things themselves do not touch the soul; our disturbance comes only from our own judgements."


# The LLM's answer when the notes don't suit a special kind of card.
NOTHING_SUITABLE = {"cards": []}


def generated_cards(question: str = "Where does disturbance come from?") -> dict:
    return {
        "cards": [
            {
                "kind": "free_text",
                "question": question,
                "answer": "From our own judgements.",
                "choices": [],
                "source_quote": "our disturbance comes only from our own judgements",
            }
        ]
    }


def test_the_menu_and_the_topics_page_speak_of_topics(client):
    page = client.get("/topics").text

    assert '<a href="/topics">Topics</a>' in page
    assert "<h1>Topics</h1>" in page
    assert "No topics yet. Add the first one below." in page
    for text in ["Add a topic", "Title", "Author (optional)", "Add topic"]:
        assert text in page


def test_the_topic_page_speaks_of_topics(client, web_db):
    topic = make_topic(web_db)
    make_source(web_db, topic)
    web_db.commit()

    page = client.get(f"/topics/{topic.id}").text

    assert "Edit topic" in page
    assert "Delete topic" in page
    assert page.count("with comparisons to other topics") == 1
    assert page.count("also those about two topics?") == 2
    assert "Author (optional)" in client.get(f"/topics/{topic.id}/edit").text


def test_every_question_before_deleting_cards_says_that_their_answers_leave_the_history(client, web_db):
    topic = make_topic(web_db)
    make_source(web_db, topic)
    web_db.commit()

    page = client.get(f"/topics/{topic.id}").text

    questions = [html.unescape(question) for question in re.findall(r'hx-confirm="([^"]*)"', page)]
    assert questions == [
        'Delete "Meditations" with all its notes and cards, also those about two topics? '
        "Your answers to those cards also leave the history. This can't be undone.",
        "Delete the cards of these notes, with comparisons to other topics, and make new ones? "
        "Your answers to those cards also leave the history.",
        "Delete these notes and all their cards, also those about two topics? "
        "Your answers to those cards also leave the history.",
    ]


def test_the_old_books_address_is_gone(client):
    assert client.get("/books").status_code == 404


@pytest.mark.parametrize("url", ["/", "/topics", "/settings"])
def test_no_page_speaks_of_books(client, url):
    page = client.get(url).text

    assert "book" not in page.lower()


def test_add_a_topic_and_see_it_listed(client, web_db):
    response = client.post("/topics", data={"title": "Meditations", "author": "Marcus Aurelius"})

    assert response.status_code == 200  # after following the redirect to the topic page
    assert "Meditations" in response.text
    topic = web_db.scalars(select(Topic)).one()
    assert topic.author == "Marcus Aurelius"
    assert "Meditations" in client.get("/topics").text


def test_a_topic_needs_a_title(client, web_db):
    response = client.post("/topics", data={"title": "  ", "author": "Anon"})

    assert response.status_code == 400
    assert "A topic needs a title." in response.text
    assert web_db.scalars(select(Topic)).all() == []


def test_unknown_topic_is_404(client):
    assert client.get("/topics/999").status_code == 404


def test_edit_form_shows_the_current_title_and_author(client, web_db):
    topic = make_topic(web_db, title="Meditations", author="Marcus Aurelius")
    web_db.commit()

    response = client.get(f"/topics/{topic.id}/edit")

    assert 'value="Meditations"' in response.text
    assert 'value="Marcus Aurelius"' in response.text


def test_rename_a_topic(client, web_db):
    topic = make_topic(web_db, title="Assyrians", author="E. Frahm")
    web_db.commit()

    response = client.post(f"/topics/{topic.id}", data={"title": " Assyria ", "author": "Eckart Frahm"})

    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}"
    web_db.expire_all()
    assert (topic.title, topic.author) == ("Assyria", "Eckart Frahm")


def test_a_topic_cannot_be_renamed_to_nothing(client, web_db):
    topic = make_topic(web_db, title="Assyrians")
    web_db.commit()

    response = client.post(f"/topics/{topic.id}", data={"title": "  ", "author": "Eckart Frahm"})

    assert "needs a title" in response.text
    web_db.expire_all()
    assert topic.title == "Assyrians"


def ticked_categories(page: str) -> list[str]:
    return re.findall(r'name="categories" value="(\w+)" checked', page)


def shown_categories(page: str) -> str:
    """The line about the categories in the header of the topic page, or "" without one."""
    line = re.search(r'<p class="topic-categories">(.*?)</p>', page)
    return line.group(1) if line else ""


# What is ticked, what the topic then has, and what its header says.
CATEGORY_CHOICES = {
    "none": ([], [], ""),
    "one": (["history"], ["history"], "History"),
    "two": (["history", "philosophy"], ["history", "philosophy"], "History · Philosophy"),
    "an unknown one": (["astrology", "philosophy"], ["philosophy"], "Philosophy"),
}


@pytest.mark.parametrize("url", ["/topics", "/topics/{topic_id}/edit"], ids=["add", "edit"])
def test_both_topic_forms_ask_what_the_topic_is_about(client, web_db, url):
    topic = make_topic(web_db)
    web_db.commit()

    page = client.get(url.format(topic_id=topic.id)).text

    assert "What is it about? (optional)" in page
    assert re.findall(r'name="categories" value="(\w+)"', page) == ["history", "philosophy"]
    assert ticked_categories(page) == []
    assert "You also get a timeline of the people and events in your notes." in visible_text(page)


@pytest.mark.parametrize("chosen, saved, shown", CATEGORY_CHOICES.values(), ids=CATEGORY_CHOICES.keys())
def test_add_a_topic_with_categories(client, web_db, chosen, saved, shown):
    response = client.post("/topics", data={"title": "Meditations", "categories": chosen})

    assert web_db.scalars(select(Topic)).one().categories == saved
    assert shown_categories(response.text) == shown


@pytest.mark.parametrize("chosen, saved, shown", CATEGORY_CHOICES.values(), ids=CATEGORY_CHOICES.keys())
def test_edit_the_categories_of_a_topic(client, web_db, chosen, saved, shown):
    topic = make_topic(web_db)
    topic.categories = ["history"]
    web_db.commit()

    client.post(f"/topics/{topic.id}", data={"title": "Meditations", "categories": chosen})

    web_db.expire_all()
    assert topic.categories == saved
    assert shown_categories(client.get(f"/topics/{topic.id}").text) == shown


def test_the_edit_form_ticks_the_categories_of_the_topic(client, web_db):
    topic = make_topic(web_db)
    topic.categories = ["philosophy"]
    web_db.commit()

    page = client.get(f"/topics/{topic.id}/edit").text

    assert ticked_categories(page) == ["philosophy"]


def test_a_missing_title_keeps_the_ticks_of_a_new_topic(client):
    response = client.post("/topics", data={"title": "  ", "categories": ["philosophy"]})

    assert response.status_code == 400
    assert ticked_categories(response.text) == ["philosophy"]


def test_a_missing_title_keeps_the_ticks_of_an_edited_topic(client, web_db):
    topic = make_topic(web_db)
    topic.categories = ["history"]
    web_db.commit()

    response = client.post(f"/topics/{topic.id}", data={"title": "  ", "categories": ["philosophy"]})

    assert ticked_categories(response.text) == ["philosophy"]
    web_db.expire_all()
    assert topic.categories == ["history"]


def test_a_category_the_app_does_not_know_is_not_shown(client, web_db):
    """A database of a newer version, which the app starts with, can have more of them."""
    topic = make_topic(web_db)
    topic.categories = ["astrology", "history"]
    web_db.commit()

    assert shown_categories(client.get(f"/topics/{topic.id}").text) == "History"


def test_delete_a_topic_with_its_notes_cards_and_reviews(client, web_db):
    topic = make_topic(web_db, title="Assyrians")
    card = make_card(web_db, make_source(web_db, topic))
    web_db.add(Review(card_id=card.id, rating=3))
    other_topic = make_topic(web_db, title="Meditations")
    other_card = make_card(web_db, make_source(web_db, other_topic))
    web_db.add(StudyDay(day=date(2026, 12, 23), cards_reviewed=1))
    web_db.commit()
    other_card_id = other_card.id

    response = client.post(f"/topics/{topic.id}/delete")

    assert response.headers["HX-Redirect"] == "/topics"
    web_db.expire_all()
    assert [remaining.title for remaining in web_db.scalars(select(Topic))] == ["Meditations"]
    assert [remaining.id for remaining in web_db.scalars(select(Card))] == [other_card_id]
    assert len(web_db.scalars(select(NoteSource)).all()) == 1
    assert web_db.scalars(select(Review)).all() == []
    # The streak is about the days I studied, so it survives.
    assert len(web_db.scalars(select(StudyDay)).all()) == 1


def test_editing_or_deleting_an_unknown_topic_is_404(client):
    assert client.get("/topics/999/edit").status_code == 404
    assert client.post("/topics/999", data={"title": "Anything"}).status_code == 404
    assert client.post("/topics/999/delete").status_code == 404


def test_pasted_notes_become_cards(client, web_db, fake_provider):
    topic = make_topic(web_db)
    web_db.commit()
    fake_provider.queue(generated_cards())
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    response = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES})

    assert response.status_code == 200
    assert "Where does disturbance come from?" in response.text
    source = web_db.scalars(select(NoteSource)).one()
    assert source.name == "Pasted notes"
    assert source.status == SourceStatus.DONE
    assert "1 card" in response.text


def test_uploaded_markdown_file_is_named_after_the_file(client, web_db, fake_provider):
    topic = make_topic(web_db)
    web_db.commit()
    fake_provider.queue(generated_cards())
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    files = {"notes_file": ("topic-one.md", NOTES.encode(), "text/markdown")}
    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": ""}, files=files)

    source = web_db.scalars(select(NoteSource)).one()
    assert source.name == "topic-one.md"
    assert source.text == NOTES


def test_unsupported_file_shows_the_importer_message(client, web_db):
    topic = make_topic(web_db)
    web_db.commit()

    files = {"notes_file": ("notes.docx", b"binary", "application/octet-stream")}
    response = client.post(f"/topics/{topic.id}/notes", files=files)

    assert response.status_code == 400
    assert "Can&#39;t read" in response.text
    assert web_db.scalars(select(NoteSource)).all() == []


def test_submitting_nothing_asks_for_notes(client, web_db):
    topic = make_topic(web_db)
    web_db.commit()

    response = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": "   "})

    assert response.status_code == 400
    assert "Paste some notes" in response.text


def test_delete_note_source_removes_its_cards(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    make_card(web_db, source)
    web_db.commit()

    response = client.post(f"/sources/{source.id}/delete")

    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}"
    web_db.expire_all()
    assert web_db.scalars(select(NoteSource)).all() == []
    assert web_db.scalars(select(Card)).all() == []


def test_regenerate_replaces_the_cards_of_a_source(client, web_db, fake_provider):
    topic = make_topic(web_db)
    source = make_source(web_db, topic, text=NOTES)
    make_card(web_db, source, question="An old question")
    web_db.commit()
    fake_provider.queue(generated_cards(question="A fresh question"))
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    response = client.post(f"/sources/{source.id}/regenerate")

    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}?added={source.id}"
    web_db.expire_all()
    questions = [card.question for card in web_db.scalars(select(Card))]
    assert questions == ["A fresh question"]


def test_regenerate_is_ignored_while_generating(client, web_db, fake_provider):
    topic = make_topic(web_db)
    source = make_source(web_db, topic, status=SourceStatus.GENERATING)
    make_card(web_db, source)
    web_db.commit()

    client.post(f"/sources/{source.id}/regenerate")

    assert fake_provider.calls == []
    web_db.expire_all()
    assert len(web_db.scalars(select(Card)).all()) == 1


def test_two_taps_on_regenerate_at_once_start_one_job(client, web_db, monkeypatch):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    make_card(web_db, source)
    web_db.commit()
    url = f"/sources/{source.id}/regenerate"
    started = []
    monkeypatch.setattr(
        topic_routes, "start_card_generation", lambda request, source_id: started.append(source_id)
    )
    reset = topic_routes.reset_source_for_regeneration

    def reset_slowly(db, notes):
        # Long enough for the other tap to look at the state too, if nothing holds it back.
        time.sleep(0.2)
        reset(db, notes)

    monkeypatch.setattr(topic_routes, "reset_source_for_regeneration", reset_slowly)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(url), range(2)))

    assert started == [source.id]
    assert [response.status_code for response in responses] == [200, 200]


def test_regenerate_also_replaces_comparisons_made_from_the_other_side(client, web_db, fake_provider):
    """Otherwise every regeneration would leave one more comparison of the same two topics."""
    comparison = make_example_card(web_db, Kind.COMPARE_TOPICS)
    web_db.commit()

    client.post(f"/sources/{comparison.other_source_id}/regenerate")

    web_db.expire_all()
    assert web_db.scalars(select(Card)).all() == []


def test_topic_page_names_every_type(client, web_db):
    topic = make_topic(web_db)
    for kind in KIND_LABELS:
        make_example_card(web_db, kind, topic)
    web_db.commit()

    page = client.get(f"/topics/{topic.id}").text

    for label in KIND_LABELS.values():
        assert label in page
    assert "with The Republic" in page
    assert f"Cards from your notes ({len(KIND_LABELS) - len(TIMELINE_KINDS)})" in page
    assert f"Timeline questions ({len(TIMELINE_KINDS)})" in page


# --- While cards are being made --------------------------------------------------------------------


def make_notes(
    web_db,
    topic: Topic,
    name: str = "Book four.md",
    status: str = SourceStatus.GENERATING,
    done: int = 0,
    total: int = 1,
) -> NoteSource:
    """Notes that cards are being made from, as far as `done` of `total` sections."""
    source = make_source(web_db, topic, status=status)
    source.name = name
    source.sections_done = done
    source.sections_total = 0 if status == SourceStatus.PENDING else total
    web_db.commit()
    return source


def add_cards_to(web_db, source: NoteSource, count: int) -> None:
    for _ in range(count):
        make_card(web_db, source)
    web_db.commit()


def finish(web_db, source: NoteSource, cards: int = 0, error: str = "") -> None:
    """What the job leaves behind: done with at least one card, failed without."""
    for _ in range(cards):
        make_card(web_db, source)
    web_db.flush()
    web_db.refresh(source)
    source.status = SourceStatus.DONE if source.cards and not error else SourceStatus.FAILED
    source.sections_done = source.sections_total
    source.error = error
    web_db.commit()


def topic_page(client, topic: Topic) -> str:
    return client.get(f"/topics/{topic.id}").text


def test_without_notes_in_the_making_the_form_is_on_top_as_before(client, web_db):
    topic = make_topic(web_db)
    make_source(web_db, topic)
    web_db.commit()

    page = topic_page(client, topic)

    assert "<h2>Add notes</h2>" in page
    assert "Add more notes" not in page
    assert "Making cards" not in page
    assert "spinner" not in page
    assert update_urls(page) == []


@pytest.mark.parametrize("status", [SourceStatus.PENDING, SourceStatus.GENERATING])
def test_a_panel_on_top_shows_that_cards_are_being_made(client, web_db, status):
    topic = make_topic(web_db)
    make_notes(web_db, topic, status=status)

    page = topic_page(client, topic)

    assert "<h2>Making cards</h2>" in page
    assert '<span class="spinner" aria-hidden="true"></span>' in page
    assert 'aria-live="polite"' in page
    assert "You can leave this page. The cards are made in the background." in page
    assert page.index("<h2>Making cards</h2>") < page.index("Add more notes")
    assert "<summary>Add more notes</summary>" in page
    assert re.search(r"<details[^>]* open", page) is None
    assert "<h2>Add notes</h2>" not in page


def test_notes_that_wait_say_so(client, web_db):
    topic = make_topic(web_db)
    make_notes(web_db, topic, status=SourceStatus.PENDING)

    page = topic_page(client, topic)

    assert "Book four.md Waiting to start" in visible_text(page)
    assert "<progress" not in page


@pytest.mark.parametrize(
    ("cards", "counted"), [(0, "no cards yet"), (1, "1 card so far"), (4, "4 cards so far")]
)
def test_the_panel_names_the_section_and_counts_the_cards(client, web_db, cards, counted):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic, done=0, total=2)
    add_cards_to(web_db, source, cards)

    page = topic_page(client, topic)

    assert f"Book four.md Section 1 of 2 · {counted}" in visible_text(page)
    assert re.search(r'<progress max="2" value="0"', page)


def test_one_section_has_no_progress_bar(client, web_db):
    topic = make_topic(web_db)
    make_notes(web_db, topic, total=1)

    page = topic_page(client, topic)

    assert "Section 1 of 1" in page
    assert "<progress" not in page


def test_the_panel_says_when_topics_are_being_compared(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic, done=7, total=7)
    add_cards_to(web_db, source, 12)

    page = topic_page(client, topic)

    assert "Comparing with your other topics · 12 cards so far" in visible_text(page)


def test_the_notes_list_only_says_that_cards_are_being_made(client, web_db):
    topic = make_topic(web_db)
    make_notes(web_db, topic, done=3, total=7)

    page = topic_page(client, topic)

    notes_list = page[page.index("<h2>Notes</h2>") :]
    assert "Making cards&hellip;" in notes_list
    assert "Section" not in notes_list
    assert page.count('hx-trigger="every') == 1
    assert 'hx-trigger="every 2s"' in page
    assert "Delete notes" in notes_list
    assert "Regenerate cards" not in notes_list


def test_an_update_that_changes_nothing_is_left_out(client, web_db):
    """So a screen reader does not read the same text every 2 seconds."""
    topic = make_topic(web_db)
    make_notes(web_db, topic, done=1, total=3)

    update = ask_for_update(client, topic_page(client, topic))

    assert update.status_code == 204


def test_an_update_shows_how_far_it_is_and_leaves_the_rest_alone(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic, done=0, total=3)
    page = topic_page(client, topic)
    add_cards_to(web_db, source, 4)
    source.sections_done = 1
    web_db.commit()

    update = ask_for_update(client, page)

    assert "Section 2 of 3 · 4 cards so far" in visible_text(update.text)
    assert 'hx-trigger="every 2s"' in update.text
    assert "HX-Trigger" not in update.headers
    # The spinner, the form and the lists stay as they are on the page.
    for untouched in ["spinner", 'name="pasted_text"', 'name="notes_file"', 'id="notes"', 'id="cards-']:
        assert untouched not in update.text
    assert "HX-Refresh" not in update.headers
    # And the next update is asked for from here.
    assert ask_for_update(client, page, update.text).status_code == 204


def test_when_done_the_panel_says_how_many_cards_are_ready(client, web_db):
    topic = make_topic(web_db)
    older = make_source(web_db, topic)
    make_card(web_db, older, question="An older question")
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    finish(web_db, source, cards=15)

    update = ask_for_update(client, page)

    assert "<h2>15 cards ready</h2>" in update.text
    assert "Start today's quiz" in visible_text(update.text)
    assert 'action="/quiz/start"' in update.text
    assert update_urls(update.text) == []
    assert "HX-Refresh" not in update.headers
    # The spinner and the hint go, the page asks for its lists again, and the form is not touched.
    assert '<div id="making-title" hx-swap-oob="delete">' in update.text
    assert '<p id="making-hint" hx-swap-oob="delete">' in update.text
    assert says_cards_changed(update)
    for untouched in ['id="notes"', 'id="cards-', 'id="left-out"', 'name="pasted_text"', 'name="notes_file"']:
        assert untouched not in update.text
    lists = ask_for_card_lists(client, topic.id)
    assert "Cards from your notes (16)" in lists
    assert "Regenerate cards" in lists


def test_one_card_ready(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    finish(web_db, source, cards=1)

    assert "<h2>1 card ready</h2>" in ask_for_update(client, page).text


def test_when_done_a_quiz_in_progress_is_continued(client, web_db):
    topic = make_topic(web_db)
    make_card(web_db, make_source(web_db, topic))
    web_db.commit()
    client.post("/quiz/start")
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    finish(web_db, source, cards=2)

    update = ask_for_update(client, page)

    assert "Continue the quiz (1 of 1)" in visible_text(update.text)


def test_the_result_is_gone_at_the_next_visit(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    finish(web_db, source, cards=3)

    page = topic_page(client, topic)

    assert "cards ready" not in page
    assert "3 cards" in page


@pytest.mark.parametrize(
    ("cards", "status", "heading", "message", "listed"),
    [
        (
            2,
            SourceStatus.DONE,
            "2 cards ready",
            "Some cards could not be made: One section got no answer.",
            "Some cards could not be made: One section got no answer.",
        ),
        (
            2,
            SourceStatus.FAILED,
            "2 cards ready",
            "Making cards stopped early: One section got no answer.",
            "Making cards stopped early: One section got no answer.",
        ),
        (
            0,
            SourceStatus.FAILED,
            "No cards made",
            "Book four.md One section got no answer.",
            "No cards made: One section got no answer.",
        ),
    ],
)
def test_when_done_the_panel_and_the_list_say_what_went_wrong(
    client, web_db, cards, status, heading, message, listed
):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    add_cards_to(web_db, source, cards)
    source.status = status
    source.error = "One section got no answer."
    web_db.commit()

    update = ask_for_update(client, page).text

    assert f"<h2>{heading}</h2>" in update
    assert message in visible_text(update)
    assert update.count("No cards made") == (1 if cards == 0 else 0)
    assert listed in topic_page(client, topic)


def test_one_of_two_notes_is_done_while_the_other_is_still_working(client, web_db):
    topic = make_topic(web_db)
    first = make_notes(web_db, topic, name="Book four.md")
    second = make_notes(web_db, topic, name="Book five.md", status=SourceStatus.PENDING)
    page = topic_page(client, topic)
    assert visible_text(page).index("Book four.md") < visible_text(page).index("Book five.md")
    finish(web_db, first, cards=3)

    response = ask_for_update(client, page)
    update = response.text

    panel = update[: update.index('id="ai-questions"')]
    assert "Book five.md" in panel
    assert "Book four.md" not in panel
    assert "cards ready" not in panel
    assert says_cards_changed(response)
    notes_list = ask_for_card_lists(client, topic.id)
    assert "3 cards" in notes_list
    assert "Making cards&hellip;" in notes_list

    # At the end, the number counts both.
    finish(web_db, second, cards=2)
    last_update = ask_for_update(client, page, update).text

    assert "<h2>5 cards ready</h2>" in last_update


def test_notes_added_elsewhere_join_the_panel(client, web_db):
    topic = make_topic(web_db)
    make_notes(web_db, topic)
    page = topic_page(client, topic)
    make_notes(web_db, topic, name="Book five.md", status=SourceStatus.PENDING)

    update = ask_for_update(client, page).text

    assert "Book five.md" in update[: update.index('id="ai-questions"')]


def test_the_panel_goes_when_the_notes_are_deleted(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    web_db.delete(source)
    web_db.commit()

    response = ask_for_update(client, page)
    update = response.text

    assert '<section id="making-panel" hx-swap-oob="delete">' in update
    assert update_urls(update) == []
    assert "cards ready" not in update
    assert says_cards_changed(response)
    assert "Book four.md" not in update
    assert "Book four.md" not in ask_for_card_lists(client, topic.id)


def test_updates_of_a_deleted_topic_leave_the_page(client, web_db):
    topic = make_topic(web_db)
    make_notes(web_db, topic)
    page = topic_page(client, topic)
    client.post(f"/topics/{topic.id}/delete")

    update = ask_for_update(client, page)

    assert update.headers["HX-Redirect"] == "/topics"


def test_regenerating_brings_the_panel(client, web_db, web_app, monkeypatch):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    make_card(web_db, source)
    web_db.commit()
    # Leave the notes waiting, as they are until the job starts.
    monkeypatch.setattr("quiz.web.routes.topics.start_card_generation", lambda request, source_id: None)

    client.post(f"/sources/{source.id}/regenerate")

    assert "Waiting to start" in topic_page(client, topic)


# --- Notes that are done before the page has loaded ----------------------------------------------


def panel_of(page: str) -> str:
    """The part of the topic page above the list of notes."""
    return page[: page.index('id="notes"')]


def test_cards_made_before_the_page_loads_are_announced_on_top(client, web_db, fake_provider):
    topic = make_topic(web_db)
    web_db.commit()
    fake_provider.queue(generated_cards())
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    page = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES}).text

    assert "<h2>1 card ready</h2>" in panel_of(page)
    assert "Start today's quiz" in visible_text(panel_of(page))
    assert "<summary>Add more notes</summary>" in page
    assert "spinner" not in page
    assert update_urls(page) == []


def test_a_failure_before_the_page_loads_is_told_on_top(client, web_db):
    """As when the model can't be reached: the fake one has no answers."""
    topic = make_topic(web_db)
    web_db.commit()

    page = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES}).text

    panel = panel_of(page)
    assert "<h2>No cards made</h2>" in panel
    problem = "There is a problem with the model that makes the cards. FakeProvider has no responses left."
    assert f"Pasted notes {problem}" in visible_text(panel)
    assert panel.count("No cards made") == 1
    assert f"No cards made: {problem}" in page


def test_regenerating_that_fails_at_once_is_told_on_top(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    web_db.commit()

    response = client.post(f"/sources/{source.id}/regenerate")
    page = client.get(response.headers["HX-Redirect"]).text

    assert "<h2>No cards made</h2>" in panel_of(page)


@pytest.mark.parametrize("added", ["999", "other", "abc", "-1", "1.5", "", "9" * 5000])
def test_notes_that_are_not_of_this_topic_are_ignored(client, web_db, added):
    topic = make_topic(web_db)
    make_source(web_db, topic)
    other = make_source(web_db, make_topic(web_db, title="The Republic"))
    make_card(web_db, other)
    web_db.commit()
    if added == "other":
        added = str(other.id)

    response = client.get(f"/topics/{topic.id}", params={"added": added})

    assert response.status_code == 200
    assert "<h2>Add notes</h2>" in response.text
    assert "ready" not in response.text


def test_a_failure_is_told_on_top_while_other_notes_are_still_working(client, web_db):
    topic = make_topic(web_db)
    failed = make_notes(web_db, topic, name="Book four.md")
    finish(web_db, failed, error="The model did not answer.")
    make_notes(web_db, topic, name="Book five.md")

    page = client.get(f"/topics/{topic.id}?added={failed.id}").text

    panel = panel_of(page)
    assert "<h2>Making cards</h2>" in panel
    assert "Book five.md Section 1 of 1" in visible_text(panel)
    assert "Book four.md No cards made: The model did not answer." in visible_text(panel)


def test_the_added_notes_are_counted_when_the_others_are_done(client, web_db):
    topic = make_topic(web_db)
    added = make_notes(web_db, topic, name="Book four.md")
    finish(web_db, added, cards=3)
    working = make_notes(web_db, topic, name="Book five.md")
    page = client.get(f"/topics/{topic.id}?added={added.id}").text
    assert "cards ready" not in page
    finish(web_db, working, cards=2)

    update = ask_for_update(client, page).text

    assert "<h2>5 cards ready</h2>" in update


# --- Notes that change while a page is being read --------------------------------------------------


def change_around_reading_the_notes_in_progress(monkeypatch, before=None, after=None) -> None:
    """Change the database once, right before or after a route reads which notes are in progress."""
    read = topic_routes.notes_in_progress
    changes = [(before, after)]

    def read_with_changes(*args):
        change_before, change_after = changes.pop() if changes else (None, None)
        if change_before:
            change_before()
        in_progress = read(*args)
        if change_after:
            change_after()
        return in_progress

    monkeypatch.setattr(topic_routes, "notes_in_progress", read_with_changes)


@pytest.mark.parametrize("moment", ["before", "after"])
def test_notes_that_finish_while_the_page_is_read_are_not_left_making(client, web_db, monkeypatch, moment):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    change_around_reading_the_notes_in_progress(
        monkeypatch, **{moment: lambda: finish(web_db, source, cards=3)}
    )

    page = client.get(f"/topics/{topic.id}?added={source.id}").text
    if update_urls(page):
        page = ask_for_update(client, page).text

    assert "<h2>3 cards ready</h2>" in page
    assert "Making cards&hellip;" not in page


def test_an_update_lists_no_notes_in_the_making_that_it_does_not_follow(client, web_db, monkeypatch):
    """Notes added right after the update has read what is in progress: with polling over, nothing would
    ever change their "Making cards…".
    """
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    finish(web_db, source, cards=3)
    change_around_reading_the_notes_in_progress(
        monkeypatch, after=lambda: make_notes(web_db, topic, name="Book five.md")
    )

    update = ask_for_update(client, page).text

    assert update_urls(update) == []
    assert "Making cards&hellip;" not in update


# --- Cards that are left out -----------------------------------------------------------------------


def add_left_out_cards(
    web_db, source: NoteSource, count: int, question: str = "A small detail?", other_answer: str = ""
) -> None:
    """Without another answer the cards are small details."""
    for _ in range(count):
        card = make_card(web_db, source, question=question)
        card.set_aside, card.other_answer = True, other_answer
    web_db.commit()


def left_out_panel(page: str) -> str:
    """The text of the folded panel with the left-out cards."""
    return visible_text(page[page.index('id="left-out"') :])


def cards_list(page: str) -> str:
    start = page.index('id="cards-notes"')
    return visible_text(page[start : page.index("</details>", start)])


def test_left_out_cards_have_a_list_of_their_own_and_are_not_counted(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    make_card(web_db, source, question="A big idea?")
    add_left_out_cards(web_db, source, 2)

    page = topic_page(client, topic)

    assert "Cards from your notes (1)" in cards_list(page)
    assert "A big idea?" in cards_list(page)
    assert "A small detail?" not in cards_list(page)
    assert "Pasted notes 1 card · 2 left out" in visible_text(page)
    assert '<details class="panel folded" id="left-out">' in page
    assert '<span id="left-out-title">Left out (2)</span>' in page
    panel = left_out_panel(page)
    assert "These don't come up in a quiz. Each one says why." in panel
    assert "Put back what you want to be asked after all." in panel
    assert panel.count("Left out as a small detail.") == 2
    assert panel.count("A small detail?") == 2
    assert panel.count(KIND_LABELS[Kind.FREE_TEXT]) == 2
    assert panel.count("From our own judgements.") == 2
    assert page.count(">Put back</button>") == 2
    # No Edit or Remove: put it back first. Those two buttons belong to the one card in the other list.
    assert (page.count(">Edit</button>"), page.count(">Remove</button>")) == (1, 1)
    assert page.index('id="cards-notes"') < page.index('id="left-out"')
    assert re.search(r"Meditations.*?1 card\b", visible_text(client.get("/topics").text))


def test_each_left_out_card_says_why_under_its_answer(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    add_left_out_cards(web_db, source, 1, question="A date?")
    add_left_out_cards(
        web_db, source, 1, question="Why did it sell?", other_answer="The <new> oven made better bread."
    )

    page = topic_page(client, topic)

    detail_row, unfair_row = page[page.index('id="left-out"') :].split('<div class="card-row">')[1:]
    assert '<p class="hint">Left out as a small detail.</p>' in detail_row
    assert "another answer" not in detail_row
    reason = "Left out because another answer may be right too: “The &lt;new&gt; oven made better bread.”"
    assert f'<p class="hint">{reason}</p>' in " ".join(unfair_row.split())
    assert "small detail" not in unfair_row
    assert unfair_row.index("From our own judgements.") < unfair_row.index('class="hint"')
    assert "<new>" not in page


def test_a_removed_card_is_in_neither_list(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    removed = make_card(web_db, source, question="A removed question?")
    removed.suspended, removed.set_aside = True, True
    web_db.commit()

    page = topic_page(client, topic)

    assert "A removed question?" not in page
    # The empty panel "Left out" is on the page, and the style sheet hides it.
    assert "Left out (0)" in page
    assert 'class="card-row"' not in page


@pytest.mark.parametrize(
    ("left_out", "message"),
    [
        (1, '1 card was left out. "Left out" below says why, and lets you put it back.'),
        (3, '3 cards were left out. "Left out" below says why, and lets you put them back.'),
    ],
)
@pytest.mark.parametrize(("cards", "heading"), [(9, "9 cards ready"), (0, "No cards for the quiz")])
def test_when_done_the_panel_says_what_was_left_out(client, web_db, left_out, message, cards, heading):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    add_cards_to(web_db, source, cards)
    add_left_out_cards(web_db, source, left_out)
    finish(web_db, source)

    update = ask_for_update(client, page)

    assert f"<h2>{heading}</h2>" in update.text
    assert message in visible_text(update.text)
    assert "small detail" not in visible_text(update.text)
    assert "No cards made" not in update.text
    assert f"Book four.md {cards} cards · {left_out} left out" in visible_text(topic_page(client, topic))
    # After the last section the page asks for its lists.
    assert says_cards_changed(update)
    assert f"Left out ({left_out})" in ask_for_card_lists(client, topic.id)


def test_without_left_out_cards_nothing_is_said_about_them(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    add_cards_to(web_db, source, 2)
    finish(web_db, source)

    update = ask_for_update(client, page).text

    assert "left out" not in visible_text(update).lower()
    assert "<details" not in update


@pytest.mark.parametrize(
    ("cards", "status", "heading", "problem"),
    [
        (2, SourceStatus.DONE, "2 cards ready", "Some cards could not be made: One section got no answer."),
        (0, SourceStatus.DONE, "No cards for the quiz", "Some cards could not be made: One section got"),
        (0, SourceStatus.FAILED, "No cards for the quiz", "Making cards stopped early: One section got"),
    ],
)
def test_what_went_wrong_is_told_together_with_what_was_left_out(
    client, web_db, cards, status, heading, problem
):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic)
    page = topic_page(client, topic)
    add_cards_to(web_db, source, cards)
    add_left_out_cards(web_db, source, 4)
    source.status = status
    source.error = "One section got no answer."
    web_db.commit()

    update = ask_for_update(client, page).text

    assert f"<h2>{heading}</h2>" in update
    assert "4 cards were left out." in visible_text(update)
    assert problem in visible_text(update)
    assert "No cards made" not in update
    assert problem in visible_text(topic_page(client, topic))


@pytest.mark.parametrize(
    ("cards", "left_out", "counted"),
    [
        (9, 3, "9 cards so far · 3 left out"),
        (1, 1, "1 card so far · 1 left out"),
        (0, 4, "no cards yet · 4 left out"),
    ],
)
def test_the_progress_line_says_how_many_were_left_out(client, web_db, cards, left_out, counted):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic, done=1, total=7)
    add_cards_to(web_db, source, cards)
    add_left_out_cards(web_db, source, left_out)

    page = topic_page(client, topic)

    assert f"Book four.md Section 2 of 7 · {counted}" in visible_text(page)


def test_cards_that_are_left_out_update_the_panel(client, web_db):
    topic = make_topic(web_db)
    source = make_notes(web_db, topic, done=0, total=2)
    add_cards_to(web_db, source, 2)
    page = topic_page(client, topic)
    for card in web_db.scalars(select(Card)):
        card.set_aside = True
    add_cards_to(web_db, source, 2)

    update = ask_for_update(client, page)

    assert "2 cards so far · 2 left out" in visible_text(update.text)


def test_cards_left_out_before_the_page_loads_are_announced_on_top(client, web_db, fake_provider):
    topic = make_topic(web_db)
    web_db.commit()
    fake_provider.queue(generated_cards())
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("1"))
    fake_provider.queue(NOTHING_SUITABLE)

    page = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": NOTES}).text

    assert "<h2>No cards for the quiz</h2>" in panel_of(page)
    assert "1 card was left out." in visible_text(panel_of(page))
    assert "Start today's quiz" not in visible_text(page)
    assert "Where does disturbance come from?" in left_out_panel(page)


def test_regenerate_deletes_left_out_cards_too(client, web_db, fake_provider):
    topic = make_topic(web_db)
    source = make_source(web_db, topic, text=NOTES)
    add_left_out_cards(web_db, source, 2)
    make_card(web_db, source, question="One that was put back")
    web_db.commit()
    fake_provider.queue(generated_cards(question="A fresh question"))
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    client.post(f"/sources/{source.id}/regenerate")

    web_db.expire_all()
    assert [card.question for card in web_db.scalars(select(Card))] == ["A fresh question"]


# --- Coming back with the Back button --------------------------------------------------------------


def test_the_topic_page_loads_again_when_it_comes_back_from_the_browsers_cache(client, web_db):
    """Otherwise the button could still say "Adding…" and be disabled."""
    topic = make_topic(web_db)
    web_db.commit()

    page = topic_page(client, topic)

    element = '<div hx-get="/reload-page" hx-trigger="pageshow[persisted] from:window"></div>'
    assert element in page
    # Inside the form it would take over the form's HTMX settings.
    assert page.index("</form>") < page.index(element)
    response = client.get("/reload-page", headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"


# --- Sending the form ------------------------------------------------------------------------------


def test_the_button_says_adding_and_cannot_be_pressed_twice(client, web_db):
    topic = make_topic(web_db)
    web_db.commit()

    page = topic_page(client, topic)

    assert f'hx-post="/topics/{topic.id}/notes"' in page
    # After a mistake the new form takes the place of this one.
    assert 'hx-swap="outerHTML show:top"' in page
    assert 'hx-encoding="multipart/form-data"' in page
    assert 'hx-disabled-elt="find button"' in page
    assert '<span class="button-busy-label">Adding&hellip;</span>' in page


def test_notes_sent_by_htmx_load_the_topic_page(client, web_db, fake_provider):
    topic = make_topic(web_db)
    web_db.commit()
    fake_provider.queue(generated_cards())
    fake_provider.queue(GOOD_ANSWER)
    fake_provider.queue(importance_answer("2"))
    fake_provider.queue(NO_OTHER_ANSWERS)
    fake_provider.queue(NOTHING_SUITABLE)

    response = client.post(
        f"/topics/{topic.id}/notes", data={"pasted_text": NOTES}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    source = web_db.scalars(select(NoteSource)).one()
    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}?added={source.id}"


@pytest.mark.parametrize(
    ("data", "files", "message"),
    [
        ({"pasted_text": "  "}, None, "Paste some notes"),
        (
            {"pasted_text": "Kept text"},
            {"notes_file": ("notes.docx", b"binary", "application/octet-stream")},
            "Can&#39;t read",
        ),
    ],
)
def test_htmx_gets_the_form_back_with_the_error(client, web_db, data, files, message):
    """HTMX only swaps in a successful response."""
    topic = make_topic(web_db)
    web_db.commit()

    response = client.post(
        f"/topics/{topic.id}/notes", data=data, files=files, headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    assert response.text.lstrip().startswith("<form")
    assert message in response.text
    assert data["pasted_text"] in response.text
    assert web_db.scalars(select(NoteSource)).all() == []


@pytest.mark.parametrize("pasted_text", ["", "Kept text"])
def test_the_folded_form_is_open_when_it_has_something_to_show(client, web_db, pasted_text):
    topic = make_topic(web_db)
    make_notes(web_db, topic)

    files = {"notes_file": ("notes.docx", b"binary", "application/octet-stream")}
    response = client.post(f"/topics/{topic.id}/notes", data={"pasted_text": pasted_text}, files=files)

    assert response.status_code == 400
    assert re.search(r"<details[^>]* open", response.text)
    assert "Can&#39;t read" in response.text
