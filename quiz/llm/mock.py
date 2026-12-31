"""A provider that needs no LLM at all, to try out the app: the provider "mock" in the settings.

It answers every request with simple rules: the cards come from quiz/llm/mock_cards.py, and what the reader
types is judged by the key words it shares with the expected answer. The results are deterministic. A search
of the internet finds made-up pages.
"""

import json

from quiz.llm.ai_chosen import SUGGEST_SYSTEM_PROMPT
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.base import LLMError, SearchedAnswer
from quiz.llm.card_prompts import GENERATION_PROMPT
from quiz.llm.fairness import REWRITE_SYSTEM_PROMPT, SUSPECT_SYSTEM_PROMPT
from quiz.llm.importance import IMPORTANCE_SYSTEM_PROMPT, MINOR
from quiz.llm.mock_cards import (
    MOCK_PAGE_TITLES,
    WORD,
    is_stop_word,
    make_mock_cards,
    make_mock_comparison,
    make_mock_special_cards,
    make_mock_suggestions,
    make_mock_timeline,
    make_mock_years,
    substantial_sentences,
)
from quiz.llm.timeline import TIMELINE_SYSTEM_PROMPT, YEARS_SYSTEM_PROMPT
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.defend_view import DEBATE_VERDICT_SYSTEM_PROMPT, OBJECTION_SYSTEM_PROMPT
from quiz.question_types.free_text import ANSWER_CHECK_SYSTEM_PROMPT
from quiz.question_types.registry import PUZZLE_CHECKS, SPECIAL_PROMPTS
from quiz.question_types.who_am_i import GUESS_SYSTEM_PROMPT

MIN_GRADING_WORD_LENGTH = 3

# Share of the expected answer's key words the user's answer must contain.
CORRECT_OVERLAP = 0.6
PARTIAL_OVERLAP = 0.25

MOCK_OTHER_ANSWER = "Mock answer (no LLM): for another reason."


class MockProvider:
    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        """Every kind of request has its own system prompt, which tells what is asked for."""
        if system == GENERATION_PROMPT.system:
            return {"cards": make_mock_cards(_text_in_tag(user, "section"))}
        if system == IMPORTANCE_SYSTEM_PROMPT:
            return {"cards": make_mock_ratings(len(_text_in_tag(user, "cards").splitlines()))}
        if system == SUSPECT_SYSTEM_PROMPT:
            return {"cards": make_mock_other_answers(_text_in_tag(user, "cards").splitlines())}
        if system == REWRITE_SYSTEM_PROMPT:
            # A rewrite would not show in the demo, a question that is left out does.
            return {"possible": False, "question": "", "answer": "", "source_quote": ""}
        if system == ANSWER_CHECK_SYSTEM_PROMPT:
            return {"not_asked": "nothing", "answers": True, "good": True}
        for kind, prompt in SPECIAL_PROMPTS.items():
            if system == prompt.system:
                return {"cards": make_mock_special_cards(kind, _text_in_tag(user, "section"))}
        if system in [check.system for check in PUZZLE_CHECKS.values()]:
            return {"reason": "Mock check (no LLM).", "good": True}
        if system == COMPARISON_PROMPT.system:
            section, other_section = _text_in_tag(user, "section"), _text_in_tag(user, "other_section")
            return {"cards": make_mock_comparison(section, other_section)}
        if system == TIMELINE_SYSTEM_PROMPT:
            return {"things": make_mock_timeline(_text_in_tag(user, "notes"))}

        if system == GRADING_SYSTEM_PROMPT:
            expected_answer = _text_in_tag(user, "expected_answer")
            return grade_by_word_overlap(expected_answer, _text_in_tag(user, "reader_answer"))
        if system == GUESS_SYSTEM_PROMPT:
            answer, guess = _text_in_tag(user, "right_answer"), _text_in_tag(user, "guess")
            return {"same": share_a_word(answer, guess)}
        if system == OBJECTION_SYSTEM_PROMPT:
            return {"objection": make_mock_objection(_text_in_tag(user, "notes"))}
        if system == DEBATE_VERDICT_SYSTEM_PROMPT:
            both_messages = f"{_text_in_tag(user, 'argument')} {_text_in_tag(user, 'reply')}"
            return grade_by_word_overlap(_text_in_tag(user, "expected_argument"), both_messages)
        raise LLMError("The mock provider does not know this kind of request.")

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        if system == SUGGEST_SYSTEM_PROMPT:
            known_questions = _text_in_tag(user, "questions").splitlines()
            return SearchedAnswer({"cards": make_mock_suggestions(known_questions)}, MOCK_PAGE_TITLES)
        if system == YEARS_SYSTEM_PROMPT:
            things = [json.loads(line) for line in _text_in_tag(user, "things").splitlines()]
            return SearchedAnswer({"things": make_mock_years(things)}, MOCK_PAGE_TITLES)
        raise LLMError("The mock provider does not know this kind of request.")


