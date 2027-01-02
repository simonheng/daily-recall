import html
import re
from datetime import date

import pytest
from sqlalchemy import select

from quiz.models import Card, NoteSource, Review, StudyDay, Topic
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS, TIMELINE_KINDS
from tests.factories import add_left_out_cards, make_card, make_example_card, make_source, make_topic
from tests.progress_page import (
    left_out_panel,
    part_of,
    topic_page,
    visible_text,
)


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


def test_the_newest_topic_is_listed_first(client, web_db):
    make_topic(web_db, title="Meditations")
    make_topic(web_db, title="Enchiridion")
    web_db.commit()

    page = client.get("/topics").text

    assert page.index("Enchiridion") < page.index("Meditations")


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


# --- Cards that are left out -----------------------------------------------------------------------


def cards_list(page: str) -> str:
    return visible_text(part_of(page, "cards-notes"))


def test_left_out_cards_have_a_list_of_their_own_and_are_not_counted(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    make_card(web_db, source, question="A big idea?")
    add_left_out_cards(web_db, source, 2)

    page = topic_page(client, topic.id)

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

    page = topic_page(client, topic.id)

    detail_row, unfair_row = part_of(page, "left-out").split('<div class="card-row">')[1:]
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

    page = topic_page(client, topic.id)

    assert "A removed question?" not in page
    # The empty panel "Left out" is on the page, and the style sheet hides it.
    assert "Left out (0)" in page
    assert 'class="card-row"' not in page


# --- Coming back with the Back button --------------------------------------------------------------


def test_the_topic_page_loads_again_when_it_comes_back_from_the_browsers_cache(client, web_db):
    """Otherwise the button could still say "Adding…" and be disabled."""
    topic = make_topic(web_db)
    web_db.commit()

    page = topic_page(client, topic.id)

    element = '<div hx-get="/reload-page" hx-trigger="pageshow[persisted] from:window"></div>'
    assert element in page
    # Inside the form it would take over the form's HTMX settings.
    assert page.index("</form>") < page.index(element)
    response = client.get("/reload-page", headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"
