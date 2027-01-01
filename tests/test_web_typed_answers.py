"""Free text, compare across topics, who am I and defend a view, from the question to the saved review."""

import pytest

from quiz.llm.base import LLMError
from quiz.models import Card, Rating
from quiz.question_types.kinds import Kind
from tests.factories import CONTENT_EXAMPLES, make_card, make_example_card, make_source, make_topic
from tests.quiz_page import QuizPage, start_quiz

RATE_YOURSELF = (
    "Couldn't reach the model that checks your answers, so rate yourself this time. "
    "The Settings page shows which model that is."
)
LLM_FAILURE = LLMError("Ollama is not running")
WHO_AM_I_CLUES = CONTENT_EXAMPLES[Kind.WHO_AM_I]["clues"]


@pytest.fixture
def start_with(client, web_db):
    """Start a quiz with one card of the given kind."""

    def start(kind: str) -> QuizPage:
        make_example_card(web_db, kind)
        web_db.commit()
        return start_quiz(client)

    return start


def suggested_rating(page: QuizPage) -> str | None:
    """The rating that is selected before the user touches anything."""
    assert len(page.chosen) <= 1
    return page.chosen[0] if page.chosen else None


# --- Free text ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("verdict", "shown_verdict", "suggestion"),
    [
        ("correct", "✓ Correct", "Well"),
        ("partial", "~ Partly right", "Partly"),
        ("wrong", "✗ Not quite", "Not at all"),
    ],
)
def test_free_text_is_graded_and_the_rating_suggested(
    start_with, saved_reviews, fake_provider, verdict, shown_verdict, suggestion
):
    page = start_with(Kind.FREE_TEXT)
    fake_provider.queue({"verdict": verdict, "feedback": "You named judgements."})

    page = page.tap("Check my answer", answer_text="Judgements")

    assert shown_verdict in page.text
    assert "You named judgements." in page.text
    assert "Your answer Judgements" in page.text
    assert "Answer From our own judgements." in page.text
    assert suggested_rating(page) == suggestion
    assert f"Suggested: {suggestion}." in page.text
    assert saved_reviews() == []

    page = page.rate("Perfectly")  # overrides the suggestion
    assert "Today's quiz is done." in page.text
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.EASY, "Judgements")


def test_free_text_falls_back_to_self_rating_when_the_llm_fails(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.FREE_TEXT)
    fake_provider.queue(LLM_FAILURE)

    page = page.tap("Check my answer", answer_text="Judgements")

    assert RATE_YOURSELF in page.text
    assert "Your answer Judgements" in page.text
    assert "Answer From our own judgements." in page.text
    assert suggested_rating(page) is None

    page.rate("Well")
    assert [review.rating for review in saved_reviews()] == [Rating.GOOD]


@pytest.mark.parametrize("kind", [Kind.FREE_TEXT, Kind.COMPARE_TOPICS])
def test_a_blank_typed_answer_is_asked_for_again(start_with, saved_reviews, fake_provider, kind):
    page = start_with(kind).tap("Check my answer", answer_text=" \n ")

    assert "Type your answer first, or tap “I don't know”." in page.text
    assert "Answer From our own judgements." not in page.text
    assert fake_provider.calls == []
    assert saved_reviews() == []

    fake_provider.queue({"verdict": "correct", "feedback": "Well seen."})
    assert "✓ Correct" in page.tap("Check my answer", answer_text="Judgements").text


def test_next_without_a_rating_asks_for_one_and_keeps_the_answer(start_with, saved_reviews, fake_provider):
    fake_provider.queue(LLM_FAILURE)
    answer_page = start_with(Kind.FREE_TEXT).tap("Check my answer", answer_text="Judgements")

    reply = answer_page.tap("Next")

    assert reply.text == "Choose how well you knew it first."
    # Only the place for this message is replaced, so the answer on the page stays.
    assert reply.headers["HX-Retarget"] == "#rating-notice"
    assert reply.headers["HX-Reswap"] == "innerHTML"
    assert 'id="rating-notice"' in answer_page.html
    assert saved_reviews() == []

    answer_page.rate("Well")
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.GOOD, "Judgements")


@pytest.mark.parametrize("kind", [Kind.FREE_TEXT, Kind.COMPARE_TOPICS])
def test_i_dont_know_never_asks_the_llm(start_with, saved_reviews, fake_provider, kind):
    page = start_with(kind).tap("I don't know", answer_text="Half an idea")

    assert fake_provider.calls == []
    assert "Your answer Half an idea" in page.text
    assert "Answer From our own judgements." in page.text
    assert suggested_rating(page) == "Not at all"

    page.rate("Not at all")
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.AGAIN, "Half an idea")


