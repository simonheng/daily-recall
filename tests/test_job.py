import re
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from sqlalchemy import select

from quiz.generation.job import (
    INTERRUPTED_MESSAGE,
    NO_CARDS_MESSAGE,
    cards_are_being_made,
    mark_interrupted_sources_failed,
    run_generation,
    start_generation,
)
from quiz.library import reset_source_for_regeneration
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.base import LLMError
from quiz.llm.card_prompts import GENERATION_PROMPT
from quiz.llm.fairness import REWRITE_SYSTEM_PROMPT, SUSPECT_SYSTEM_PROMPT
from quiz.llm.fake import FakeCall, FakeProvider
from quiz.llm.importance import IMPORTANCE_SYSTEM_PROMPT
from quiz.llm.mock import MockProvider
from quiz.models import Card, DailyQuiz, NoteSource, SourceStatus, utc_now
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.free_text import ANSWER_CHECK_SYSTEM_PROMPT
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_KINDS, TYPES_BY_KIND, load_content
from quiz.quiz_days import quiz_day_of
from tests.factories import make_source, make_topic
from tests.held_job import HeldJob
from tests.raw_cards import (
    GOOD_ANSWER,
    GOOD_PUZZLE,
    NO_OTHER_ANSWERS,
    NOTHING_SUITABLE,
    free_text,
    importance_answer,
    kept_card,
    other_answers_response,
    rewrite_response,
)

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

# Two paragraphs of about 1,000 characters each, so the notes are split into two sections.
FIRST_PARAGRAPH = "Things themselves do not touch the soul. " + "The Stoic examines each impression. " * 27
SECOND_PARAGRAPH = "Virtue is the only good, said Zeno. " + "The sage lives according to nature. " * 27
TWO_SECTION_NOTES = f"{FIRST_PARAGRAPH}\n\n{SECOND_PARAGRAPH}"


def card_maker_problem_text(problem: str) -> str:
    """What the topic page says about an LLM error while cards were made."""
    return f"There is a problem with the model that makes the cards. {problem}"


def notes_card(quote: str) -> dict:
    """A typed card that quotes this passage and has it as its answer."""
    return free_text(quote, question="What does the notes passage say?", answer=quote)


def cards_response(quote: str) -> dict:
    return {"cards": [notes_card(quote)]}


# The system prompts of the request for a section's normal cards, and of those for its special card.
NORMAL_REQUEST = [GENERATION_PROMPT.system]
SPECIAL_REQUESTS = [TYPES_BY_KIND[kind].special_prompt.system for kind in SPECIAL_KINDS]


# A request for cards that goes wrong: the request itself, or an answer that has no list of cards. With what
# the topic page then says.
FAILED_REQUESTS = [
    (LLMError("Ollama timed out"), "Ollama timed out"),
    ({"something": "else"}, "The model's answer has no list of cards."),
]
FAILED_REQUEST_IDS = ["no answer", "no list"]


def add_source(session_factory, text: str = TWO_SECTION_NOTES, title: str = "Meditations") -> int:
    """A new topic with these notes, for which no cards were made yet."""
    with session_factory() as db:
        topic = make_topic(db, title=title)
        source = make_source(db, topic, text=text, status="pending")
        db.commit()
        return source.id


def load_source(session_factory, source_id: int) -> NoteSource:
    with session_factory() as db:
        return db.get(NoteSource, source_id)


def count_cards(session_factory) -> int:
    with session_factory() as db:
        return len(list(db.scalars(select(Card))))


