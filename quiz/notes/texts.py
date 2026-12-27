"""Do two texts say the same, and is a quote really in the notes?

Cards are only made from, and shown with, passages that are in the notes.
"""

import difflib
import re
import unicodedata

# How similar a quote must be to some passage of the section to count as copied from it (1.0 = identical).
# This forgives small slips such as a changed punctuation mark or a dropped word.
QUOTE_SIMILARITY_THRESHOLD = 0.9
# A section with a smaller share of the quote's words can't contain anything that similar.
MIN_SHARE_OF_QUOTE_WORDS = 0.5


def simplified_text(text: str) -> str:
    """The text without case, accents, punctuation and a leading "the", to compare texts by what they say."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    words = re.findall(r"[^\W_]+", without_accents)
    return " ".join(words).removeprefix("the ")


def contains_words(text: str, words: str) -> bool:
    """True if the text has these words in the same order, whatever the case, accents and punctuation."""
    simplified_words = simplified_text(words)
    # The spaces around both make sure only whole words match.
    return bool(simplified_words) and f" {simplified_words} " in f" {simplified_text(text)} "


def quote_is_in_section(quote: str, section: str) -> bool:
    """True if the quote is in the section, apart from case, whitespace, punctuation and small differences."""
    if contains_words(section, quote):
        return True
    # The real comparison is slow, so first rule out sections about something else.
    if _share_of_words_in(quote, section) < MIN_SHARE_OF_QUOTE_WORDS:
        return False
    return _best_similarity(_normalize(quote), _normalize(section)) >= QUOTE_SIMILARITY_THRESHOLD


def _share_of_words_in(quote: str, section: str) -> float:
    """Which part of the quote's different words also appear somewhere in the section, from 0 to 1."""
    quote_words = set(simplified_text(quote).split())
    if not quote_words:
        return 0.0
    section_words = set(simplified_text(section).split())
    return len(quote_words & section_words) / len(quote_words)


def _normalize(text: str) -> str:
    """Lowercase and collapse all runs of whitespace (including line breaks) into single spaces."""
    return re.sub(r"\s+", " ", text).strip().lower()


def _best_similarity(quote: str, section: str) -> float:
    """Compare the quote with every same-length stretch of the section, starting at word boundaries."""
    # Without autojunk=False, quotes of 200 characters or more would be compared without their common letters.
    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2(quote)

    word_starts = [0] + [match.end() for match in re.finditer(" ", section)]
    best_ratio = 0.0
    for start in word_starts:
        matcher.set_seq1(section[start : start + len(quote)])
        best_ratio = max(best_ratio, matcher.ratio())
    return best_ratio