def test_html_in_a_typed_answer_is_shown_as_text(start_with):
    page = start_with(Kind.FREE_TEXT).tap("I don't know", answer_text="<b>bold</b>")

    assert "<b>bold</b>" not in page.html
    assert "<b>bold</b>" in page.text


# --- Compare across topics -------------------------------------------------------------------------


def test_compare_names_both_topics_and_grades_with_both_quotes(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.COMPARE_TOPICS)
    assert "Meditations and The Republic" in page.text
    fake_provider.queue({"verdict": "correct", "feedback": "Well seen."})

    page = page.tap("Check my answer", answer_text="Both say that happiness comes from within.")

    question_to_llm = fake_provider.calls[0].user
    assert "Meditations: our disturbance comes only from our own judgements" in question_to_llm
    assert "The Republic: the just man is happy even on the rack" in question_to_llm
    assert "✓ Correct" in page.text
    assert "our disturbance comes only from our own judgements From your notes on Meditations" in page.text
    assert "the just man is happy even on the rack From your notes on The Republic" in page.text
    assert suggested_rating(page) == "Well"

    page.rate("Well")
    assert [review.rating for review in saved_reviews()] == [Rating.GOOD]


def test_compare_falls_back_to_self_rating_when_the_llm_fails(start_with, fake_provider):
    page = start_with(Kind.COMPARE_TOPICS)
    fake_provider.queue(LLM_FAILURE)

    page = page.tap("Check my answer", answer_text="Both are about happiness.")

    assert RATE_YOURSELF in page.text
    assert "Your answer Both are about happiness." in page.text
    assert suggested_rating(page) is None


# --- Who or what am I -----------------------------------------------------------------------------


def test_who_am_i_right_on_the_first_clue_is_easy(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.WHO_AM_I)
    assert "Clue 1 of 3" in page.text
    assert "I wrote only for myself." in page.text
    assert "I ruled an empire." not in page.text

    page = page.tap("Guess", guess="  marcus aurelius! ")

    assert fake_provider.calls == []  # the same name, so nobody has to be asked
    assert "✓ Right, with 1 of 3 clues!" in page.text
    assert "Answer Marcus Aurelius" in page.text
    assert suggested_rating(page) == "Perfectly"

    page.rate("Well")
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.GOOD, "marcus aurelius!")


def test_who_am_i_a_wrong_guess_gives_the_next_clue(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.WHO_AM_I)
    fake_provider.queue({"same": False})
    fake_provider.queue({"same": True})

    page = page.tap("Guess", guess="Montaigne")
    assert "Not “Montaigne”. Here is the next clue." in page.text
    assert "Clue 2 of 3" in page.text
    assert "I ruled an empire." in page.text
    assert saved_reviews() == []

    page = page.tap("Guess", guess="Emperor Marcus")
    assert "✓ Right, with 2 of 3 clues!" in page.text
    assert suggested_rating(page) == "Well"


def test_who_am_i_right_on_the_last_clue_is_hard(start_with):
    page = start_with(Kind.WHO_AM_I).tap("Next clue").tap("Next clue")
    assert "Clue 3 of 3" in page.text
    assert "Next clue" not in page.labels

    page = page.tap("Guess", guess="Marcus Aurelius")

    assert suggested_rating(page) == "Partly"


def test_who_am_i_a_wrong_guess_on_the_last_clue_ends_the_card(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.WHO_AM_I).tap("Next clue").tap("Next clue")
    fake_provider.queue({"same": False})

    page = page.tap("Guess", guess="Nero")

    assert "✗ Not quite." in page.text
    assert "Your guess Nero" in page.text
    assert "Answer Marcus Aurelius" in page.text
    assert suggested_rating(page) == "Not at all"

    page.rate("Not at all")
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


def test_who_am_i_shows_no_quote_while_guessing(start_with, fake_provider):
    fake_provider.queue({"same": False})
    first_clue = start_with(Kind.WHO_AM_I)
    second_clue = first_clue.tap("Guess", guess="Montaigne")
    blank_guess = second_clue.tap("Guess", guess="  ")
    last_clue = blank_guess.tap("Next clue")
    assert "Clue 3 of 3" in last_clue.text

    for page in [first_clue, second_clue, blank_guess, last_clue]:
        assert [clue for clue in WHO_AM_I_CLUES if clue["quote"] in page.html] == []


