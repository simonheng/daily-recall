"""Try card generation on the sample notes with the configured card maker and answer checker.

Usage: uv run python scripts/eval_generation.py [--all-kinds] [notes.md ...]
       uv run python scripts/eval_generation.py --timeline notes.md [--search]

Without file names it uses every file in samples/. For each section it makes multiple-choice and free-text
cards, and one card of a special kind, taking the next kind each time as the app does. With --all-kinds every
section gets a card of every special kind, which takes much longer. With two or more files it also makes a
card that compares the first two.

Prints the cards, every answer that was shortened or could not be, which cards the app would leave out as
small details, and how many cards the checks dropped, so prompt changes can be compared by eye.

It also prints every typed card that may have another right answer as SUSPECTED, followed by CLEARED,
REWRITTEN or LEFT OUT AS UNFAIR, or NOT CHECKED when a request failed. A rewrite that the checks refuse shows
and counts as DROPPED.

With --timeline it only reads one file for the timeline, as the button of a topic does, and prints what was
found, what was dropped and why, and the timeline questions that come of it. With --search too, and a card
maker that can search the internet, it also looks up the missing years, which costs extra.
"""

import argparse
import logging
import sys
from itertools import chain
from pathlib import Path

# Lets the script import the quiz package when run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quiz.cards.checks import GeneratedCard  # noqa: E402
from quiz.config import get_settings  # noqa: E402
from quiz.generation.comparisons import most_related_sections  # noqa: E402
from quiz.generation.timeline import questions_about  # noqa: E402
from quiz.llm.base import LLMError, LLMProvider, get_answer_checker, get_card_maker  # noqa: E402
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card  # noqa: E402
from quiz.llm.card_requests import logger as card_request_logger  # noqa: E402
from quiz.llm.fairness import QuestionCheck, check_question, find_other_answers  # noqa: E402
from quiz.llm.fairness import logger as fairness_logger  # noqa: E402
from quiz.llm.importance import find_minor_cards  # noqa: E402
from quiz.llm.timeline import MOST_THINGS_IN_A_SEARCH, look_up_years, read_timeline  # noqa: E402
from quiz.llm.timeline import logger as timeline_reading_logger  # noqa: E402
from quiz.models import TimelineEntry  # noqa: E402
from quiz.notes.chunking import split_into_sections  # noqa: E402
from quiz.question_types.kinds import Kind  # noqa: E402
from quiz.question_types.registry import SPECIAL_KINDS, TYPES_BY_KIND  # noqa: E402
from quiz.timeline import copy_lookups, things_to_look_up, uses_common_era  # noqa: E402
from quiz.timeline import logger as timeline_logger  # noqa: E402

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


class DropCounter(logging.Handler):
    """Prints what card_requests.py logs about rejected cards and long answers, what fairness.py logs about
    questions without a fair rewrite, and what the timeline drops or leaves out, and counts what was rejected.
    """

    def __init__(self):
        super().__init__()
        self.dropped = 0

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if message.startswith("Dropped"):
            self.dropped += 1
            print(f"  DROPPED: {message}")
        elif message.startswith("Shortened"):
            print(f"  SHORTENED: {message}")
        elif message.startswith("Kept the whole answer"):
            print(f"  NOT SHORTENED: {message}")
        elif message.startswith(("No fair question", "Left")):
            print(f"  {message}")


def print_card(card: GeneratedCard) -> None:
    print(f"  [{card.kind}] {card.question}")
    for choice in card.choices or []:
        marker = "*" if choice == card.answer else " "
        print(f"      {marker} {choice}")
    if card.content:
        print_content(card.content)
    print_indented("answer:", card.answer)
    content = TYPES_BY_KIND[card.kind].model_validate(card.content or {})
    if not content.quotes():  # Otherwise the content already showed them.
        print_indented("quote:", card.source_quote)


def print_content(content: dict) -> None:
    """Print the lists in a card's content (events, clues, ...) with one item per line."""
    for name, value in content.items():
        # A switch such as "shows_years" says nothing about the card.
        if isinstance(value, bool):
            continue
        items = value if isinstance(value, list) else [value]
        print(f"      {name}:")
        for item in items:
            # Without the empty ones, such as a timeline thing without a link.
            print(f"        - {' | '.join(filter(None, item.values())) if isinstance(item, dict) else item}")


