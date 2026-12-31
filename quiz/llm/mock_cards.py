"""Makes quiz cards from notes with simple rules instead of an LLM, for the mock provider.

The questions are a bit silly, but they can be answered and they pass the same checks as an LLM's cards. When
the notes are too short for a kind of card, the result is an empty list.
"""

import re
from collections.abc import Callable

from quiz.notes.texts import simplified_text
from quiz.question_types.kinds import Kind
from quiz.question_types.spot_mistake import MAX_PASSAGE_WORDS, phrase_positions

# One card per substantial sentence, in this order.
CARD_KIND_ORDER = [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT, Kind.MULTIPLE_CHOICE]
MIN_SENTENCE_WORDS = 6
MIN_KEY_WORD_LENGTH = 5
BLANK = "_____"
WORDS_IN_OPENING = 6

MIN_ITEMS, MAX_ITEMS = 3, 5
MIN_STATEMENTS, MAX_STATEMENTS = 4, 6

# Wrong words for when the section has too few other key words.
FALLBACK_WRONG_WORDS = ["virtue", "fate", "reason", "empire"]

STOP_WORDS = {
    "about", "after", "also", "and", "are", "because", "been", "but", "can", "could", "does", "for", "from",
    "had", "has", "have", "his", "her", "how", "into", "its", "not", "only", "our", "should", "since", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those", "through", "was", "were",
    "what", "when", "where", "whether", "which", "while", "who", "why", "will", "with", "would", "you",
    "your",
}  # fmt: skip

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Letters only, in any language; digits, underscores and punctuation separate words.
WORD = re.compile(r"[^\W\d_]+")
LIST_MARKERS = "-*• "
# A heading or line such as "Henry VIII (1509 - 1547)", also in a list, and with "BC" after the years. Or
# "Stephen (?)", a ruler without a year, so that the demo has years to look up.
RULER_LINE = re.compile(
    r"^[#*•-]*[ \t]*(?P<name>[^#()\n]+?)[ \t]*"
    r"\((?:(?P<when>(?P<start>\d+)[ \t]*[-–][ \t]*(?P<end>\d+)(?P<bc>[ \t]*BCE?)?)|\?)\)[ \t]*$",
    re.MULTILINE,
)


# --- Multiple choice and free text ----------------------------------------------------------------


def make_mock_cards(section: str) -> list[dict]:
    """Make multiple-choice and free-text cards from the first substantial sentences."""
    sentences = substantial_sentences(section)
    all_key_words = [key_word(sentence) for sentence in sentences]

    cards = []
    for kind, sentence, word in zip(CARD_KIND_ORDER, sentences, all_key_words, strict=False):
        if kind == Kind.FREE_TEXT or word is None:
            # A sentence with nothing worth blanking out is asked about as a whole.
            cards.append(_free_text(sentence))
        else:
            cards.append(_multiple_choice(sentence, word, all_key_words))
    return cards


def _multiple_choice(sentence: str, word: str, all_key_words: list[str | None]) -> dict:
    # Sorted, so the right answer is not always in the same position.
    choices = sorted([word, *_wrong_words(word, all_key_words)[:3]], key=str.lower)
    return {
        "kind": Kind.MULTIPLE_CHOICE,
        "question": f"Which word completes this idea from your notes? {blank_out(sentence, word)}",
        "answer": word,
        "choices": choices,
        "source_quote": sentence,
    }


def _free_text(sentence: str) -> dict:
    return {
        "kind": Kind.FREE_TEXT,
        "question": f"In your own words, what do your notes say about “{_opening(sentence)}”?",
        "answer": sentence,
        "choices": [],
        "source_quote": sentence,
    }


# --- The timeline ---------------------------------------------------------------------------------


def make_mock_timeline(notes: str) -> list[dict]:
    """A ruler of one group for every line with a name and two years, or a question mark."""
    return [
        {
            "kind": "ruled",
            "group": "Rulers",
            "name": line["name"],
            "when": line["when"] or "",
            "start": line["start"] or "",
            "end": line["end"] or "",
            "precision": "year",
            "era": "BC" if line["bc"] else "AD",
            "quote": line[0].lstrip(f"#{LIST_MARKERS}"),
        }
        for line in RULER_LINE.finditer(notes)
    ]


def make_mock_years(things: list[dict]) -> list[dict]:
    """Made-up years for each thing that was asked, one after another, each with a made-up page."""
    pages = list(MOCK_PAGE_TITLES)
    return [
        {
            "name": thing["name"],
            "kind": thing["kind"],
            "start": str(1400 + 20 * position),
            "end": str(1415 + 20 * position),
            "precision": "year",
            "era": "AD",
            "page_url": pages[position % len(pages)],
            "page_quote": f"{thing['name']}, {1400 + 20 * position} to {1415 + 20 * position}",
        }
        for position, thing in enumerate(things)
    ]


# --- Special kinds --------------------------------------------------------------------------------