def test_who_am_i_shows_each_clue_with_its_quote_at_the_end(start_with):
    page = start_with(Kind.WHO_AM_I).tap("Guess", guess="Marcus Aurelius")

    for clue in WHO_AM_I_CLUES:
        assert f"{clue['text']} {clue['quote']}" in page.text
        assert page.text.count(clue["quote"]) == 1


@pytest.mark.parametrize("extra_clues", [0, 1, 2])
def test_who_am_i_i_dont_know_on_every_clue(start_with, saved_reviews, fake_provider, extra_clues):
    page = start_with(Kind.WHO_AM_I)
    for _ in range(extra_clues):
        page = page.tap("Next clue")

    page = page.tap("I don't know", guess=" Nero? ")

    assert fake_provider.calls == []
    assert "Your guess Nero?" in page.text
    assert "Answer Marcus Aurelius" in page.text
    assert suggested_rating(page) == "Not at all"

    page.rate("Not at all")
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.AGAIN, "Nero?")


def test_who_am_i_does_not_give_the_topic_away(start_with, fake_provider):
    """A topic about Marcus Aurelius would make every clue easy."""
    page = start_with(Kind.WHO_AM_I)
    assert "Meditations" not in page.html
    fake_provider.queue({"same": False})

    page = page.tap("Guess", guess="Nero")
    assert "Clue 2 of 3" in page.text
    assert "Meditations" not in page.html

    page = page.tap("I don't know")
    assert "Meditations" in page.text


def test_who_am_i_falls_back_to_self_rating_when_the_llm_fails(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.WHO_AM_I)
    fake_provider.queue(LLM_FAILURE)

    page = page.tap("Guess", guess="The philosopher king")

    assert RATE_YOURSELF in page.text
    assert "Your guess The philosopher king" in page.text
    assert "Answer Marcus Aurelius" in page.text
    assert suggested_rating(page) is None
    assert saved_reviews() == []


def test_who_am_i_a_blank_guess_costs_no_clue(start_with, fake_provider):
    page = start_with(Kind.WHO_AM_I).tap("Guess", guess="  ")

    assert "Type a guess first." in page.text
    assert "Clue 1 of 3" in page.text
    assert fake_provider.calls == []


@pytest.mark.parametrize(
    ("url", "fields"),
    [
        ("/quiz/guess", {"clues_shown": 0, "guess": "Marcus Aurelius"}),
        ("/quiz/guess", {"clues_shown": 4, "guess": "Marcus Aurelius"}),
        ("/quiz/guess", {"clues_shown": "many", "guess": "Marcus Aurelius"}),
        ("/quiz/guess", {"guess": "Marcus Aurelius"}),
        ("/quiz/next-clue", {"clues_shown": 0}),
        ("/quiz/next-clue", {"clues_shown": 3}),  # the last clue has no next one
        ("/quiz/next-clue", {}),
    ],
)
def test_impossible_clue_numbers_are_refused(client, web_db, start_with, fake_provider, url, fields):
    start_with(Kind.WHO_AM_I)
    card_id = web_db.query(Card).one().id

    response = client.post(url, data={"card_id": card_id, **fields})

    assert response.status_code == 422
    assert fake_provider.calls == []


# --- Defend a view --------------------------------------------------------------------------------

ARGUMENT = "Only my own judgement can hurt me.\nInsults are just sounds."
OBJECTION = "But you flinch when you are hit."
REPLY = "Pain is not harm to who I am."


def test_defend_view_in_two_rounds(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.DEFEND_VIEW)
    assert "Nobody else can harm you." in page.text
    assert "Step 1 of 2" in page.text
    fake_provider.queue({"objection": OBJECTION})
    fake_provider.queue({"verdict": "partial", "feedback": "You could say more about judgement."})

    page = page.tap("Make my case", argument=ARGUMENT)
    assert "Step 2 of 2" in page.text
    assert "Your case Only my own judgement can hurt me. Insults are just sounds." in page.text
    assert f"Objection {OBJECTION}" in page.text
    assert saved_reviews() == []

    page = page.tap("Send my reply", reply=REPLY)
    for said in ["Only my own judgement can hurt me.", OBJECTION, REPLY]:
        assert said in fake_provider.calls[1].user
        assert said in page.text
    assert "~ Partly right" in page.text
    assert "You could say more about judgement." in page.text
    assert suggested_rating(page) == "Partly"

    page.rate("Partly")
    (review,) = saved_reviews()
    assert review.rating == Rating.HARD
    assert review.answer_text == f"My case: {ARGUMENT}\n\nObjection: {OBJECTION}\n\nMy reply: {REPLY}"