def print_indented(label: str, text: str) -> None:
    print(f"      {label}")
    for line in text.splitlines():
        print(f"        {line}")


def print_left_out(provider: LLMProvider, topic_title: str, normal_cards: list[GeneratedCard]) -> set[int]:
    """Print which of a section's normal cards the app would set aside as small details, and return their
    positions.
    """
    if not normal_cards:
        return set()
    try:
        minor_cards = find_minor_cards(provider, topic_title, normal_cards)
    except LLMError as error:
        # As in the app, a failed rating stops nothing: all cards of the section would stay.
        print(f"  NOT RATED: {error}")
        return set()
    for position, reason in minor_cards.items():
        print(f"  LEFT OUT: {normal_cards[position].question} ({reason})")
    return set(minor_cards)


def print_question_checks(
    card_maker: LLMProvider,
    answer_checker: LLMProvider,
    topic_title: str,
    section: str,
    typed_cards: list[GeneratedCard],
) -> None:
    """Print which typed cards may have another right answer, and what the app would do with them."""
    if not typed_cards:
        return
    try:
        other_answers = find_other_answers(card_maker, topic_title, typed_cards)
        for position, other_answer in other_answers.items():
            card = typed_cards[position]
            print(f"  SUSPECTED: {card.question}")
            print_indented("answer:", card.answer)
            print_indented("other answer:", other_answer)
            check = check_question(card_maker, answer_checker, topic_title, section, card, other_answer)
            print_question_check(check)
    except LLMError as error:
        # As in the app, the other cards of the section would stay as they are.
        print(f"  NOT CHECKED: {error}")


def print_question_check(check: QuestionCheck) -> None:
    if check.rewritten_card is not None:
        print(f"  REWRITTEN: {check.rewritten_card.question}")
        print_indented("answer:", check.rewritten_card.answer)
        print_indented("quote:", check.rewritten_card.source_quote)
    elif check.other_answer:
        print("  LEFT OUT AS UNFAIR")
    else:
        print("  CLEARED")


def evaluate_section(
    card_maker: LLMProvider,
    answer_checker: LLMProvider,
    topic_title: str,
    section: str,
    previous_section: str,
    special_kinds: list[str],
) -> list[GeneratedCard]:
    """Make and print the cards for one section, and return them."""
    cards = list(chain.from_iterable(generate_cards(card_maker, topic_title, section, previous_section)))
    for card in cards:
        print_card(card)
    minor_positions = print_left_out(card_maker, topic_title, cards)
    typed_cards = [
        card
        for position, card in enumerate(cards)
        if card.kind == Kind.FREE_TEXT and position not in minor_positions
    ]
    print_question_checks(card_maker, answer_checker, topic_title, section, typed_cards)

    for kind in special_kinds:
        special_card = generate_special_card(card_maker, kind, topic_title, section)
        if special_card is None:
            print(f"  [{kind}] no card for this section")
            continue
        print_card(special_card)
        cards.append(special_card)
    return cards


def evaluate_file(card_maker: LLMProvider, answer_checker: LLMProvider, path: Path, all_kinds: bool) -> int:
    """Generate cards for every section of one file and return how many were kept."""
    sections = read_sections(path)
    print(f"\n=== {path.name}: {len(sections)} sections ===")

    kept_total = 0
    for index, section in enumerate(sections):
        print(f"\n--- Section {index + 1} ({len(section)} chars) ---")
        next_kind = SPECIAL_KINDS[index % len(SPECIAL_KINDS)]
        special_kinds = SPECIAL_KINDS if all_kinds else [next_kind]
        previous_section = sections[index - 1] if index > 0 else ""
        cards = evaluate_section(
            card_maker, answer_checker, topic_title_of(path), section, previous_section, special_kinds
        )
        kept_total += len(cards)
    return kept_total


