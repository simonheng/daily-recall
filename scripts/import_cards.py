"""Add hand-written quiz cards from a JSON file to an existing note source.

Usage: uv run python scripts/import_cards.py <source_id> cards.json

The JSON file holds a list of cards:
    [{"kind": "free_text", "question": "...", "answer": "...", "source_quote": "..."},
     {"kind": "multiple_choice", "question": "...", "answer": "...", "choices": ["...", "...", "...", "..."],
      "source_quote": "..."},
     {"kind": "order_events", "question": "...",
      "content": {"events": [{"text": "...", "quote": "..."}, ...]}}]

docs/QUESTION-TYPES.md says under "The JSON of a card" what each kind needs and may leave out. Kinds with
several items have them in "content", with the fields of their class in quiz/question_types/. compare_topics
cards can't be imported, because they need the notes of two topics.

Each card is checked like a generated one: it must be complete, and all its quotes must be copied from the
source's notes. Invalid cards are skipped and reported.
"""

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

# Lets the script import the quiz package when run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quiz.cards.checks import GeneratedCard, InvalidCardError, validate_generated_card  # noqa: E402
from quiz.config import get_settings  # noqa: E402
from quiz.db import init_db, make_engine, make_session_factory, session_scope  # noqa: E402
from quiz.generation.job import make_card  # noqa: E402
from quiz.models import NoteSource, SourceStatus  # noqa: E402
from quiz.question_types.kinds import Kind  # noqa: E402


@dataclass
class ImportResult:
    kept: list[GeneratedCard] = field(default_factory=list)
    # One (card number starting at 1, reason) pair per skipped card.
    dropped: list[tuple[int, str]] = field(default_factory=list)


class CardImportError(Exception):
    """The import cannot run at all, e.g. the source does not exist."""


def import_cards(session_factory: sessionmaker[Session], source_id: int, raw_cards: list) -> ImportResult:
    """Validate the cards against the source's notes, save the valid ones and mark the source as done."""
    result = ImportResult()
    with session_scope(session_factory) as db:
        source = db.get(NoteSource, source_id)
        if source is None:
            raise CardImportError(f"There is no note source with id {source_id}.")

        for number, raw_card in enumerate(raw_cards, start=1):
            try:
                card = check_card(raw_card, source.text)
            except InvalidCardError as problem:
                result.dropped.append((number, str(problem)))
                continue
            db.add(make_card(source, card))
            result.kept.append(card)

        source.status = SourceStatus.DONE
        source.error = ""
    return result


def check_card(raw_card: object, notes: str) -> GeneratedCard:
    """Raises InvalidCardError."""
    if isinstance(raw_card, dict) and raw_card.get("kind") == Kind.COMPARE_TOPICS:
        raise InvalidCardError(
            "compare_topics cards need the notes of two topics, so they can't be imported into one source"
        )
    return validate_generated_card(raw_card, notes)


def read_cards_file(path: Path) -> list:
    try:
        raw_cards = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CardImportError(f"Could not read {path}: {error}") from error
    if not isinstance(raw_cards, list):
        raise CardImportError(f"{path} must contain a JSON list of cards.")
    return raw_cards


def main() -> int:
    if len(sys.argv) != 3 or not sys.argv[1].isdigit():
        print("Usage: uv run python scripts/import_cards.py <source_id> cards.json")
        return 1
    source_id = int(sys.argv[1])

    engine = make_engine(get_settings().database_url)
    init_db(engine)
    try:
        raw_cards = read_cards_file(Path(sys.argv[2]))
        result = import_cards(make_session_factory(engine), source_id, raw_cards)
    except CardImportError as error:
        print(error)
        return 1

    for number, reason in result.dropped:
        print(f"Dropped card {number}: {reason}")
    print(f"Kept {len(result.kept)} cards, dropped {len(result.dropped)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