def test_generates_cards_for_every_section_and_records_progress(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider(
        [
            *kept_card(notes_card("Things themselves do not touch the soul")),
            NOTHING_SUITABLE,
            *kept_card(notes_card("Virtue is the only good")),
            NOTHING_SUITABLE,
        ]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.DONE
    assert source.sections_total == 2
    assert source.sections_done == 2
    assert source.error == ""
    assert count_cards(session_factory) == 2
    assert "Meditations" in provider.calls[0].user


def test_new_cards_get_a_schedule_and_belong_to_the_source(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(
        [*kept_card(notes_card("Things themselves do not touch the soul")), NOTHING_SUITABLE]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    with session_factory() as db:
        card = db.scalars(select(Card)).one()
        assert card.source_id == source_id
        assert card.review_count == 0
        assert card.fsrs_state
        assert card.due is not None


@pytest.mark.parametrize(("failure", "problem"), FAILED_REQUESTS, ids=FAILED_REQUEST_IDS)
def test_one_failing_section_keeps_the_cards_of_the_others(session_factory, failure, problem):
    source_id = add_source(session_factory)
    provider = FakeProvider(
        [
            failure,
            NOTHING_SUITABLE,
            *kept_card(notes_card("Virtue is the only good")),
            NOTHING_SUITABLE,
        ]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.DONE
    assert source.sections_done == 2
    assert source.error == card_maker_problem_text(problem)
    assert count_cards(session_factory) == 1


def test_fails_when_no_section_gives_cards(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider([LLMError("Ollama timed out")] * 4)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.FAILED
    assert source.error == card_maker_problem_text("Ollama timed out")


def test_fails_with_a_message_when_all_cards_are_dropped(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(
        [cards_response("A quote that is not in the notes at all, invented by the model"), NOTHING_SUITABLE]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.FAILED
    assert source.error == NO_CARDS_MESSAGE


def test_a_missing_source_is_ignored(session_factory):
    provider = FakeProvider()

    run_generation(session_factory, lambda: provider, lambda: provider, source_id=12345)

    assert provider.calls == []


def test_start_generation_runs_in_a_background_thread(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(
        [*kept_card(notes_card("Things themselves do not touch the soul")), NOTHING_SUITABLE]
    )

    thread = start_generation(session_factory, lambda: provider, lambda: provider, source_id)
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert load_source(session_factory, source_id).status == SourceStatus.DONE


def test_an_unexpected_crash_in_the_thread_is_shown_on_the_source(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)

    def broken_provider_factory():
        raise RuntimeError("boom")

    thread = start_generation(session_factory, broken_provider_factory, broken_provider_factory, source_id)
    thread.join(timeout=5)

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.FAILED
    assert source.error == "Something went wrong: boom"


def test_cards_are_being_made_as_long_as_a_thread_runs(session_factory):
    source_id = add_source(session_factory)
    held = HeldJob()

    def wait_for_the_test() -> FakeProvider:
        held.wait()
        raise RuntimeError("enough")

    assert not cards_are_being_made()
    with held.released_at_the_end():
        start_generation(session_factory, wait_for_the_test, wait_for_the_test, source_id)
        assert cards_are_being_made()

    assert not cards_are_being_made()


def test_sources_left_generating_by_a_restart_are_marked_failed(session_factory):
    with session_factory() as db:
        topic = make_topic(db)
        interrupted = make_source(db, topic, status=SourceStatus.GENERATING)
        finished = make_source(db, topic, status=SourceStatus.DONE)
        db.commit()
        interrupted_id, finished_id = interrupted.id, finished.id

    mark_interrupted_sources_failed(session_factory)

    assert load_source(session_factory, interrupted_id).status == SourceStatus.FAILED
    assert load_source(session_factory, interrupted_id).error == INTERRUPTED_MESSAGE
    assert load_source(session_factory, finished_id).status == SourceStatus.DONE


# --- Special cards --------------------------------------------------------------------------------


def special_kinds_asked(provider: FakeProvider) -> list[str]:
    """Which special kinds the LLM was asked for, in order."""
    kind_by_prompt = {TYPES_BY_KIND[kind].special_prompt.system: kind for kind in SPECIAL_KINDS}
    return [kind_by_prompt[call.system] for call in provider.calls if call.system in kind_by_prompt]


def test_every_section_gets_the_next_special_kind(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider([NOTHING_SUITABLE] * 4)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    first_kind, second_kind = special_kinds_asked(provider)
    assert SPECIAL_KINDS.index(second_kind) == SPECIAL_KINDS.index(first_kind) + 1


def test_short_notes_do_not_all_get_the_same_special_kind(session_factory):
    # One section each, and every section asks for its cards and for one special card.
    provider = FakeProvider([NOTHING_SUITABLE] * 2 * len(SPECIAL_KINDS))

    for number in range(len(SPECIAL_KINDS)):
        source_id = add_source(session_factory, text=f"Short notes, number {number}.")
        run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert sorted(special_kinds_asked(provider)) == sorted(SPECIAL_KINDS)


def spot_mistake_response() -> dict:
    return {
        "cards": [
            {
                "content": {
                    "passage": "Things themselves do not touch the soul.",
                    "original_phrase": "the soul",
                    "wrong_phrase": "the body",
                }
            }
        ]
    }


def run_with_spot_mistake(session_factory, first_response) -> int:
    """Generate cards for one section that gets "spot the mistake" as its special card."""
    # The id of the notes decides which special kind comes first.
    source_id = SPECIAL_KINDS.index(Kind.SPOT_MISTAKE)
    with session_factory() as db:
        topic = make_topic(db)
        db.add(NoteSource(id=source_id, topic_id=topic.id, name="Pasted notes", text=FIRST_PARAGRAPH))
        db.commit()
    provider = FakeProvider([first_response, spot_mistake_response()])
    run_generation(session_factory, lambda: provider, lambda: provider, source_id)
    return source_id


def test_a_special_card_is_saved_with_its_content(session_factory):
    source_id = run_with_spot_mistake(session_factory, NOTHING_SUITABLE)

    with session_factory() as db:
        card = db.scalars(select(Card)).one()
        assert card.kind == Kind.SPOT_MISTAKE
        assert card.source_id == source_id
        assert load_content(card).wrong_phrase == "the body"
        assert card.answer == "“the body” should be “the soul”"


def test_a_failed_normal_request_does_not_stop_the_special_card(session_factory):
    source_id = run_with_spot_mistake(session_factory, LLMError("Not valid JSON"))

    source = load_source(session_factory, source_id)
    assert source.status == SourceStatus.DONE
    assert source.error == card_maker_problem_text("Not valid JSON")
    assert count_cards(session_factory) == 1


@pytest.mark.parametrize(("failure", "problem"), FAILED_REQUESTS, ids=FAILED_REQUEST_IDS)
def test_a_failed_special_request_keeps_the_normal_cards(session_factory, failure, problem):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider([*kept_card(notes_card("Things themselves do not touch the soul")), failure])

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, card_maker_problem_text(problem))
    assert count_cards(session_factory) == 1


MATCHES = [("Things", "Stay outside"), ("Soul", "Is left alone"), ("Sage", "Looks")]
# Match pairs about the first paragraph, with the fields that only make the model think.
MATCH_PAIRS_RESPONSE = {
    "cards": [
        {
            "items_are": "thing",
            "matches_are": "what is said of it",
            "question": "Match each thing with what is said of it.",
            "content": {
                "pairs": [
                    {"left": left, "right": right, "quote": "Things themselves do not touch the soul."}
                    for left, right in MATCHES
                ]
            },
        }
    ]
}


# A view about the first paragraph, with the field that only makes the model think.
VIEW_RESPONSE = {
    "cards": [
        {
            "reasons": ["things do not touch the soul"],
            "question": "Things cannot harm the soul.",
            "answer": "They stay outside it.",
            "source_quote": "Things themselves do not touch the soul.",
        }
    ]
}
CHECKED_RESPONSES = {Kind.MATCH_PAIRS: MATCH_PAIRS_RESPONSE, Kind.DEFEND_VIEW: VIEW_RESPONSE}


def run_with_checked_card(session_factory, kind: Kind, *check_answers) -> int:
    """Generate cards for one section that gets a card of this kind as its special card."""
    source_id = SPECIAL_KINDS.index(kind)
    with session_factory() as db:
        topic = make_topic(db)
        db.add(NoteSource(id=source_id, topic_id=topic.id, name="Pasted notes", text=FIRST_PARAGRAPH))
        db.commit()
    normal_cards = kept_card(notes_card("Things themselves do not touch the soul"))
    provider = FakeProvider([*normal_cards, CHECKED_RESPONSES[kind], *check_answers])
    run_generation(session_factory, lambda: provider, lambda: provider, source_id)
    return source_id


def test_a_puzzle_is_saved_without_the_fields_that_only_make_the_model_think(session_factory):
    run_with_checked_card(session_factory, Kind.MATCH_PAIRS, GOOD_PUZZLE)

    with session_factory() as db:
        card = db.scalars(select(Card).where(Card.kind == Kind.MATCH_PAIRS)).one()
        assert list(card.content) == ["pairs"]
        assert list(card.content["pairs"][0]) == ["left", "right", "quote"]


def test_a_view_is_saved_without_the_reasons_the_model_wrote_first(session_factory):
    run_with_checked_card(session_factory, Kind.DEFEND_VIEW, GOOD_PUZZLE)

    with session_factory() as db:
        card = db.scalars(select(Card).where(Card.kind == Kind.DEFEND_VIEW)).one()
        assert (card.question, card.content) == ("Things cannot harm the soul.", None)


@pytest.mark.parametrize("kind", CHECKED_RESPONSES)
def test_a_failed_puzzle_check_keeps_the_other_cards_of_the_section(session_factory, kind):
    source_id = run_with_checked_card(session_factory, kind, LLMError("Ollama timed out"))

    source = load_source(session_factory, source_id)
    assert (source.status, source.error, source.sections_done) == (
        SourceStatus.DONE,
        card_maker_problem_text("Ollama timed out"),
        1,
    )
    with session_factory() as db:
        assert [card.kind for card in db.scalars(select(Card))] == [Kind.FREE_TEXT]


MULTIPLE_CHOICE_CARD = {
    "kind": "multiple_choice",
    "question": "What do things not touch?",
    "answer": "The soul",
    "choices": ["The soul", "The body", "The city", "The gods"],
    "source_quote": "Things themselves do not touch the soul",
}


def three_cards_response() -> dict:
    """A multiple-choice card between two free-text cards, so that two checks follow."""
    (first,) = cards_response("Things themselves do not touch the soul")["cards"]
    (second,) = cards_response("The Stoic examines each impression")["cards"]
    return {"cards": [first, MULTIPLE_CHOICE_CARD, second]}


def saved_quotes(session_factory) -> list[str]:
    with session_factory() as db:
        return [card.source_quote for card in db.scalars(select(Card).order_by(Card.id))]


def test_a_failed_answer_check_keeps_the_cards_that_were_ready_and_saves_none_twice(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    responses = [three_cards_response(), GOOD_ANSWER, LLMError("Ollama timed out"), NOTHING_SUITABLE]
    provider = FakeProvider(responses)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error, source.sections_done) == (
        SourceStatus.DONE,
        card_maker_problem_text("Ollama timed out"),
        1,
    )
    # The multiple-choice card and the first free-text card. The second one was never judged.
    assert saved_quotes(session_factory) == ["Things themselves do not touch the soul"] * 2
    assert len(provider.calls) == 4


def test_a_dropped_free_text_card_leaves_no_card(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    bad = {"not_asked": "nothing", "answers": False, "good": False}
    provider = FakeProvider(
        [cards_response("Things themselves do not touch the soul"), bad, NOTHING_SUITABLE]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.FAILED, NO_CARDS_MESSAGE)
    assert count_cards(session_factory) == 0


def test_a_free_text_card_is_saved_with_its_shortened_answer(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    card = cards_response("Things themselves do not touch the soul")
    card["cards"][0]["answer"] = "Things do not touch the soul, and the Stoic knows it"
    extra = {"not_asked": "and the Stoic knows it", "answers": True, "good": False}
    shorter = {"answer": "Things do not touch the soul"}
    rated = [importance_answer("2"), NO_OTHER_ANSWERS]
    provider = FakeProvider([card, extra, shorter, *rated, NOTHING_SUITABLE])

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    with session_factory() as db:
        saved = db.scalars(select(Card)).one()
        assert saved.answer == "Things do not touch the soul"
        assert saved.source_quote == "Things themselves do not touch the soul"


def test_the_normal_cards_are_asked_with_the_section_before(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider([NOTHING_SUITABLE] * 4)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    first, first_special, second, second_special = [call.user for call in provider.calls]
    assert "<before>" not in first
    assert f"<before>\n{FIRST_PARAGRAPH.strip()}\n</before>" in second
    assert f"<section>\n{SECOND_PARAGRAPH.strip()}\n</section>" in second
    assert "<before>" not in first_special + second_special


def during(action: Callable[[], None], *system_prompts: str) -> Callable[[FakeCall], None]:
    """For `before_answer`: does this while the LLM works on a request with one of these system prompts."""

    def before_answer(call: FakeCall) -> None:
        if call.system in system_prompts:
            action()

    return before_answer


def test_a_section_counts_as_done_only_after_its_last_request(session_factory):
    source_id = add_source(session_factory)
    responses = [
        *kept_card(notes_card("Things themselves do not touch the soul")),
        NOTHING_SUITABLE,
        *kept_card(notes_card("Virtue is the only good")),
        NOTHING_SUITABLE,
    ]
    progress: list[tuple[int, int]] = []

    def note_progress(_call: FakeCall) -> None:
        """The source's progress and number of cards at the moment of a request."""
        source = load_source(session_factory, source_id)
        progress.append((source.sections_done, count_cards(session_factory)))

    provider = FakeProvider(responses, before_answer=note_progress)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    first_section = [(0, 0), (0, 0), (0, 1), (0, 1), (0, 1)]
    second_section = [(1, 1), (1, 1), (1, 2), (1, 2), (1, 2)]
    assert progress == first_section + second_section


def test_generation_stops_when_the_notes_are_deleted(session_factory):
    source_id = add_source(session_factory)

    provider = FakeProvider(
        [cards_response("Things themselves do not touch the soul")],
        before_answer=during(partial(delete_notes, session_factory, source_id), GENERATION_PROMPT.system),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert len(provider.calls) == 1
    assert count_cards(session_factory) == 0


# --- New notes with the id of deleted ones --------------------------------------------------------


def delete_notes(session_factory, source_id: int) -> None:
    with session_factory() as db:
        db.delete(db.get(NoteSource, source_id))
        db.commit()


def replace_notes(session_factory, source_id: int) -> None:
    """Delete the notes and add new ones to the same topic. SQLite gives them the same id."""
    with session_factory() as db:
        old_source = db.get(NoteSource, source_id)
        topic = old_source.topic
        db.delete(old_source)
        db.commit()
        new_source = make_source(db, topic, text="Completely different notes.", status=SourceStatus.PENDING)
        db.commit()
        assert new_source.id == source_id


def replacing_the_notes(session_factory, source_id: int, *system_prompts: str) -> Callable[[FakeCall], None]:
    """For `before_answer`: the user replaces the notes while the LLM works on a request with one of these
    system prompts.
    """
    return during(partial(replace_notes, session_factory, source_id), *system_prompts)


def assert_new_notes_are_untouched(session_factory, source_id: int) -> None:
    source = load_source(session_factory, source_id)
    assert source.text == "Completely different notes."
    assert (source.status, source.error) == (SourceStatus.PENDING, "")
    assert (source.sections_total, source.sections_done) == (0, 0)
    assert count_cards(session_factory) == 0


@pytest.mark.parametrize(
    ("responses", "replaced_during"),
    [
        ([cards_response("Things themselves do not touch the soul"), NOTHING_SUITABLE], NORMAL_REQUEST),
        ([LLMError("Ollama timed out"), NOTHING_SUITABLE], NORMAL_REQUEST),
        ([RuntimeError("boom"), NOTHING_SUITABLE], NORMAL_REQUEST),
        ([NOTHING_SUITABLE, NOTHING_SUITABLE], SPECIAL_REQUESTS),
    ],
    # The number of the request during which the notes are replaced, and the response of that request.
    ids=["1-response0", "1-response1", "1-response2", "2-response3"],
)
def test_new_notes_with_the_same_id_get_nothing_from_the_old_job(session_factory, responses, replaced_during):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(
        responses, before_answer=replacing_the_notes(session_factory, source_id, *replaced_during)
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert_new_notes_are_untouched(session_factory, source_id)


@pytest.mark.parametrize("verdict", [GOOD_ANSWER, {"good": False}])
def test_the_old_job_stops_asking_when_the_notes_are_replaced_during_an_answer_check(
    session_factory, verdict
):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    responses = [three_cards_response(), verdict, GOOD_ANSWER, NOTHING_SUITABLE]
    provider = FakeProvider(
        responses,
        before_answer=replacing_the_notes(session_factory, source_id, ANSWER_CHECK_SYSTEM_PROMPT),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert len(provider.calls) == 2
    assert_new_notes_are_untouched(session_factory, source_id)


def test_new_notes_are_not_finished_by_the_old_job(session_factory):
    """Here the notes are replaced during the last request, so only finishing the job is left."""
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    source_id = add_source(session_factory, text=STOIC_NOTES)
    provider = FakeProvider(
        [NOTHING_SUITABLE] * 3,
        before_answer=replacing_the_notes(session_factory, source_id, COMPARISON_PROMPT.system),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert len(provider.calls) == 3
    assert_new_notes_are_untouched(session_factory, source_id)


def test_new_notes_do_not_fail_because_the_old_job_got_no_provider(session_factory):
    source_id = add_source(session_factory)

    def replace_notes_and_fail():
        replace_notes(session_factory, source_id)
        raise RuntimeError("Something broke.")

    run_generation(session_factory, replace_notes_and_fail, replace_notes_and_fail, source_id)

    assert_new_notes_are_untouched(session_factory, source_id)


def test_no_comparison_with_new_notes_that_got_the_id_of_the_compared_ones(session_factory):
    stoic_id = add_source(session_factory, text=STOIC_NOTES)
    # Added last, so that its id is free again after deleting it.
    plato_id = add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    comparison = comparison_response("virtue alone brings happiness", "virtue brings happiness")
    responses = [NOTHING_SUITABLE, NOTHING_SUITABLE, comparison]
    provider = FakeProvider(
        responses, before_answer=replacing_the_notes(session_factory, plato_id, COMPARISON_PROMPT.system)
    )

    run_generation(session_factory, lambda: provider, lambda: provider, stoic_id)

    assert len(provider.calls) == 3
    assert_new_notes_are_untouched(session_factory, plato_id)


# --- Comparisons ----------------------------------------------------------------------------------

STOIC_NOTES = "The Stoics say that virtue alone brings happiness, and that fortune cannot harm the sage."
PLATO_NOTES = "Plato shows that virtue brings happiness even when fortune turns against the sage."
SHIP_NOTES = "The Phoenicians built cedar ships and sailed with purple cloth to distant harbours."


def comparison_response(quote: str, other_quote: str) -> dict:
    return {
        "cards": [
            {
                "question": "Do both topics agree on virtue and happiness?",
                "answer": "Yes, in both virtue is enough.",
                "source_quote": quote,
                "content": {"other_quote": other_quote},
            }
        ]
    }


def generate(session_factory, source_id: int, *comparison_responses) -> FakeProvider:
    """Run the job for notes of one section, with nothing but the given comparisons."""
    provider = FakeProvider([NOTHING_SUITABLE, NOTHING_SUITABLE, *comparison_responses])
    run_generation(session_factory, lambda: provider, lambda: provider, source_id)
    return provider


def comparisons(session_factory) -> list[Card]:
    with session_factory() as db:
        return list(db.scalars(select(Card).where(Card.kind == Kind.COMPARE_TOPICS).order_by(Card.id)))


def test_new_notes_are_compared_with_another_topic(session_factory):
    plato_id = add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    add_source(session_factory, text=SHIP_NOTES, title="The Phoenicians")
    stoic_id = add_source(session_factory, text=STOIC_NOTES)

    provider = generate(
        session_factory,
        stoic_id,
        comparison_response("virtue alone brings happiness", "virtue brings happiness"),
    )

    assert "The Republic" in provider.calls[2].user
    assert PLATO_NOTES in provider.calls[2].user
    (card,) = comparisons(session_factory)
    assert (card.source_id, card.other_source_id) == (stoic_id, plato_id)
    assert load_content(card).other_quote == "virtue brings happiness"
    assert load_source(session_factory, stoic_id).status == SourceStatus.DONE


def test_notes_of_the_same_topic_are_not_compared(session_factory):
    source_id = add_source(session_factory, text=STOIC_NOTES)
    with session_factory() as db:
        make_source(db, db.get(NoteSource, source_id).topic, text=PLATO_NOTES)
        db.commit()

    provider = generate(session_factory, source_id)

    assert len(provider.calls) == 2


def test_at_most_two_comparisons_and_no_section_twice(session_factory):
    for number in range(3):
        notes = f"{PLATO_NOTES} This is version {number}."
        add_source(session_factory, text=notes, title=f"Topic {number}")
    # Three sections that all have something in common with the other topics.
    sections = [
        f"{STOIC_NOTES} Chapter {word}. " + "More follows here. " * 60 for word in ["one", "two", "three"]
    ]
    source_id = add_source(session_factory, text="\n\n".join(sections))
    provider = FakeProvider(
        [NOTHING_SUITABLE] * 6
        + [comparison_response("virtue alone brings happiness", "virtue brings happiness")] * 3
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    first, second = comparisons(session_factory)
    assert first.other_source_id != second.other_source_id
    assert chapter_in(provider.calls[6].user) != chapter_in(provider.calls[7].user)


def chapter_in(prompt: str) -> str:
    return re.search(r"Chapter \w+", prompt).group()


def test_nothing_worth_comparing_is_not_an_error(session_factory):
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    source_id = add_source(session_factory, text=STOIC_NOTES)
    provider = FakeProvider(
        [*kept_card(notes_card("fortune cannot harm the sage")), NOTHING_SUITABLE, NOTHING_SUITABLE]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")
    assert comparisons(session_factory) == []


@pytest.mark.parametrize(("failure", "problem"), FAILED_REQUESTS, ids=FAILED_REQUEST_IDS)
def test_a_failed_comparison_keeps_the_other_cards(session_factory, failure, problem):
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    source_id = add_source(session_factory, text=STOIC_NOTES)
    provider = FakeProvider(
        [*kept_card(notes_card("fortune cannot harm the sage")), NOTHING_SUITABLE, failure]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, card_maker_problem_text(problem))
    assert count_cards(session_factory) == 1


def test_more_notes_do_not_repeat_a_comparison(session_factory):
    """A section that was compared with this topic once is not used again, in either direction."""
    plato_id = add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    stoic_id = add_source(session_factory, text=STOIC_NOTES)
    generate(
        session_factory,
        stoic_id,
        comparison_response("virtue alone brings happiness", "virtue brings happiness"),
    )
    with session_factory() as db:
        stoic_topic = db.get(NoteSource, stoic_id).topic
        plato_topic = db.get(NoteSource, plato_id).topic
        more_stoic_id = make_source(db, stoic_topic, text=f"{STOIC_NOTES} And so on.").id
        more_plato_id = make_source(db, plato_topic, text=f"{PLATO_NOTES} And so on.").id
        db.commit()

    for source_id in [more_stoic_id, more_plato_id]:
        provider = generate(session_factory, source_id)
        assert len(provider.calls) == 2  # no request for a comparison
    assert len(comparisons(session_factory)) == 1


def test_a_quote_with_other_punctuation_still_counts_as_compared(session_factory):
    """The LLM does not always copy a quote to the letter."""
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    stoic_id = add_source(session_factory, text=STOIC_NOTES)
    generate(
        session_factory,
        stoic_id,
        comparison_response(
            "virtue alone brings happiness", "virtue brings happiness, even when fortune turns"
        ),
    )
    assert len(comparisons(session_factory)) == 1
    with session_factory() as db:
        more_notes = make_source(db, db.get(NoteSource, stoic_id).topic, text=f"{STOIC_NOTES} And so on.")
        db.commit()
        more_notes_id = more_notes.id

    provider = generate(session_factory, more_notes_id)

    assert len(provider.calls) == 2  # no request for a comparison


def test_regenerating_the_second_source_replaces_its_comparison(session_factory):
    plato_id = add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    stoic_id = add_source(session_factory, text=STOIC_NOTES)
    generate(
        session_factory,
        stoic_id,
        comparison_response("virtue alone brings happiness", "virtue brings happiness"),
    )

    with session_factory() as db:
        reset_source_for_regeneration(db, db.get(NoteSource, plato_id))
        db.commit()
    assert comparisons(session_factory) == []
    generate(
        session_factory,
        plato_id,
        comparison_response("virtue brings happiness", "virtue alone brings happiness"),
    )

    (card,) = comparisons(session_factory)
    assert (card.source_id, card.other_source_id) == (plato_id, stoic_id)


def test_a_comparison_is_dropped_when_the_other_notes_are_deleted_meanwhile(session_factory):
    plato_id = add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    stoic_id = add_source(session_factory, text=STOIC_NOTES)

    provider = FakeProvider(
        [
            *kept_card(notes_card("fortune cannot harm the sage")),
            NOTHING_SUITABLE,
            comparison_response("virtue alone brings happiness", "virtue brings happiness"),
        ],
        before_answer=during(partial(delete_notes, session_factory, plato_id), COMPARISON_PROMPT.system),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, stoic_id)

    assert comparisons(session_factory) == []
    assert load_source(session_factory, stoic_id).status == SourceStatus.DONE


def test_the_mock_provider_makes_cards_that_can_be_saved(session_factory):
    """The whole job with the provider for trying the app without an LLM."""
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    source_id = add_source(session_factory, text=STOIC_NOTES)

    run_generation(session_factory, MockProvider, MockProvider, source_id)

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")
    assert count_cards(session_factory) > 0


# --- Cards that are left out ----------------------------------------------------------------------


def set_aside_by_quote(session_factory) -> list[tuple[str, bool]]:
    with session_factory() as db:
        return [(card.source_quote, card.set_aside) for card in db.scalars(select(Card).order_by(Card.id))]


def rating_requests(provider: FakeProvider) -> list[str]:
    """What the LLM was sent each time it was asked which cards are small details."""
    return [call.user for call in provider.calls if call.system == IMPORTANCE_SYSTEM_PROMPT]


def run_three_cards(session_factory, *after_the_answer_checks) -> tuple[int, FakeProvider]:
    """One section with a multiple-choice card and two free-text cards. Give the answers to what is asked
    after their answer checks: the rating, the other answers when a typed card stays, and the special card.
    """
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider([three_cards_response(), GOOD_ANSWER, GOOD_ANSWER, *after_the_answer_checks])
    run_generation(session_factory, lambda: provider, lambda: provider, source_id)
    return source_id, provider


def test_a_card_rated_as_a_detail_is_saved_and_set_aside(session_factory):
    # The multiple-choice card is saved first, so it is card 1.
    source_id, _provider = run_three_cards(
        session_factory, importance_answer("1", "3", "2"), NO_OTHER_ANSWERS, NOTHING_SUITABLE
    )

    assert set_aside_by_quote(session_factory) == [
        ("Things themselves do not touch the soul", True),
        ("Things themselves do not touch the soul", False),
        ("The Stoic examines each impression", False),
    ]
    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")


def test_the_number_of_a_rating_is_the_card_it_is_about(session_factory):
    run_three_cards(session_factory, importance_answer("2", "2", "1"), NO_OTHER_ANSWERS, NOTHING_SUITABLE)

    assert [set_aside for _quote, set_aside in set_aside_by_quote(session_factory)] == [False, False, True]


def test_each_section_is_rated_once_after_its_last_check_and_before_its_special_card(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider(
        [
            *kept_card(notes_card("Things themselves do not touch the soul")),
            NOTHING_SUITABLE,
            *kept_card(notes_card("Virtue is the only good")),
            NOTHING_SUITABLE,
        ]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    asked = [call.system == IMPORTANCE_SYSTEM_PROMPT for call in provider.calls]
    assert asked == [False, False, True, False, False] * 2
    first, second = rating_requests(provider)
    assert "Title: Meditations" in first
    assert "Things themselves do not touch the soul" in first
    assert "Virtue is the only good" in second
    assert "Things themselves" not in second


def test_without_normal_cards_nothing_is_rated(session_factory):
    source_id = add_source(session_factory)
    provider = FakeProvider([NOTHING_SUITABLE] * 4)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert rating_requests(provider) == []


@pytest.mark.parametrize(
    "rating",
    [LLMError("Ollama timed out"), importance_answer("2", "1", "1", "1"), {"cards": ["1"]}],
    ids=["no answer", "numbers that do not fit", "wrong form"],
)
def test_a_failed_rating_keeps_all_cards_without_an_error(session_factory, rating):
    source_id, provider = run_three_cards(session_factory, rating, NO_OTHER_ANSWERS, NOTHING_SUITABLE)

    assert [set_aside for _quote, set_aside in set_aside_by_quote(session_factory)] == [False] * 3
    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")
    # All typed cards are checked, and the special card is still asked for.
    (request,) = suspect_requests(provider)
    assert "1. " in request and "2. " in request
    assert len(provider.calls) == 6
    assert len(special_kinds_asked(provider)) == 1


def test_a_failed_answer_check_means_no_rating(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    responses = [three_cards_response(), GOOD_ANSWER, LLMError("Ollama timed out"), NOTHING_SUITABLE]
    provider = FakeProvider(responses)

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert rating_requests(provider) == []
    assert suspect_requests(provider) == []
    assert [set_aside for _quote, set_aside in set_aside_by_quote(session_factory)] == [False, False]


def test_notes_of_which_everything_is_left_out_are_done(session_factory):
    source_id, provider = run_three_cards(session_factory, importance_answer("1", "1", "1"), NOTHING_SUITABLE)

    assert suspect_requests(provider) == []

    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")
    assert [set_aside for _quote, set_aside in set_aside_by_quote(session_factory)] == [True] * 3


def answer_the_card(card: Card) -> None:
    card.review_count = 1


def remove_the_card(card: Card) -> None:
    card.suspended = True


def changing_a_card(
    session_factory, change: Callable[[Card], None], request_prompt: str = IMPORTANCE_SYSTEM_PROMPT
) -> Callable[[FakeCall], None]:
    """For `before_answer`: the user does something with the first card while the LLM rates the cards, or
    works on another request.
    """

    def change_the_first_card() -> None:
        with session_factory() as db:
            change(db.scalars(select(Card).order_by(Card.id)).first())
            db.commit()

    return during(change_the_first_card, request_prompt)


@pytest.mark.parametrize("change", [answer_the_card, remove_the_card])
def test_a_card_answered_or_removed_during_the_rating_is_not_set_aside(session_factory, change):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    responses = [three_cards_response(), GOOD_ANSWER, GOOD_ANSWER, importance_answer("1", "1", "2")]
    provider = FakeProvider(
        [*responses, NO_OTHER_ANSWERS, NOTHING_SUITABLE],
        before_answer=changing_a_card(session_factory, change),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert [set_aside for _quote, set_aside in set_aside_by_quote(session_factory)] == [False, True, False]


def test_the_old_job_stops_when_the_notes_are_replaced_during_the_rating(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    responses = [*kept_card(notes_card("Things themselves do not touch the soul")), NOTHING_SUITABLE]
    responses[2] = importance_answer("1")
    provider = FakeProvider(
        responses,
        before_answer=replacing_the_notes(session_factory, source_id, IMPORTANCE_SYSTEM_PROMPT),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert len(provider.calls) == 3
    assert_new_notes_are_untouched(session_factory, source_id)


def test_special_cards_and_comparisons_are_not_rated(session_factory):
    add_source(session_factory, text=PLATO_NOTES, title="The Republic")
    source_id = SPECIAL_KINDS.index(Kind.SPOT_MISTAKE)
    with session_factory() as db:
        topic = make_topic(db)
        text = f"{STOIC_NOTES} Things themselves do not touch the soul."
        db.add(NoteSource(id=source_id, topic_id=topic.id, name="Pasted notes", text=text))
        db.commit()
    provider = FakeProvider(
        [
            *kept_card(notes_card("fortune cannot harm the sage")),
            spot_mistake_response(),
            comparison_response("virtue alone brings happiness", "virtue brings happiness"),
        ]
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert count_cards(session_factory) == 3
    (request,) = rating_requests(provider)
    assert "2. " not in request


# --- Typed cards to which another answer is right ---------------------------------------------------

OTHER_ANSWER = "Outside things stay outside."
WRONG = {"verdict": "wrong", "feedback": ""}
CORRECT = {"verdict": "correct", "feedback": ""}
NOT_POSSIBLE = {"possible": False}
REWRITE = rewrite_response(
    "What does the Stoic look at closely?", "Each impression.", "The Stoic examines each impression"
)
OLD_TEXTS = (
    "What does the notes passage say?",
    "Things themselves do not touch the soul",
    "Things themselves do not touch the soul",
)
NEW_TEXTS = (REWRITE["question"], REWRITE["answer"], REWRITE["source_quote"])


def typed_card_checked_with(*answers) -> list:
    """The answers of the LLM for one section with one typed card, whose other answers are `answers`, and no
    special card.
    """
    card = [cards_response("Things themselves do not touch the soul"), GOOD_ANSWER, importance_answer("2")]
    return [*card, *answers, NOTHING_SUITABLE]


SUSPECTED = other_answers_response(OTHER_ANSWER)
# What the card maker and the answer checker answer, here one model, until a card is rewritten or left out.
REWRITTEN = (SUSPECTED, WRONG, REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS)
UNFAIR = (SUSPECTED, WRONG, NOT_POSSIBLE)


def run_one_typed_card(session_factory, *answers) -> int:
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(typed_card_checked_with(*answers))
    run_generation(session_factory, lambda: provider, lambda: provider, source_id)
    assert provider.responses == []
    return source_id


def all_cards(session_factory) -> list[Card]:
    with session_factory() as db:
        return list(db.scalars(select(Card).order_by(Card.id)))


def texts(card: Card) -> tuple[str, str, str]:
    return card.question, card.answer, card.source_quote


def state(card: Card) -> tuple[bool, str]:
    return card.set_aside, card.other_answer


def suspect_requests(provider: FakeProvider) -> list[str]:
    """What the LLM was sent each time it was asked which questions have another right answer."""
    return [call.user for call in provider.calls if call.system == SUSPECT_SYSTEM_PROMPT]


def test_a_rewritten_card_keeps_its_id_schedule_and_place(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    before = []
    answers = [three_cards_response(), GOOD_ANSWER, GOOD_ANSWER, importance_answer("2", "2", "2")]
    checked = [other_answers_response(OTHER_ANSWER, None), WRONG, REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS]

    # Only the first time: the rewritten question is asked about too.
    def remember_the_cards(_card: Card) -> None:
        if not before:
            before.extend(all_cards(session_factory))

    provider = FakeProvider(
        [*answers, *checked, NOTHING_SUITABLE],
        before_answer=changing_a_card(session_factory, remember_the_cards, SUSPECT_SYSTEM_PROMPT),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    after = all_cards(session_factory)
    unchanged = ["id", "due", "fsrs_state", "created_at", "review_count", "kind"]
    for field in unchanged:
        assert [getattr(card, field) for card in after] == [getattr(card, field) for card in before]
    assert [texts(card) for card in after] == [texts(before[0]), NEW_TEXTS, texts(before[2])]
    assert [state(card) for card in after] == [(False, "")] * 3


def test_an_unfair_card_is_set_aside_with_its_other_answer_and_its_own_texts(session_factory):
    source_id = run_one_typed_card(session_factory, *UNFAIR)

    (card,) = all_cards(session_factory)
    assert state(card) == (True, OTHER_ANSWER)
    assert texts(card) == OLD_TEXTS
    # Notes of which every card is left out are done, not failed.
    source = load_source(session_factory, source_id)
    assert (source.status, source.error) == (SourceStatus.DONE, "")


def test_a_card_that_the_answer_checker_accepts_stays_as_it_is(session_factory):
    run_one_typed_card(session_factory, SUSPECTED, CORRECT)

    (card,) = all_cards(session_factory)
    assert (state(card), texts(card)) == ((False, ""), OLD_TEXTS)


def test_only_typed_cards_that_are_no_details_are_asked_about(session_factory):
    _source_id, provider = run_three_cards(
        session_factory, importance_answer("2", "1", "2"), NO_OTHER_ANSWERS, NOTHING_SUITABLE
    )

    (request,) = suspect_requests(provider)
    assert request.split("<cards>\n")[1] == (
        "1. What does the notes passage say? -> The Stoic examines each impression\n</cards>"
    )
    assert provider.responses == []


def test_a_section_without_typed_cards_is_not_asked_about(session_factory):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    cards = {"cards": [MULTIPLE_CHOICE_CARD]}
    provider = FakeProvider([cards, importance_answer("2"), NOTHING_SUITABLE])

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert suspect_requests(provider) == []
    assert len(provider.calls) == 3


@pytest.mark.parametrize(
    "answers",
    [
        [LLMError("Down")],
        [other_answers_response(None, OTHER_ANSWER)],
        [SUSPECTED, LLMError("Down")],
        [SUSPECTED, WRONG, LLMError("Down")],
        [SUSPECTED, WRONG, REWRITE, LLMError("Down")],
        [SUSPECTED, WRONG, REWRITE, GOOD_ANSWER, LLMError("Down")],
        [SUSPECTED, WRONG, REWRITE, GOOD_ANSWER, SUSPECTED, LLMError("Down")],
    ],
    ids=["suspect", "wrong numbers", "grade", "rewrite", "answer check", "suspect again", "grade again"],
)
def test_a_failed_check_keeps_the_card_and_goes_on_without_an_error(session_factory, answers):
    source_id = add_source(session_factory)
    second_section = [*kept_card(notes_card("Virtue is the only good")), NOTHING_SUITABLE]
    provider = FakeProvider([*typed_card_checked_with(*answers), *second_section])

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert provider.responses == []
    first, _second = all_cards(session_factory)
    assert (state(first), texts(first)) == ((False, ""), OLD_TEXTS)
    source = load_source(session_factory, source_id)
    assert (source.status, source.error, source.sections_done) == (SourceStatus.DONE, "", 2)


def test_a_card_rewritten_before_a_failure_stays_rewritten(session_factory):
    both_suspected = other_answers_response(OTHER_ANSWER, OTHER_ANSWER)
    first_rewritten = [both_suspected, WRONG, REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS]

    run_three_cards(
        session_factory,
        importance_answer("2", "2", "2"),
        *first_rewritten,
        LLMError("Down"),
        NOTHING_SUITABLE,
    )

    _multiple_choice, first, second = all_cards(session_factory)
    assert texts(first) == NEW_TEXTS
    assert (second.answer, state(second)) == ("The Stoic examines each impression", (False, ""))


def edit_the_question(card: Card) -> None:
    card.question = "My own question?"


def edit_the_answer(card: Card) -> None:
    card.answer = "My own answer."


@pytest.mark.parametrize("answers", [REWRITTEN, UNFAIR], ids=["to rewrite", "to leave out"])
@pytest.mark.parametrize("change", [answer_the_card, remove_the_card, edit_the_question, edit_the_answer])
def test_a_card_answered_removed_or_edited_during_the_check_is_left_alone(session_factory, change, answers):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    expected = Card(question=OLD_TEXTS[0], answer=OLD_TEXTS[1], source_quote=OLD_TEXTS[2])
    change(expected)
    provider = FakeProvider(
        typed_card_checked_with(*answers),
        before_answer=changing_a_card(session_factory, change, GRADING_SYSTEM_PROMPT),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    (card,) = all_cards(session_factory)
    assert (state(card), texts(card)) == ((False, ""), texts(expected))


def test_saving_the_edit_form_without_a_change_is_no_edit(session_factory):
    """A browser sends the lines of a text box with other line ends than the model wrote."""
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    answers = typed_card_checked_with(*UNFAIR)
    answers[0]["cards"][0]["question"] = "What does\nthe passage say?"

    def save_the_form(card: Card) -> None:
        card.question = card.question.replace("\n", "\r\n")

    provider = FakeProvider(
        answers, before_answer=changing_a_card(session_factory, save_the_form, GRADING_SYSTEM_PROMPT)
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    (card,) = all_cards(session_factory)
    assert state(card) == (True, OTHER_ANSWER)
    # The form was saved during the request.
    assert card.question == "What does\r\nthe passage say?"


@pytest.mark.parametrize("outcome", ["rewritten", "left out"])
def test_the_card_being_asked_is_not_touched_but_a_later_one_is(session_factory, outcome):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    per_card = [WRONG, REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS] if outcome == "rewritten" else UNFAIR[1:]
    answers = [three_cards_response(), GOOD_ANSWER, GOOD_ANSWER, importance_answer("2", "2", "2")]
    checked = [other_answers_response(OTHER_ANSWER, OTHER_ANSWER), *per_card, *per_card]

    def start_a_quiz(_card: Card) -> None:
        card_ids = [card.id for card in all_cards(session_factory)][1:]
        with session_factory() as db:
            # A rewritten question is asked about too, so this runs more than once.
            db.merge(DailyQuiz(day=quiz_day_of(utc_now()), card_ids=card_ids, cards_done=0))
            db.commit()

    provider = FakeProvider(
        [*answers, *checked, NOTHING_SUITABLE],
        before_answer=changing_a_card(session_factory, start_a_quiz, SUSPECT_SYSTEM_PROMPT),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    assert provider.responses == []
    _multiple_choice, asked_now, later = all_cards(session_factory)
    assert (state(asked_now), asked_now.answer) == ((False, ""), "Things themselves do not touch the soul")
    if outcome == "rewritten":
        assert texts(later) == NEW_TEXTS
    else:
        assert state(later) == (True, OTHER_ANSWER)
    with session_factory() as db:
        assert db.scalars(select(DailyQuiz)).one().cards_done == 0


@pytest.mark.parametrize(
    ("replaced_during", "answers"),
    [
        (GRADING_SYSTEM_PROMPT, (SUSPECTED, CORRECT)),
        (GRADING_SYSTEM_PROMPT, UNFAIR),
        (REWRITE_SYSTEM_PROMPT, UNFAIR),
    ],
    ids=["fair", "during the grade", "during the rewrite"],
)
def test_the_old_job_stops_when_the_notes_are_replaced_during_the_check(
    session_factory, replaced_during, answers
):
    source_id = add_source(session_factory, text=FIRST_PARAGRAPH)
    provider = FakeProvider(
        typed_card_checked_with(*answers),
        before_answer=replacing_the_notes(session_factory, source_id, replaced_during),
    )

    run_generation(session_factory, lambda: provider, lambda: provider, source_id)

    # No special card is asked for any more.
    assert provider.responses == [NOTHING_SUITABLE]
    assert_new_notes_are_untouched(session_factory, source_id)


def test_the_mock_leaves_one_question_out_of_the_sample_and_keeps_a_typed_one(session_factory):
    notes = (SAMPLES_DIR / "meditations.md").read_text(encoding="utf-8")
    source_id = add_source(session_factory, text=notes)

    run_generation(session_factory, MockProvider, MockProvider, source_id)

    cards = all_cards(session_factory)
    other_answers = [card.other_answer for card in cards if card.set_aside]
    assert sorted(other_answers) == ["", "", "Mock answer (no LLM): for another reason."]
    assert [card.answer for card in cards if card.kind == Kind.FREE_TEXT and card.is_active]
