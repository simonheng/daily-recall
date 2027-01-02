"""Raw cards, as a language model writes them, and the notes they quote."""

import copy

from quiz.llm.base import SearchedAnswer
from quiz.question_types.kinds import Kind

SECTION = """Things themselves do not touch the soul; our disturbance comes only
from our own judgements about them. Remove the judgement "I have been harmed" and the harm is gone."""

ASSYRIA = """Tiglath-Pileser III reformed the army in 745 BC. After him Sargon II took Samaria.
Then Sennacherib made Nineveh the capital. The Medes and Babylonians destroyed Nineveh in 612 BC.

- Ashurbanipal collected a great library of clay tablets
- He was cruel to his enemies"""

OTHER_SECTION = "Rome gave conquered peoples citizenship, and that made its empire last."


def free_text(
    quote: str = "our disturbance comes only from our own judgements about them",
    question: str = "Where does our disturbance come from?",
    answer: str = "From our own judgements about things.",
) -> dict:
    return {
        "kind": Kind.FREE_TEXT,
        "question": question,
        "answer": answer,
        "choices": [],
        "source_quote": quote,
    }


def multiple_choice(choices: list[str], answer: str = "Our judgements") -> dict:
    return {
        "kind": Kind.MULTIPLE_CHOICE,
        "question": "What disturbs us, according to Marcus?",
        "answer": answer,
        "choices": choices,
        "source_quote": "Things themselves do not touch the soul",
    }


GOOD_CHOICES = ["Our judgements", "Other people", "Bad luck", "The gods"]

# One valid raw card per special kind, all about ASSYRIA.
SPECIAL_CARDS = {
    Kind.ORDER_EVENTS: {
        "question": "Put the deeds of these kings in order.",
        "content": {
            "events": [
                {"text": "The army is reformed", "quote": "Tiglath-Pileser III reformed the army"},
                {"text": "Samaria falls", "quote": "After him Sargon II took Samaria."},
                {"text": "Nineveh becomes the capital", "quote": "Sennacherib made Nineveh the capital"},
            ]
        },
    },
    Kind.MATCH_PAIRS: {
        "question": "Match each king with his deed.",
        "content": {
            "pairs": [
                {"left": "Tiglath-Pileser III", "right": "Reformed the army", "quote": "reformed the army"},
                {"left": "Sargon II", "right": "Took Samaria", "quote": "Sargon II took Samaria"},
                {"left": "Sennacherib", "right": "Moved the capital", "quote": "made Nineveh the capital"},
            ]
        },
    },
    Kind.SORT_GROUPS: {
        "question": "Before or after the fall of Samaria?",
        "content": {
            "groups": ["Before", "After"],
            "statements": [
                {"text": "The army reform", "group": "Before", "quote": "reformed the army in 745 BC"},
                {"text": "The new capital", "group": "After", "quote": "made Nineveh the capital"},
                {"text": "The end of Nineveh", "group": "After", "quote": "destroyed Nineveh in 612 BC"},
                {"text": "The library", "group": "After", "quote": "collected a great library"},
            ],
        },
    },
    Kind.SPOT_MISTAKE: {
        "content": {
            "passage": "The Medes and Babylonians destroyed Nineveh in 612 BC.",
            "original_phrase": "Medes",
            "wrong_phrase": "Persians",
        },
    },
    Kind.WHO_AM_I: {
        "answer": "Ashurbanipal",
        "content": {
            "clues": [
                {"text": "I was cruel to my enemies.", "quote": "He was cruel to his enemies"},
                {"text": "I had a library.", "quote": "Ashurbanipal collected a great library"},
                {"text": "My books were of clay.", "quote": "a great library of clay tablets"},
            ]
        },
    },
    Kind.DEFEND_VIEW: {
        "question": "Assyria owed its power to its army.",
        "answer": "Its rise began with a reform of the army, and new conquests followed.",
        "source_quote": "Tiglath-Pileser III reformed the army in 745 BC.",
    },
}

# The app makes these without a model, but like every kind they can be imported.
TIMELINE_CARD = {
    "kind": Kind.TIMELINE_ORDER,
    "question": "Assyria: what happened when?",
    "content": {
        "things": [
            {"name": "The army reform", "when": "in 745 BC", "quote": "reformed the army in 745 BC"},
            {"name": "Samaria falls", "when": "After him", "quote": "After him Sargon II took Samaria."},
            {"name": "Nineveh falls", "when": "in 612 BC", "quote": "destroyed Nineveh in 612 BC"},
        ]
    },
}

