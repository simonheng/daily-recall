"""Tests for quiz/question_types/who_am_i.py: the clues shown, checking a guess and the rating."""

import pytest

from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.models import Rating
from quiz.question_types.who_am_i import is_right_guess
from tests.card_contents import who_am_i

# --- The clues ------------------------------------------------------------------------------------


def test_a_step_shows_only_the_texts_of_the_first_clues():
    content = who_am_i("One.", "Two.", "Three.")

    step = content.step(2, wrong_guess="Nero")

    assert step == {"clues": ["One.", "Two."], "clue_count": 3, "wrong_guess": "Nero", "notice": ""}


# --- Ratings --------------------------------------------------------------------------------------


def test_clue_rating_gets_lower_with_more_clues():
    four_clues = who_am_i("One.", "Two.", "Three.", "Four.")
    three_clues = who_am_i("One.", "Two.", "Three.")

    assert [four_clues.clue_rating(shown) for shown in [1, 2, 3, 4]] == [
        Rating.EASY,
        Rating.GOOD,
        Rating.GOOD,
        Rating.HARD,
    ]
    assert [three_clues.clue_rating(shown) for shown in [1, 2, 3]] == [Rating.EASY, Rating.GOOD, Rating.HARD]


@pytest.mark.parametrize("clues_shown", [0, 4, -1])
def test_clue_rating_rejects_an_impossible_number_of_clues(clues_shown):
    with pytest.raises(ValueError):
        who_am_i().clue_rating(clues_shown)


# --- is_right_guess -------------------------------------------------------------------------------


@pytest.mark.parametrize("guess", ["The Stoics", "stoics", " STOICS! ", "Stoïcs"])
def test_guess_that_equals_the_answer_is_right_without_calling_llm(guess):
    provider = FakeProvider()

    assert is_right_guess(provider, "the Stoics", guess) is True
    assert provider.calls == []


@pytest.mark.parametrize("guess", ["", "  \n", "?!"])
def test_blank_guess_is_wrong_without_calling_llm(guess):
    provider = FakeProvider()

    assert is_right_guess(provider, "the Stoics", guess) is False
    assert provider.calls == []


@pytest.mark.parametrize("same", [True, False])
def test_llm_decides_about_any_other_guess(same):
    provider = FakeProvider([{"same": same}])

    assert is_right_guess(provider, "Marcus Aurelius", "the philosopher emperor") is same
    prompt = provider.calls[0].user
    assert "Marcus Aurelius" in prompt
    assert "the philosopher emperor" in prompt


def test_the_llm_is_told_that_a_description_of_only_the_right_answer_counts():
    provider = FakeProvider([{"same": True}])

    is_right_guess(provider, "Mitochondria", "the powerhouse of the cell")

    rule = (
        "- The same: a description that fits only the right answer. "
        'For example "the teacher of Plato" for "Socrates".'
    )
    assert f"{rule}\n- Not the same:" in provider.calls[0].system


@pytest.mark.parametrize("response", [{}, {"same": "yes"}, {"same": None}])
def test_unusable_decision_about_a_guess_raises_llm_error(response):
    with pytest.raises(LLMError):
        is_right_guess(FakeProvider([response]), "Marcus Aurelius", "Nero")