def evaluate_comparison(provider: LLMProvider, path: Path, other_path: Path) -> int:
    """Generate a card that compares two files and return how many were kept: 0 or 1."""
    print(f"\n=== Comparing {path.name} and {other_path.name} ===")
    related_sections = most_related_sections(read_sections(path), read_sections(other_path))
    if related_sections is None:
        print("  These notes have too little in common.")
        return 0

    section, other_section = related_sections
    card = generate_comparison(
        provider, topic_title_of(path), section, topic_title_of(other_path), other_section
    )
    if card is None:
        print("  No card for these notes.")
        return 0
    print_card(card)
    return 1


def evaluate_timeline(card_maker: LLMProvider, path: Path, searches: bool) -> None:
    """Print what the app would find in one file for a timeline, and the questions that come of it. With
    `searches`, the card maker also looks up the missing years, as one tap does.
    """
    print(f"\n=== Timeline of {path.name} ===")
    if searches:
        print(
            "Years that are not in the notes are looked up on the internet, with one search request, which "
            "costs extra."
        )
    topic_title = topic_title_of(path)
    entries = read_timeline(card_maker, topic_title, path.read_text(encoding="utf-8"), known_groups=[])
    if searches:
        add_years_from_the_internet(card_maker, topic_title, entries)

    print("\n--- Found ---")
    for entry in entries:
        link = f" | {entry.web_url}" if entry.web_url else ""
        print(f"  [{entry.kind}] {entry.when_text or 'no year'} | {entry.name} | {entry.group_name}{link}")

    print("\n--- Questions ---")
    questions = questions_about(topic_title, entries, cards=[])
    for _, question in questions:
        print_card(question)

    plural = "" if len(questions) == 1 else "s"
    print(f"\n{len(entries)} things found, {len(questions)} question{plural}.")


def add_years_from_the_internet(
    card_maker: LLMProvider, topic_title: str, entries: list[TimelineEntry]
) -> None:
    things = things_to_look_up(entries)[:MOST_THINGS_IN_A_SEARCH]
    if not things:
        return
    try:
        looked_up = look_up_years(card_maker, topic_title, things, uses_common_era(entries))
    except LLMError as error:
        # As in the app, what was read stays.
        print(f"  NOT LOOKED UP: {error}")
        return
    copy_lookups(entries, looked_up)


def read_sections(path: Path) -> list[str]:
    return split_into_sections(path.read_text(encoding="utf-8"))


def topic_title_of(path: Path) -> str:
    return path.stem.replace("_", " ").title()


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Try card generation with the configured LLM.")
    parser.add_argument(
        "notes", nargs="*", type=Path, help="files with notes; default: every file in samples/"
    )
    parser.add_argument(
        "--all-kinds", action="store_true", help="make a card of every special kind for every section"
    )
    parser.add_argument(
        "--timeline", type=Path, metavar="FILE", help="only read this file for the timeline and its questions"
    )
    parser.add_argument(
        "--search", action="store_true", help="with --timeline: also look up years on the internet"
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    paths = arguments.notes or sorted(SAMPLES_DIR.glob("*.md"))
    if not paths:
        print(f"No sample notes found in {SAMPLES_DIR}.")
        return 1

    settings = get_settings()
    drop_counter = DropCounter()
    for logger in [card_request_logger, fairness_logger, timeline_reading_logger, timeline_logger]:
        logger.setLevel(logging.INFO)
        logger.addHandler(drop_counter)

    try:
        card_maker = get_card_maker(settings)
        answer_checker = get_answer_checker(settings)
        print(f"Provider: {settings.card_maker().description()}.")
        if arguments.timeline:
            searches = arguments.search and settings.can_search_the_web()
            evaluate_timeline(card_maker, arguments.timeline, searches)
            return 0
        print(f"Answer checker: {settings.answer_checker().description()}.")
        kept_total = sum(
            evaluate_file(card_maker, answer_checker, path, arguments.all_kinds) for path in paths
        )
        if len(paths) >= 2:
            kept_total += evaluate_comparison(card_maker, paths[0], paths[1])
    except LLMError as error:
        print(f"\nLLM error: {error}")
        return 1

    print(f"\nKept {kept_total} cards, dropped {drop_counter.dropped} because of a problem.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
