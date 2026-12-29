import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from quiz.models import Card, NoteSource, SourceStatus, Topic

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from import_cards import CardImportError, import_cards  # noqa: E402

NOTES = "Things themselves do not touch the soul.\nOur disturbance comes only from our own judgements."


@pytest.fixture
def source_id(session_factory) -> int:
    with session_factory() as db:
        topic = Topic(title="Meditations", author="Marcus Aurelius")
        source = NoteSource(topic=topic, name="Pasted notes", text=NOTES)
        db.add(source)
        db.commit()
        return source.id


def test_saves_valid_cards_and_reports_dropped_ones(session_factory, source_id):
    raw_cards = [
        {
            "kind": "free_text",
            "question": "Where does our disturbance come from?",
            "answer": "Our own judgements.",
            "source_quote": "our disturbance comes only from our own judgements",
        },
        {
            "kind": "multiple_choice",
            "question": "What does not touch the soul?",
            "answer": "Things themselves",
            "choices": ["Things themselves", "Other people", "The gods", "Fortune"],
            "source_quote": "Things themselves do not touch the soul.",
        },
        {
            "kind": "free_text",
            "question": "Who was emperor?",
            "answer": "Marcus",
            "source_quote": "Marcus was a Roman emperor.",
        },
        {
            "kind": "multiple_choice",
            "question": "What touches the soul?",
            "answer": "Nothing",
            "choices": ["Nothing", "Things"],
            "source_quote": "Things themselves do not touch the soul.",
        },
    ]

    result = import_cards(session_factory, source_id, raw_cards)

    assert len(result.kept) == 2
    assert [number for number, _reason in result.dropped] == [3, 4]
    assert "not in the notes" in result.dropped[0][1]
    with session_factory() as db:
        cards = db.scalars(select(Card)).all()
        assert [card.kind for card in cards] == ["free_text", "multiple_choice"]
        assert all(card.fsrs_state and card.due and card.review_count == 0 for card in cards)
        assert not any(card.set_aside for card in cards)
        assert cards[1].choices == ["Things themselves", "Other people", "The gods", "Fortune"]
        assert db.get(NoteSource, source_id).status == SourceStatus.DONE


SPOT_MISTAKE = {
    "kind": "spot_mistake",
    "content": {
        "passage": "Things themselves do not touch the soul.",
        "original_phrase": "soul",
        "wrong_phrase": "body",
    },
}


def test_saves_the_content_of_the_other_kinds(session_factory, source_id):
    raw_cards = [
        SPOT_MISTAKE,
        {
            "kind": "who_am_i",
            "answer": "Judgement",
            "content": {
                "clues": [
                    {"text": "I am not a thing itself.", "quote": "Things themselves do not touch the soul."},
                    {"text": "I am your own.", "quote": "our own judgements"},
                    {
                        "text": "I disturb you.",
                        "quote": "Our disturbance comes only from our own judgements.",
                    },
                ]
            },
        },
        {
            "kind": "defend_view",
            "question": "Nothing outside us can upset us.",
            "answer": "Things do not touch the soul. Only our own judgements disturb us.",
            "source_quote": "Our disturbance comes only from our own judgements.",
        },
    ]

    result = import_cards(session_factory, source_id, raw_cards)

    assert result.dropped == []
    with session_factory() as db:
        spot_mistake, who_am_i, defend_view = db.scalars(select(Card).order_by(Card.id)).all()
        assert spot_mistake.content == SPOT_MISTAKE["content"]
        assert spot_mistake.answer == "“body” should be “soul”"
        assert who_am_i.content == raw_cards[1]["content"]
        assert defend_view.content is None


def test_skips_comparisons_and_explains_why(session_factory, source_id):
    comparison = {"kind": "compare_topics", "question": "?", "answer": "!", "source_quote": NOTES}

    result = import_cards(session_factory, source_id, [comparison, SPOT_MISTAKE])

    assert [card.kind for card in result.kept] == ["spot_mistake"]
    ((number, reason),) = result.dropped
    assert number == 1
    assert "two topics" in reason


def test_unknown_source_is_an_error(session_factory):
    with pytest.raises(CardImportError):
        import_cards(session_factory, 999, [])