def _text_in_tag(prompt: str, tag: str) -> str:
    start_tag, end_tag = f"<{tag}>", f"</{tag}>"
    start = prompt.find(start_tag)
    end = prompt.find(end_tag, start)
    if start == -1 or end == -1:
        raise LLMError(f"The mock provider could not find {start_tag} in the prompt.")
    return prompt[start + len(start_tag) : end].strip()


def grade_by_word_overlap(expected_answer: str, user_answer: str) -> dict:
    """Verdict from the share of the expected answer's key words that appear in the user's answer."""
    expected_words = content_words(expected_answer)
    user_words = content_words(user_answer)

    if expected_words:
        matched = len(expected_words & user_words)
        overlap = matched / len(expected_words)
        detail = f"your answer shares {matched} of {len(expected_words)} key words with the expected answer"
    else:
        same_answer = user_answer.strip().lower() == expected_answer.strip().lower()
        overlap = 1.0 if same_answer else 0.0
        detail = "the expected answer has no key words, so only an identical answer counts"

    if overlap >= CORRECT_OVERLAP:
        verdict = "correct"
    elif overlap >= PARTIAL_OVERLAP:
        verdict = "partial"
    else:
        verdict = "wrong"
    return {"verdict": verdict, "feedback": f"Mock grade (no LLM): {detail}."}


def share_a_word(answer: str, guess: str) -> bool:
    return bool(content_words(answer) & content_words(guess))


def content_words(text: str) -> set[str]:
    return {
        word
        for word in WORD.findall(text.lower())
        if len(word) >= MIN_GRADING_WORD_LENGTH and not is_stop_word(word)
    }


def make_mock_ratings(card_count: int) -> list[dict]:
    """Call the first of three or more cards a detail, so that the demo has a card that is left out. Not the
    last one, which can be the only typed card.
    """
    ratings = ["2"] * card_count
    if card_count >= 3:
        ratings[0] = MINOR
    return [
        {"number": str(number), "reason": "Mock rating (no LLM).", "rating": rating}
        for number, rating in enumerate(ratings, start=1)
    ]


def make_mock_other_answers(card_lines: list[str]) -> list[dict]:
    """Suspect every card with "because" in it, so that the demo has a question that is left out."""
    items = []
    for number, line in enumerate(card_lines, start=1):
        unfair = "because" in line.lower()
        other_answer = MOCK_OTHER_ANSWER if unfair else "none"
        items.append({"number": str(number), "other_answer": other_answer, "unfair": unfair})
    return items


def make_mock_objection(notes: str) -> str:
    """Hold the last sentence of the notes against the reader."""
    sentences = substantial_sentences(notes)
    if not sentences:
        return "Mock objection (no LLM): that is a bold claim. Which point in your notes supports it best?"
    return (
        f"Mock objection (no LLM): your notes also say “{sentences[-1]}” "
        "How does that fit with your argument?"
    )