def make_mock_special_cards(kind: str, section: str) -> list[dict]:
    """One card of a special kind, or an empty list when the section is too short for it."""
    make_card = SPECIAL_CARD_MAKERS[kind]
    card = make_card(substantial_sentences(section))
    return [card] if card else []


def _order_events(sentences: list[str]) -> dict | None:
    events = _with_different(_opening, sentences)[:MAX_ITEMS]
    if len(events) < MIN_ITEMS:
        return None
    return {
        "question": "In which order do these sentences appear in your notes?",
        "content": {"events": [{"text": _opening(sentence), "quote": sentence} for sentence in events]},
    }


def _match_pairs(sentences: list[str]) -> dict | None:
    pairs = _with_different(_ending, _with_different(_opening, sentences))[:MAX_ITEMS]
    if len(pairs) < MIN_ITEMS:
        return None
    return {
        "question": "Match the start of each sentence with its end.",
        "content": {
            "pairs": [
                {"left": _opening(sentence), "right": _ending(sentence), "quote": sentence}
                for sentence in pairs
            ]
        },
    }


def _sort_groups(sentences: list[str]) -> dict | None:
    statements = _with_different(_opening, sentences)[:MAX_STATEMENTS]
    if len(statements) < MIN_STATEMENTS:
        return None
    groups = ["Comes first", "Comes later"]
    middle = len(statements) // 2
    return {
        "question": (
            f"These {len(statements)} sentences are from your notes. "
            f"Which {middle} come first, and which come later?"
        ),
        "content": {
            "groups": groups,
            "statements": [
                {
                    "text": _opening(sentence),
                    "group": groups[0] if position < middle else groups[1],
                    "quote": sentence,
                }
                for position, sentence in enumerate(statements)
            ],
        },
    }


def _spot_mistake(sentences: list[str]) -> dict | None:
    all_key_words = [key_word(sentence) for sentence in sentences]
    for sentence, word in zip(sentences, all_key_words, strict=True):
        is_short_enough = len(sentence.split()) <= MAX_PASSAGE_WORDS
        if is_short_enough and word and len(phrase_positions(word, sentence)) == 1:
            wrong_word = _wrong_words(word, all_key_words)[0]
            return {
                "content": {"passage": sentence, "original_phrase": word, "wrong_phrase": wrong_word},
            }
    return None


def _who_am_i(sentences: list[str]) -> dict | None:
    for sentence in sentences:
        word = key_word(sentence)
        if word is None:
            continue
        clues = [
            f"I am a word of {len(word)} letters in your notes.",
            f"I start with “{word[0].upper()}”.",
            f"I am missing here: {blank_out(sentence, word)}",
        ]
        # The word could be one that the clues themselves use, such as "letters".
        if any(phrase_positions(word.lower(), clue.lower()) for clue in clues):
            continue
        return {
            "answer": word,
            "content": {"clues": [{"text": clue, "quote": sentence} for clue in clues]},
        }
    return None


def _defend_view(sentences: list[str]) -> dict | None:
    """The first sentence is the view, and the next one is the case for it."""
    if len(sentences) < 2:
        return None
    view, argument = sentences[:2]
    return {"question": view, "answer": argument, "source_quote": argument}


SPECIAL_CARD_MAKERS: dict[str, Callable[[list[str]], dict | None]] = {
    Kind.ORDER_EVENTS: _order_events,
    Kind.MATCH_PAIRS: _match_pairs,
    Kind.SORT_GROUPS: _sort_groups,
    Kind.SPOT_MISTAKE: _spot_mistake,
    Kind.WHO_AM_I: _who_am_i,
    Kind.DEFEND_VIEW: _defend_view,
}


# --- Comparing two topics --------------------------------------------------------------------------


def make_mock_comparison(section: str, other_section: str) -> list[dict]:
    """One card about the first sentence of each section, or an empty list when one of them has none."""
    sentences = substantial_sentences(section)
    other_sentences = substantial_sentences(other_section)
    if not sentences or not other_sentences:
        return []

    sentence, other_sentence = sentences[0], other_sentences[0]
    return [
        {
            "question": (
                f"Some of your notes say “{_opening(sentence)}”, others “{_opening(other_sentence)}”. "
                "How do these ideas compare?"
            ),
            "answer": f"{sentence} {other_sentence}",
            "source_quote": sentence,
            "content": {"other_quote": other_sentence},
        }
    ]


# --- Facts from the internet ----------------------------------------------------------------------

# How many are given at a time: with seven facts, three taps give 5, 2 and 0.
MOCK_SUGGESTIONS_AT_A_TIME = 5

