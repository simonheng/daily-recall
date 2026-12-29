"""Try card generation on the sample notes with the configured card maker.

Usage: uv run python scripts/eval_generation.py [--all-kinds] [notes.md ...]

Without file names it uses every file in samples/. For each section it makes multiple-choice and free-text
cards, and one card of a special kind, taking the next kind each time as the app does. With --all-kinds every
section gets a card of every special kind, which takes much longer. With two or more files it also makes a
card that compares the first two.

Prints the cards, every answer that was shortened or could not be, which cards the app would leave out as
small details, and how many cards the checks dropped, so prompt changes can be compared by eye.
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
from quiz.llm.base import LLMError, LLMProvider, get_card_maker  # noqa: E402
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card  # noqa: E402
from quiz.llm.card_requests import logger as card_request_logger  # noqa: E402
from quiz.llm.importance import find_minor_cards  # noqa: E402
from quiz.notes.chunking import split_into_sections  # noqa: E402
from quiz.question_types.registry import SPECIAL_KINDS, TYPES_BY_KIND  # noqa: E402

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


class DropCounter(logging.Handler):
    """Prints what card_requests.py logs about rejected cards and long answers, and counts the rejected."""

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
        items = value if isinstance(value, list) else [value]
        print(f"      {name}:")
        for item in items:
            print(f"        - {' | '.join(item.values()) if isinstance(item, dict) else item}")


def print_indented(label: str, text: str) -> None:
    print(f"      {label}")
    for line in text.splitlines():
        print(f"        {line}")


def print_left_out(provider: LLMProvider, topic_title: str, normal_cards: list[GeneratedCard]) -> None:
    """Print which of a section's normal cards the app would set aside as small details."""
    if not normal_cards:
        return
    try:
        minor_cards = find_minor_cards(provider, topic_title, normal_cards)
    except LLMError as error:
        # As in the app, a failed rating stops nothing: all cards of the section would stay.
        print(f"  NOT RATED: {error}")
        return
    for position, reason in minor_cards.items():
        print(f"  LEFT OUT: {normal_cards[position].question} ({reason})")


def evaluate_section(
    provider: LLMProvider, topic_title: str, section: str, previous_section: str, special_kinds: list[str]
) -> list[GeneratedCard]:
    """Make and print the cards for one section, and return them."""
    cards = list(chain.from_iterable(generate_cards(provider, topic_title, section, previous_section)))
    for card in cards:
        print_card(card)
    print_left_out(provider, topic_title, cards)

    for kind in special_kinds:
        special_card = generate_special_card(provider, kind, topic_title, section)
        if special_card is None:
            print(f"  [{kind}] no card for this section")
            continue
        print_card(special_card)
        cards.append(special_card)
    return cards


def evaluate_file(provider: LLMProvider, path: Path, all_kinds: bool) -> int:
    """Generate cards for every section of one file and return how many were kept."""
    sections = read_sections(path)
    print(f"\n=== {path.name}: {len(sections)} sections ===")

    kept_total = 0
    for index, section in enumerate(sections):
        print(f"\n--- Section {index + 1} ({len(section)} chars) ---")
        next_kind = SPECIAL_KINDS[index % len(SPECIAL_KINDS)]
        special_kinds = SPECIAL_KINDS if all_kinds else [next_kind]
        previous_section = sections[index - 1] if index > 0 else ""
        cards = evaluate_section(provider, topic_title_of(path), section, previous_section, special_kinds)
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
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    paths = arguments.notes or sorted(SAMPLES_DIR.glob("*.md"))
    if not paths:
        print(f"No sample notes found in {SAMPLES_DIR}.")
        return 1

    settings = get_settings()
    drop_counter = DropCounter()
    card_request_logger.setLevel(logging.INFO)
    card_request_logger.addHandler(drop_counter)

    try:
        provider = get_card_maker(settings)
        print(f"Provider: {settings.card_maker().description()}.")
        kept_total = sum(evaluate_file(provider, path, arguments.all_kinds) for path in paths)
        if len(paths) >= 2:
            kept_total += evaluate_comparison(provider, paths[0], paths[1])
    except LLMError as error:
        print(f"\nLLM error: {error}")
        return 1

    print(f"\nKept {kept_total} cards, dropped {drop_counter.dropped} because of a problem.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
