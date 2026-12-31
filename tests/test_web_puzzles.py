"""Order events, match pairs, timeline, sort into groups and spot the mistake, from the question to the saved
review.
"""

import re

import pytest

from quiz.models import Card, Rating
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import shuffled_order
from tests.factories import CONTENT_EXAMPLES, make_card, make_example_card, make_source, make_topic
from tests.progress_page import visible_text
from tests.quiz_page import QuizPage, start_quiz

EVENTS = [event["text"] for event in CONTENT_EXAMPLES[Kind.ORDER_EVENTS]["events"]]
PAIRS = {pair["left"]: pair["right"] for pair in CONTENT_EXAMPLES[Kind.MATCH_PAIRS]["pairs"]}
STATEMENTS = CONTENT_EXAMPLES[Kind.SORT_GROUPS]["statements"]
GROUPS = CONTENT_EXAMPLES[Kind.SORT_GROUPS]["groups"]


@pytest.fixture
def start_with(client, web_db):
    """Start a quiz that begins with a card of the given kind. A second card follows it."""

    def start(kind: str) -> QuizPage:
        make_example_card(web_db, kind)
        make_example_card(web_db, Kind.MULTIPLE_CHOICE)
        web_db.commit()
        return start_quiz(client)

    return start


def first_card(web_db) -> Card:
    web_db.expire_all()
    return web_db.query(Card).order_by(Card.id).first()


# --- Order events ---------------------------------------------------------------------------------


def place_events(page: QuizPage, *events: str) -> QuizPage:
    for event in events:
        page = page.tap(event)
    return page


def test_order_right_the_first_time(start_with, saved_reviews):
    page = start_with(Kind.ORDER_EVENTS)
    assert "Check" not in page.labels

    page = place_events(page, *EVENTS)
    assert "Check" in page.labels
    assert saved_reviews() == []

    page = page.tap("Check")
    assert "✓ Right the first time!" in page.text
    assert "This card comes back in 2 days." in page.text
    for event in CONTENT_EXAMPLES[Kind.ORDER_EVENTS]["events"]:
        assert event["quote"] in page.text
    (review,) = saved_reviews()
    assert review.rating == Rating.GOOD
    assert review.answer_text == f"1. {EVENTS[0]}\n2. {EVENTS[1]}\n3. {EVENTS[2]}"
    assert "Card 2 of 2" in page.tap("Next").text


def test_order_events_are_not_shown_in_the_right_order(start_with, web_db):
    page = start_with(Kind.ORDER_EVENTS)

    shown_events = [label for label in page.labels if label in EVENTS]

    order = shuffled_order(3, f"{first_card(web_db).id}-0")
    assert shown_events == [EVENTS[index] for index in order]
    assert shown_events != EVENTS


def test_order_a_placed_event_can_be_taken_out(start_with):
    page = place_events(start_with(Kind.ORDER_EVENTS), EVENTS[1], EVENTS[0])
    assert "Tap the next event below" in page.text

    page = page.tap(EVENTS[1])

    # The first place is empty again and is the next one to fill.
    page = page.tap(EVENTS[2])
    page = page.tap(EVENTS[1]).tap("Check")
    assert "Not quite: 0 of 3 right." in page.text


def test_order_right_on_the_retry(start_with, saved_reviews):
    page = place_events(start_with(Kind.ORDER_EVENTS), EVENTS[0], EVENTS[2], EVENTS[1]).tap("Check")

    assert "Not quite: 1 of 3 right. This is your second and last try. Do the others again." in page.text
    assert f"{EVENTS[0]} ✓ Right" in page.text
    assert EVENTS[0] not in page.labels  # locked
    assert saved_reviews() == []

    page = place_events(page, EVENTS[1], EVENTS[2]).tap("Check")

    assert "✓ Right on the second try" in page.text
    assert "This card comes back tomorrow." in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.HARD]


def test_order_wrong_on_the_retry(start_with, saved_reviews):
    page = place_events(start_with(Kind.ORDER_EVENTS), EVENTS[0], EVENTS[2], EVENTS[1]).tap("Check")
    page = place_events(page, EVENTS[2], EVENTS[1]).tap("Check")

    assert "✗ Not quite" in page.text
    assert "This card comes back tomorrow." in page.text
    assert f"2. {EVENTS[1]} ✗ You chose: {EVENTS[2]}" in page.text
    assert f"1. {EVENTS[0]} ✓ Right" in page.text
    assert page.html.count("solved-item-wrong") == 2
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


# --- Match pairs ----------------------------------------------------------------------------------