COMPARISON = {
    "question": "Why did Rome's empire last longer than Assyria's?",
    "answer": "Rome shared citizenship, while Assyria was cruel to its enemies.",
    "source_quote": "He was cruel to his enemies",
    "content": {"other_quote": "Rome gave conquered peoples citizenship"},
}


# What the LLM answers when it is asked whether a puzzle is good, and it is.
GOOD_PUZZLE = {"reason": "Every part fits one way only.", "good": True}


# What the LLM answers when it is asked whether the answer of a free-text card is good, and it is.
GOOD_ANSWER = {"not_asked": "nothing", "answers": True, "good": True}


def special_card(kind: str) -> dict:
    """A valid raw card that the test may change."""
    return copy.deepcopy(SPECIAL_CARDS[kind]) | {"kind": kind}


def importance_answer(*ratings: str) -> dict:
    """What the LLM answers when it rates a section's normal cards, one rating per card: "1" is a detail."""
    return {
        "cards": [
            {"number": str(number), "reason": "A reason.", "rating": rating}
            for number, rating in enumerate(ratings, start=1)
        ]
    }


# What the LLM answers when it is asked which typed cards have another right answer, and none has one.
NO_OTHER_ANSWERS = {"cards": []}


def other_answers_response(*other_answers: str | None) -> dict:
    """What the LLM answers when it is asked for other right answers, one per typed card. None is a card to
    which there is none.
    """
    return {
        "cards": [
            {"number": str(number), "other_answer": other_answer or "none", "unfair": bool(other_answer)}
            for number, other_answer in enumerate(other_answers, start=1)
        ]
    }


# What the LLM answers when it is asked for cards and the notes have none that suit.
NOTHING_SUITABLE = {"cards": []}


def kept_card(card: dict) -> list[dict]:
    """The LLM's answers that keep this typed card: the card, that it is good, that it is no small detail,
    and that no other answer is right.
    """
    return [{"cards": [card]}, GOOD_ANSWER, importance_answer("2"), NO_OTHER_ANSWERS]


def rewrite_response(question: str, answer: str, quote: str) -> dict:
    """What the LLM answers when it rewrites a question that was too open."""
    return {"possible": True, "question": question, "answer": answer, "source_quote": quote}


# --- AI-chosen cards -------------------------------------------------------------------------------------

PAGE = "https://en.wikipedia.org/wiki/Tomato"
# What a search found: the address of each page and its title.
PAGE_TITLES = {PAGE: "Tomato - Wikipedia"}


def ai_chosen_card(**changes: object) -> dict:
    card = {
        "question": "Which of these did cooks in ancient Rome not have?",
        "answer": "Tomatoes",
        "choices": ["Olive oil", "Garlic", "Tomatoes", "Cheese"],
        "explanation": "Tomatoes come from the Americas.",
        "page_url": PAGE,
    }
    return card | changes


def found(*cards: dict) -> SearchedAnswer:
    """The model's answer to a request for AI-chosen cards."""
    return SearchedAnswer({"cards": list(cards)}, PAGE_TITLES)


def asking(question: str) -> dict:
    """An AI-chosen card of which only the question matters."""
    return ai_chosen_card(question=question)


# --- The timeline ----------------------------------------------------------------------------------------


def ruler(name: str, start: str, end: str, group: str = "Kings of England") -> dict:
    """A thing of the timeline, for notes that say "<name> ruled from <start> to <end>."."""
    return {
        "kind": "ruled",
        "group": group,
        "name": name,
        "when": f"from {start} to {end}",
        "start": start,
        "end": end,
        "precision": "year",
        "era": "AD",
        "quote": f"{name} ruled from {start} to {end}",
    }


def things(*raw_things: dict) -> dict:
    """The model's answer to a request for the timeline."""
    return {"things": list(raw_things)}


SEARCHED_PAGE = "https://example.com/kings"
SEARCHED_PAGES = {SEARCHED_PAGE: "List of kings"}


def undated_ruler(name: str, group: str = "Kings of England") -> dict:
    """A thing without a year, for notes that say "<name> was a king."."""
    return ruler(name, "", "", group) | {"when": "", "quote": f"{name} was a king"}


def years_found(name: str, start: str, end: str, era: str = "AD", kind: str = "ruled") -> dict:
    """A thing as the model writes it after its search, with the years it found."""
    return {
        "name": name,
        "kind": kind,
        "start": start,
        "end": end,
        "precision": "year",
        "era": era,
        "page_url": SEARCHED_PAGE,
        "page_quote": f"{name} reigned from {start} to {end}.",
    }


def search_result(*answers: dict) -> SearchedAnswer:
    return SearchedAnswer({"things": list(answers)}, SEARCHED_PAGES)