def test_defend_view_llm_fails_in_round_one(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.DEFEND_VIEW)
    fake_provider.queue(LLM_FAILURE)

    page = page.tap("Make my case", argument=ARGUMENT)

    assert RATE_YOURSELF in page.text
    assert "Only my own judgement can hurt me." in page.text
    assert "Answer From our own judgements." in page.text
    assert suggested_rating(page) is None

    page.rate("Well")
    assert saved_reviews()[0].answer_text == f"My case: {ARGUMENT}"


def test_defend_view_llm_fails_in_round_two(start_with, fake_provider):
    page = start_with(Kind.DEFEND_VIEW)
    fake_provider.queue({"objection": OBJECTION})
    fake_provider.queue(LLM_FAILURE)

    page = page.tap("Make my case", argument=ARGUMENT).tap("Send my reply", reply=REPLY)

    assert RATE_YOURSELF in page.text
    for said in ["Only my own judgement can hurt me.", OBJECTION, REPLY]:
        assert said in page.text
    assert suggested_rating(page) is None


def test_defend_view_i_dont_know_in_round_one(start_with, fake_provider):
    page = start_with(Kind.DEFEND_VIEW).tap("I don't know", argument="")

    assert fake_provider.calls == []
    assert "Your case" not in page.text
    assert "Answer From our own judgements." in page.text
    assert suggested_rating(page) == "Not at all"


def test_defend_view_i_dont_know_in_round_two(start_with, fake_provider):
    page = start_with(Kind.DEFEND_VIEW)
    fake_provider.queue({"objection": OBJECTION})

    page = page.tap("Make my case", argument=ARGUMENT).tap("I don't know", reply="Well...")

    assert len(fake_provider.calls) == 1
    for said in ["Only my own judgement can hurt me.", OBJECTION, "Well..."]:
        assert said in page.text
    assert suggested_rating(page) == "Not at all"


def test_defend_view_blank_texts_are_asked_for_again(start_with, fake_provider):
    page = start_with(Kind.DEFEND_VIEW).tap("Make my case", argument=" ")
    assert "Write down your case first" in page.text
    assert "Step 1 of 2" in page.text
    assert fake_provider.calls == []

    fake_provider.queue({"objection": OBJECTION})
    page = page.tap("Make my case", argument=ARGUMENT).tap("Send my reply", reply=" ")
    assert "Write down your reply first" in page.text
    assert "Step 2 of 2" in page.text
    assert OBJECTION in page.text
    assert len(fake_provider.calls) == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"reply": REPLY},
        {"argument": ARGUMENT, "reply": REPLY},
        {"objection": OBJECTION, "reply": REPLY},
    ],
)
def test_defend_view_round_two_needs_round_one(client, web_db, start_with, fake_provider, fields):
    start_with(Kind.DEFEND_VIEW)
    card_id = web_db.query(Card).one().id

    response = client.post("/quiz/reply", data={"card_id": card_id, **fields})

    assert response.status_code == 422
    assert fake_provider.calls == []


def test_defend_view_debates_with_the_section_the_view_comes_from(client, web_db, fake_provider):
    """One quote is little to argue with, and all the notes can be too much for a small model."""
    section = "Marcus says: nobody can harm you. " + "He says it in many ways. " * 50
    other_section = "Gladiators fought in the arena. " + "The crowd wanted blood. " * 50
    source = make_source(web_db, make_topic(web_db), text=f"{other_section}\n\n{section}")
    make_card(web_db, source, Kind.DEFEND_VIEW, source_quote="nobody can harm you")
    web_db.commit()
    fake_provider.queue({"objection": OBJECTION})

    start_quiz(client).tap("Make my case", argument=ARGUMENT)

    assert "He says it in many ways." in fake_provider.calls[0].user
    assert "Gladiators" not in fake_provider.calls[0].user


# --- For all typed questions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "button", "typed_fields"),
    [
        (Kind.FREE_TEXT, "Check my answer", {"answer_text": "What I typed"}),
        (Kind.COMPARE_TOPICS, "Check my answer", {"answer_text": "What I typed"}),
        (Kind.WHO_AM_I, "Guess", {"guess": "What I typed"}),
        (Kind.DEFEND_VIEW, "Make my case", {"argument": "What I typed"}),
    ],
)
def test_a_failing_llm_means_rating_yourself(client, web_db, kind, button, typed_fields):
    make_example_card(web_db, kind)
    web_db.commit()

    # The fake has no answer prepared, so asking it fails.
    page = start_quiz(client).tap(button, **typed_fields)

    assert RATE_YOURSELF in page.text
    assert "What I typed" in page.text