def test_match_right_the_first_time(start_with, saved_reviews):
    page = start_with(Kind.MATCH_PAIRS)
    assert "Zeno ↓ Choose its match below" in page.text
    assert "Seneca No match yet" in page.text

    for right in PAIRS.values():
        page = page.tap(right)
    page = page.tap("Check")

    assert "✓ Right the first time!" in page.text
    assert "Seneca → Taught Nero ✓ Right Seneca was the teacher of Nero." in page.text
    (review,) = saved_reviews()
    assert review.rating == Rating.GOOD
    assert "Zeno → Founded the Stoa" in review.answer_text


def test_match_another_item_can_be_made_active(start_with):
    page = start_with(Kind.MATCH_PAIRS).tap("Epictetus")
    assert "Epictetus ↓ Choose its match below" in page.text
    assert "Matches for Epictetus" in page.text

    page = page.tap("Was a slave")

    assert "Epictetus → Was a slave" in page.text
    assert "Zeno ↓ Choose its match below" in page.text


def test_match_tapping_a_matched_item_takes_its_match_out(start_with):
    page = start_with(Kind.MATCH_PAIRS).tap("Taught Nero").tap("Founded the Stoa")

    page = page.tap("Zeno")

    assert "Zeno ↓ Choose its match below" in page.text
    assert "Taught Nero" in page.labels


def test_match_retry_right_and_locked(start_with, saved_reviews):
    page = start_with(Kind.MATCH_PAIRS)
    page = page.tap("Founded the Stoa").tap("Was a slave").tap("Taught Nero").tap("Check")

    assert "Not quite: 1 of 3 right." in page.text
    assert "Zeno → Founded the Stoa ✓ Right" in page.text
    assert not any(label.startswith("Zeno") for label in page.labels)
    assert "Seneca ↓ Choose its match below" in page.text

    page = page.tap("Taught Nero").tap("Was a slave").tap("Check")

    assert "✓ Right on the second try" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.HARD]


def test_match_wrong_on_the_retry(start_with, saved_reviews):
    page = start_with(Kind.MATCH_PAIRS)
    page = page.tap("Founded the Stoa").tap("Was a slave").tap("Taught Nero").tap("Check")
    page = page.tap("Was a slave").tap("Taught Nero").tap("Check")

    assert "Seneca → Taught Nero ✗ You chose: Was a slave" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


# --- Sort into groups -----------------------------------------------------------------------------


def sort_statements(page: QuizPage, groups_by_statement: dict[int, str]) -> QuizPage:
    """Tap a group for each statement, given by its index in the content."""
    for statement_index, group in groups_by_statement.items():
        page = page.tap(f"○ {group}", value=f"{statement_index}:{GROUPS.index(group)}")
    return page


RIGHT_GROUPS = {index: statement["group"] for index, statement in enumerate(STATEMENTS)}
FIRST_TWO_SWAPPED = RIGHT_GROUPS | {0: "Epicureans", 1: "Stoics"}


def test_sort_right_the_first_time(start_with, saved_reviews):
    page = start_with(Kind.SORT_GROUPS)
    assert "Check" not in page.labels

    page = sort_statements(page, RIGHT_GROUPS)
    assert "● Stoics" in page.labels  # the choice is visible without colour

    page = page.tap("Check")
    assert "Live unnoticed → Epicureans ✓ Right" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.GOOD]


def test_sort_shuffles_the_statements(start_with):
    page = start_with(Kind.SORT_GROUPS)

    texts = [statement["text"] for statement in STATEMENTS]
    shown_order = sorted(texts, key=page.text.index)

    assert shown_order != texts


def test_sort_a_choice_can_be_changed_and_undone(start_with):
    page = start_with(Kind.SORT_GROUPS)
    page = page.tap("○ Stoics", value="0:0")
    page = page.tap("○ Epicureans", value="0:1")
    assert page.labels.count("● Epicureans") == 1
    assert "● Stoics" not in page.labels

    page = page.tap("● Epicureans")

    assert "● Epicureans" not in page.labels


def test_sort_retry_right(start_with, saved_reviews):
    page = sort_statements(start_with(Kind.SORT_GROUPS), FIRST_TWO_SWAPPED).tap("Check")

    assert "Not quite: 2 of 4 right." in page.text
    assert page.text.count("✓ Right") == 2

    page = sort_statements(page, {0: "Stoics", 1: "Epicureans"}).tap("Check")

    assert "✓ Right on the second try" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.HARD]


def test_sort_wrong_on_the_retry(start_with, saved_reviews):
    page = sort_statements(start_with(Kind.SORT_GROUPS), FIRST_TWO_SWAPPED).tap("Check")
    page = sort_statements(page, {0: "Epicureans", 1: "Epicureans"}).tap("Check")

    assert "Virtue is the only good → Stoics ✗ You chose: Epicureans" in page.text
    assert "Pleasure is the goal → Epicureans ✓ Right on the second try" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


