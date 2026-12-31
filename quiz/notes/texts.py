"""Do two texts say the same, is a quote really in the notes, and what may a card quote?

Cards are only made from passages that are in the notes, and only show a quote with the words of the notes.
"""

import difflib
import re
import unicodedata
from functools import lru_cache

# How similar a quote must be to some passage of the section to count as copied from it (1.0 = identical).
# This forgives small slips such as a changed punctuation mark or a dropped word.
QUOTE_SIMILARITY_THRESHOLD = 0.9
# A section with a smaller share of the quote's words can't contain anything that similar.
MIN_SHARE_OF_QUOTE_WORDS = 0.5

# A sentence ends with . ! or ? and what closes after it: quote marks, brackets, the stars of bold text.
SENTENCE_END = re.compile(r"""([.!?]["'”’»)\]*]*)\s""")
# It also ends at a blank line, and where a list item or a heading starts. Any other line break is only a
# wrapped line, as in the text of a PDF.
BLOCK_BREAK = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*+•–—▪◦‣·●○]|\d{1,2}[.)]|#+)\s)")


# Kept, as the check for missing timeline questions compares the same texts very often, while a page waits.
@lru_cache(maxsize=10_000)
def simplified_text(text: str) -> str:
    """The text without case, accents, punctuation and a leading "the", to compare texts by what they say."""
    return " ".join(simplified_words(text)).removeprefix("the ")


def simplified_words(text: str) -> list[str]:
    """The words of the text without case, accents and punctuation, "the" too."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", without_accents)


def contains_words(text: str, words: str) -> bool:
    """True if the text has these words in the same order, whatever the case, accents and punctuation."""
    simplified_words = simplified_text(words)
    # The spaces around both make sure only whole words match.
    return bool(simplified_words) and f" {simplified_words} " in f" {simplified_text(text)} "


def quote_is_in_section(quote: str, section: str) -> bool:
    """True if the quote is in the section, apart from case, whitespace, punctuation and small differences."""
    return passage_quoted(quote, section) is not None


def passage_quoted(quote: str, section: str) -> str | None:
    """What a card may show for this quote, or None when the quote is not in the section.

    A quote with the words of the notes is shown as it is. When a word differs, it is the whole sentence, or
    sentences, of the notes that the quote comes from.
    """
    if contains_words(section, quote):
        return quote
    # The real comparison is slow, so first rule out sections about something else.
    if _share_of_words_in(quote, section) < MIN_SHARE_OF_QUOTE_WORDS:
        return None
    sentences = _sentences(section)
    lowered_section = " ".join(sentence.lower() for sentence in sentences)
    similarity, start = _best_stretch(_normalize(quote), lowered_section)
    if similarity < QUOTE_SIMILARITY_THRESHOLD:
        return None
    # The words are the same after all when the notes only break one of them at the end of a line. The quote
    # loses its hyphens too, because a compound such as "well-known" can be broken at its own.
    if contains_words(re.sub(r"-\s*", "", section), re.sub(r"-\s*", "", quote)):
        return quote
    return " ".join(_sentences_of_stretch(quote, sentences, start))


def _share_of_words_in(quote: str, section: str) -> float:
    """Which part of the quote's different words also appear somewhere in the section, from 0 to 1."""
    quote_words = set(simplified_text(quote).split())
    if not quote_words:
        return 0.0
    section_words = set(simplified_text(section).split())
    return len(quote_words & section_words) / len(quote_words)


def _one_line(text: str) -> str:
    """The text with every run of whitespace, line breaks too, as a single space."""
    return re.sub(r"\s+", " ", text).strip()


def _normalize(text: str) -> str:
    return _one_line(text).lower()


def _best_stretch(quote: str, section: str) -> tuple[float, int]:
    """Compare the quote with every same-length stretch of the section, starting at word boundaries.

    Gives how similar the most similar stretch is, and where it starts.
    """
    # Without autojunk=False, quotes of 200 characters or more would be compared without their common letters.
    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2(quote)

    word_starts = [0] + [match.end() for match in re.finditer(" ", section)]
    best_ratio, best_start = 0.0, 0
    for start in word_starts:
        matcher.set_seq1(section[start : start + len(quote)])
        ratio = matcher.ratio()
        if ratio > best_ratio:
            best_ratio, best_start = ratio, start
    return best_ratio, best_start


def _sentences(text: str) -> list[str]:
    """The sentences of the text, each on one line. Joined by spaces they are the whole text on one line."""
    blocks = BLOCK_BREAK.split(SENTENCE_END.sub("\\1\n\n", text))
    return [_one_line(block) for block in blocks if block.strip()]


def _sentences_of_stretch(quote: str, sentences: list[str], start: int) -> list[str]:
    """The sentences that the stretch most like the quote touches, without one it only runs into.

    `start` is where the stretch starts in the lowercase sentences joined by spaces.
    """
    end = start + len(_normalize(quote))
    touched = []  # Each sentence with the words of it that the stretch has, whole also when cut off.
    position = 0
    for sentence in sentences:
        lowered = sentence.lower()
        words = [
            word.group()
            for word in re.finditer(r"\S+", lowered)
            if position + word.start() < end and position + word.end() > start
        ]
        if words:
            touched.append((sentence, " ".join(words)))
        position += len(lowered) + 1

    quote_words = set(simplified_words(quote))
    for edge in (0, -1):
        if len(touched) > 1 and not _is_mostly_quoted(touched[edge][1], quote_words):
            del touched[edge]
    return [sentence for sentence, _ in touched]


def _is_mostly_quoted(text: str, quote_words: set[str]) -> bool:
    words = simplified_words(text)
    return sum(word in quote_words for word in words) > len(words) / 2
