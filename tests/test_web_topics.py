from datetime import date

import pytest
from sqlalchemy import select

from quiz.models import Card, NoteSource, Review, SourceStatus, StudyDay, Topic
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS
from tests.factories import make_card, make_example_card, make_source, make_topic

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
    assert page.count("with comparisons to other topics") == 2
    assert "Author (optional)" in client.get(f"/topics/{topic.id}/edit").text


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


def test_status_keeps_polling_while_generating(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic, status=SourceStatus.GENERATING)
    source.sections_total = 7
    source.sections_done = 3
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert "3 of 7 sections" in response.text
    assert 'hx-trigger="every 2s"' in response.text
    assert "HX-Refresh" not in response.headers


def test_status_reloads_the_page_when_generation_has_ended(client, web_db):
    topic = make_topic(web_db)
    source = make_source(web_db, topic, status=SourceStatus.DONE)
    make_card(web_db, source)
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert response.headers["HX-Refresh"] == "true"
    assert "every 2s" not in response.text
    assert "1 card" in response.text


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
    fake_provider.queue(NOTHING_SUITABLE)

    response = client.post(f"/sources/{source.id}/regenerate")

    assert response.headers["HX-Redirect"] == f"/topics/{topic.id}"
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


def test_status_says_when_topics_are_being_compared(client, web_db):
    source = make_source(web_db, make_topic(web_db), status=SourceStatus.GENERATING)
    source.sections_total = 7
    source.sections_done = 7
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert "All 7 sections done. Comparing with your other topics" in response.text
    assert 'hx-trigger="every 2s"' in response.text


def test_status_does_not_deny_cards_made_before_a_failure(client, web_db):
    source = make_source(web_db, make_topic(web_db), status=SourceStatus.FAILED)
    source.error = "The app restarted."
    make_card(web_db, source)
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert "1 card" in response.text
    assert "Making cards stopped early: The app restarted." in response.text
    assert "No cards made" not in response.text


def test_status_says_why_no_cards_were_made(client, web_db):
    source = make_source(web_db, make_topic(web_db), status=SourceStatus.FAILED)
    source.error = "The LLM did not answer."
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert "No cards made: The LLM did not answer." in response.text


def test_status_says_why_some_cards_could_not_be_made(client, web_db):
    source = make_source(web_db, make_topic(web_db), status=SourceStatus.DONE)
    source.error = "One section got no answer."
    make_card(web_db, source)
    web_db.commit()

    response = client.get(f"/sources/{source.id}/status")

    assert "1 card" in response.text
    assert "Some cards could not be made: One section got no answer." in response.text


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
    assert f"Cards ({len(KIND_LABELS)})" in page