# --- Impossible placements ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        (Kind.ORDER_EVENTS, {"placements": [-1, -1], "move": "0:0"}),  # too few places
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1, -1], "move": "0:0"}),
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, 3], "move": "0:0"}),  # no such event
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -2], "move": "0:0"}),
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, "x"], "move": "0:0"}),
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1], "move": "3:0"}),  # no such place
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1], "move": "0:3"}),
        (Kind.ORDER_EVENTS, {"placements": [0, -1, -1], "move": "1:0"}),  # used twice
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1], "move": "0"}),
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1], "move": "-1:0"}),
        (Kind.ORDER_EVENTS, {"placements": [-1, -1, -1]}),
        (Kind.ORDER_EVENTS, {"move": "0:0"}),
        (Kind.MATCH_PAIRS, {"placements": [1, -1, -1], "move": "1:1"}),
        (Kind.SORT_GROUPS, {"placements": [-1, -1, -1, -1], "move": "0:2"}),  # no such group
        # A place that was right on the first try can't be changed on the retry.
        (Kind.ORDER_EVENTS, {"placements": [0, -1, -1], "first_try": [0, 2, 1], "move": "0:-1"}),
    ],
)
def test_impossible_moves_are_refused(client, web_db, start_with, saved_reviews, kind, fields):
    start_with(kind)

    response = client.post("/quiz/place", data={"card_id": first_card(web_db).id, **fields})

    assert response.status_code == 422
    assert saved_reviews() == []


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        (Kind.ORDER_EVENTS, {"placements": [0, 1, -1]}),  # not complete
        (Kind.ORDER_EVENTS, {"placements": [0, 1, 1]}),
        (Kind.ORDER_EVENTS, {"placements": [0, 1, 9]}),
        (Kind.ORDER_EVENTS, {"placements": [0, 1]}),
        (Kind.ORDER_EVENTS, {}),
        (Kind.SORT_GROUPS, {"placements": [0, 1, 0, 2]}),
        # A first try that can't have been one: right, incomplete, or not matching what is locked.
        (Kind.ORDER_EVENTS, {"placements": [0, 1, 2], "first_try": [0, 1, 2]}),
        (Kind.ORDER_EVENTS, {"placements": [0, 1, 2], "first_try": [0, 2]}),
        (Kind.ORDER_EVENTS, {"placements": [0, 1, 2], "first_try": [0, 2, -1]}),
        (Kind.ORDER_EVENTS, {"placements": [1, 0, 2], "first_try": [0, 2, 1]}),
    ],
)
def test_impossible_answers_are_refused(client, web_db, start_with, saved_reviews, kind, fields):
    start_with(kind)

    response = client.post("/quiz/check", data={"card_id": first_card(web_db).id, **fields})

    assert response.status_code == 422
    assert saved_reviews() == []


def test_a_puzzle_that_was_already_answered_is_ignored(start_with, saved_reviews):
    """The back button can bring an old page back. Nothing on it can add a second review."""
    old_page = place_events(start_with(Kind.ORDER_EVENTS), *EVENTS)
    old_page.tap("Check")

    after_second_check = old_page.tap("Check")
    after_move = old_page.tap(EVENTS[0])

    assert "Card 2 of 2" in after_second_check.text
    assert "Card 2 of 2" in after_move.text
    assert len(saved_reviews()) == 1


# --- Spot the mistake -----------------------------------------------------------------------------

# The passage as shown: "Things themselves do not touch our body in any way."
WRONG_WORD, RIGHT_WORD, OTHER_RIGHT_WORD = "body", "touch", "Things"


def test_spot_shows_the_passage_with_the_mistake(start_with):
    page = start_with(Kind.SPOT_MISTAKE)

    assert "Things themselves do not touch our body in any way." in page.text
    assert "the soul" not in page.text
    assert page.labels[:7] == ["Things", "themselves", "do", "not", "touch", "our", "body"]


def test_spot_right_the_first_time(start_with, saved_reviews):
    page = start_with(Kind.SPOT_MISTAKE).tap(WRONG_WORD)

    assert "✓ Right the first time!" in page.text
    assert "“our body” should be “the soul”" in page.text
    assert "<mark>the soul</mark>" in page.html
    assert "Things themselves do not touch the soul in any way." in page.text
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.GOOD, "body")


def test_spot_right_on_the_retry(start_with, saved_reviews):
    page = start_with(Kind.SPOT_MISTAKE).tap(RIGHT_WORD)

    assert "“touch” is not the mistake. This is your second and last try." in page.text
    assert "✗ touch" in page.text
    assert RIGHT_WORD not in page.labels
    assert saved_reviews() == []

    page = page.tap(WRONG_WORD)

    assert "✓ Right on the second try" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.HARD]


def test_spot_wrong_on_the_retry(start_with, saved_reviews):
    page = start_with(Kind.SPOT_MISTAKE).tap(RIGHT_WORD).tap(OTHER_RIGHT_WORD)

    assert "✗ Not quite" in page.text
    assert "You tapped “Things”." in page.text
    assert "“our body” should be “the soul”" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