def test_an_exact_guess_is_right_without_any_llm(client, web_db, fake_provider):
    make_example_card(web_db, Kind.WHO_AM_I)
    web_db.commit()

    page = start_quiz(client).tap("Guess", guess="Marcus Aurelius")

    assert "✓ Right" in page.text
    assert fake_provider.calls == []


@pytest.mark.parametrize(
    ("kind", "button", "typed_fields"),
    [
        (Kind.FREE_TEXT, "Check my answer", {"answer_text": "Too late"}),
        (Kind.COMPARE_TOPICS, "Check my answer", {"answer_text": "Too late"}),
        (Kind.WHO_AM_I, "Guess", {"guess": "Too late"}),
        (Kind.WHO_AM_I, "Next clue", {}),
        (Kind.DEFEND_VIEW, "Make my case", {"argument": "Too late"}),
        (Kind.DEFEND_VIEW, "I don't know", {}),
    ],
)
def test_a_card_that_was_already_rated_is_ignored(
    client, web_db, saved_reviews, fake_provider, kind, button, typed_fields
):
    """The back button can bring an old page back. Nothing on it can change or add a review."""
    card = make_example_card(web_db, kind)
    web_db.commit()
    old_page = start_quiz(client)
    client.post("/quiz/rate", data={"card_id": card.id, "rating": Rating.GOOD})

    page = old_page.tap(button, **typed_fields)

    assert "Today's quiz is done." in page.text
    assert len(saved_reviews()) == 1
    assert fake_provider.calls == []


def test_an_old_reply_is_ignored(client, web_db, start_with, saved_reviews, fake_provider):
    fake_provider.queue({"objection": OBJECTION})
    old_page = start_with(Kind.DEFEND_VIEW).tap("Make my case", argument=ARGUMENT)
    old_page.tap("I don't know", reply="").rate("Not at all")

    page = old_page.tap("Send my reply", reply=REPLY)

    assert "Today's quiz is done." in page.text
    assert len(saved_reviews()) == 1
    assert len(fake_provider.calls) == 1


def test_rating_twice_saves_one_review(start_with, saved_reviews):
    answer_page = start_with(Kind.FREE_TEXT).tap("I don't know")

    answer_page.rate("Not at all")
    answer_page.rate("Well")

    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


# --- The feedback is saved for the history ---------------------------------------------------------


@pytest.mark.parametrize("kind", [Kind.FREE_TEXT, Kind.COMPARE_TOPICS])
def test_the_feedback_on_a_graded_answer_is_saved(start_with, saved_reviews, fake_provider, kind):
    page = start_with(kind)
    fake_provider.queue({"verdict": "partial", "feedback": 'You said "half" of it.\nThe rest is missing.'})

    page.tap("Check my answer", answer_text="Half").rate("Partly")

    (review,) = saved_reviews()
    assert review.feedback == 'You said "half" of it.\nThe rest is missing.'


def test_the_feedback_on_a_debate_is_saved(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.DEFEND_VIEW)
    fake_provider.queue({"objection": "And pain?"})
    fake_provider.queue({"verdict": "correct", "feedback": "A strong reply."})

    answer_page = page.tap("Make my case", argument="Harm is a judgement.").tap(
        "Send my reply", reply="Pain is not harm."
    )
    answer_page.rate("Well")

    (review,) = saved_reviews()
    assert review.feedback == "A strong reply."


def test_the_feedback_is_kept_when_next_was_tapped_without_a_rating(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.FREE_TEXT)
    fake_provider.queue({"verdict": "partial", "feedback": "Almost."})
    answer_page = page.tap("Check my answer", answer_text="Half")
    for radio in answer_page.radios:
        radio.is_checked = False

    answer_page.tap("Next")
    answer_page.rate("Partly")

    (review,) = saved_reviews()
    assert review.feedback == "Almost."


def test_no_feedback_is_saved_when_the_llm_fails(start_with, saved_reviews, fake_provider):
    page = start_with(Kind.FREE_TEXT)
    fake_provider.queue(LLM_FAILURE)

    page.tap("Check my answer", answer_text="Judgements").rate("Well")

    assert [review.feedback for review in saved_reviews()] == [""]


def test_no_feedback_is_saved_after_i_dont_know(start_with, saved_reviews):
    start_with(Kind.FREE_TEXT).tap("I don't know", answer_text="").rate("Not at all")

    assert [(review.answer_text, review.feedback) for review in saved_reviews()] == [("", "")]