# Question, the four choices with the right one first, and why it matters.
MOCK_FACTS = [
    (
        "how many minutes are there in two hours?",
        ["120", "60", "90", "200"],
        "The hour of 60 minutes goes back to counting in sixties.",
    ),
    (
        "how many days are there in a leap year?",
        ["366", "364", "365", "367"],
        "The extra day keeps the calendar in step with the sun.",
    ),
    (
        "how many sides does a hexagon have?",
        ["Six", "Five", "Seven", "Eight"],
        "Bees build their combs with this shape.",
    ),
    (
        "which planet is closest to the sun?",
        ["Mercury", "Venus", "Earth", "Mars"],
        "Its year is shorter than three of our months.",
    ),
    (
        "which gas do plants take from the air to grow?",
        ["Carbon dioxide", "Oxygen", "Nitrogen", "Helium"],
        "Most of the weight of a tree comes from the air.",
    ),
    (
        "how many letters does the English alphabet have?",
        ["26", "24", "25", "28"],
        "Some letters, such as J and U, were added late.",
    ),
    (
        "what is half of one hundred?",
        ["50", "25", "40", "60"],
        "A half is also written as 50 percent.",
    ),
]

# One made-up page per fact, in the same order. The second title is very long, to see that it wraps.
MOCK_PAGE_TITLES = {
    f"https://example.com/mock-{number}": f"Example page {number} (no real source)"
    for number in range(1, len(MOCK_FACTS) + 1)
}
MOCK_PAGE_TITLES["https://example.com/mock-2"] += (
    ": a very long title that goes on and on, to show that such a title wraps on a small screen instead of "
    "making the page scroll sideways"
)


def make_mock_suggestions(known_questions: list[str]) -> list[dict]:
    """The first facts that are not among the known questions, each with its made-up page."""
    known = {simplified_text(question) for question in known_questions}
    suggestions = [
        {
            "question": f"Mock question (no LLM): {question}",
            "answer": choices[0],
            # Sorted, so the right answer is not always in the same position.
            "choices": sorted(choices),
            "explanation": f"Mock explanation (no LLM): {explanation}",
            "page_url": page_url,
        }
        for (question, choices, explanation), page_url in zip(MOCK_FACTS, MOCK_PAGE_TITLES, strict=True)
    ]
    new_ones = [card for card in suggestions if simplified_text(card["question"]) not in known]
    return new_ones[:MOCK_SUGGESTIONS_AT_A_TIME]


# --- Sentences and words --------------------------------------------------------------------------


def substantial_sentences(section: str) -> list[str]:
    """The section's sentences of at least a few words, skipping Markdown headings.

    Notes often wrap a sentence over several lines, so the lines of each paragraph are joined first.
    """
    sentences = []
    for paragraph in re.split(r"\n\s*\n", section):
        lines = [line.strip().lstrip(LIST_MARKERS) for line in paragraph.splitlines()]
        text_lines = [line for line in lines if line and not line.startswith("#")]
        paragraph_text = " ".join(text_lines)
        for sentence in SENTENCE_END.split(paragraph_text):
            if len(sentence.split()) >= MIN_SENTENCE_WORDS:
                sentences.append(sentence.strip())
    return sentences


def is_stop_word(word: str) -> bool:
    return word.lower() in STOP_WORDS


def key_word(sentence: str) -> str | None:
    """The longest uncommon word, as written in the sentence. On a tie, the first one."""
    candidates = [
        word for word in WORD.findall(sentence) if len(word) >= MIN_KEY_WORD_LENGTH and not is_stop_word(word)
    ]
    if not candidates:
        return None
    return max(candidates, key=len)


def blank_out(sentence: str, word: str) -> str:
    """Replace every occurrence of the word (in any case) with a blank, so the answer never shows."""

    def blank_if_same_word(match: re.Match) -> str:
        return BLANK if match.group().lower() == word.lower() else match.group()

    return WORD.sub(blank_if_same_word, sentence)


def _wrong_words(right_word: str, key_words: list[str | None]) -> list[str]:
    """The key words and fallback words that differ from the right word and from each other."""
    used_words = {simplified_text(right_word)}
    wrong_words = []
    for candidate in [*key_words, *FALLBACK_WRONG_WORDS]:
        if candidate is None or simplified_text(candidate) in used_words:
            continue
        wrong_words.append(candidate)
        used_words.add(simplified_text(candidate))
    return wrong_words


def _opening(sentence: str) -> str:
    """The first words of the sentence. Never more than its first half, so `_ending` does not overlap it."""
    words = sentence.split()
    first_half = words[: len(words) // 2]
    return " ".join(first_half[:WORDS_IN_OPENING]).rstrip(".,;:!?") + "…"


def _ending(sentence: str) -> str:
    """The last words of the sentence, all from its second half."""
    words = sentence.split()
    second_half = words[len(words) // 2 :]
    return "…" + " ".join(second_half[-WORDS_IN_OPENING:])


def _with_different(make_text: Callable[[str], str], sentences: list[str]) -> list[str]:
    """Leave out sentences for which `make_text` gives the same text as for an earlier sentence."""
    different_sentences = {}
    for sentence in sentences:
        different_sentences.setdefault(simplified_text(make_text(sentence)), sentence)
    return list(different_sentences.values())