def test_spot_names_a_word_without_the_punctuation_around_it(client, web_db, saved_reviews):
    content = {
        "passage": "“Things” do not touch the soul, our judgements do.",
        "original_phrase": "judgements",
        "wrong_phrase": "neighbours",
    }
    make_card(web_db, make_source(web_db, make_topic(web_db)), Kind.SPOT_MISTAKE, content=content)
    web_db.commit()

    page = start_quiz(client)
    assert "soul," in page.labels  # the passage itself reads as in the notes
    page = page.tap("“Things”")
    assert "“Things” is not the mistake." in page.text
    assert "““Things”” is not" not in page.text
    page = page.tap("soul,")

    assert "You tapped “soul”." in page.text
    assert saved_reviews()[0].answer_text == "soul"


@pytest.mark.parametrize(
    "fields",
    [
        {"word": 10},  # the passage has ten words
        {"word": -1},
        {"word": "touch"},
        {},
        {"word": 6, "first_tap": 10},
        {"word": 6, "first_tap": -1},
        {"word": 6, "first_tap": 5},  # was right, so there was no retry
        {"word": 4, "first_tap": 4},
    ],
)
def test_impossible_taps_are_refused(client, web_db, start_with, saved_reviews, fields):
    start_with(Kind.SPOT_MISTAKE)

    response = client.post("/quiz/spot", data={"card_id": first_card(web_db).id, **fields})

    assert response.status_code == 422
    assert saved_reviews() == []


def test_spot_a_double_tap_saves_one_review(start_with, saved_reviews):
    page = start_with(Kind.SPOT_MISTAKE)

    page.tap(WRONG_WORD)
    second_page = page.tap(WRONG_WORD)

    assert "Card 2 of 2" in second_page.text
    assert len(saved_reviews()) == 1


# --- Timeline -------------------------------------------------------------------------------------

THINGS = CONTENT_EXAMPLES[Kind.TIMELINE_ORDER]["things"]
NAMES = [thing["name"] for thing in THINGS]
WHENS = [thing["when"] for thing in THINGS]


def timeline_answer(*names: str) -> str:
    return "\n".join(f"{when} → {name}" for when, name in zip(WHENS, names, strict=True))


def test_timeline_right_the_first_time(start_with, saved_reviews):
    page = start_with(Kind.TIMELINE_ORDER)
    assert "Tap a time, then who or what belongs to it." in page.text
    assert "Choose who or what below" in page.text
    assert "Nothing yet" in page.text
    assert f"Who or what: {WHENS[0]}" in page.text

    page = place_events(page, *NAMES)
    page = page.tap("Check")

    assert "✓ Right the first time!" in page.text
    for thing in THINGS:
        assert thing["quote"] in page.text
    (review,) = saved_reviews()
    assert review.rating == Rating.GOOD
    assert review.answer_text == timeline_answer(*NAMES)


def test_timeline_names_are_not_shown_in_the_order_of_the_times(start_with, web_db):
    page = start_with(Kind.TIMELINE_ORDER)

    shown_names = [label for label in page.labels if label in NAMES]

    order = shuffled_order(3, f"{first_card(web_db).id}-0")
    assert shown_names == [NAMES[index] for index in order]
    assert shown_names != NAMES


@pytest.mark.parametrize(
    "second_try, rating",
    [((NAMES[1], NAMES[2]), Rating.HARD), ((NAMES[2], NAMES[1]), Rating.AGAIN)],
    ids=["right on the retry", "wrong again"],
)
def test_timeline_has_one_retry(start_with, saved_reviews, second_try, rating):
    page = place_events(start_with(Kind.TIMELINE_ORDER), NAMES[0], NAMES[2], NAMES[1])

    page = page.tap("Check")
    assert "✓ Right" in page.text
    assert saved_reviews() == []
    page = place_events(page, *second_try).tap("Check")

    (review,) = saved_reviews()
    assert review.rating == rating
    assert review.answer_text == timeline_answer(NAMES[0], *second_try)


def test_timeline_an_emptied_time_is_the_next_to_fill(start_with):
    page = place_events(start_with(Kind.TIMELINE_ORDER), NAMES[0], NAMES[1])

    page = page.tap(f"{WHENS[0]} → {NAMES[0]} ×")

    assert f"Who or what: {WHENS[0]}" in page.text


def test_the_history_shows_the_given_answer_to_a_timeline_question(start_with, client):
    place_events(start_with(Kind.TIMELINE_ORDER), *NAMES).tap("Check")

    (day,) = set(re.findall(r'href="(/history/[0-9-]+)"', client.get("/history").text))
    history = visible_text(client.get(day).text)

    assert " ".join(timeline_answer(*NAMES).splitlines()) in history
