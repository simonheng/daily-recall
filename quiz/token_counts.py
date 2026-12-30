"""The tokens that the card maker and the answer checker use, for the settings page.

They are only out of interest, so a count may be lost: an answer never waits for one.
"""

import logging
import sqlite3
from contextlib import closing
from datetime import date
from functools import partial
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from quiz.llm.base import TokenCounter, ignore_tokens
from quiz.models import ModelRole, TokenCount

logger = logging.getLogger(__name__)

# One statement, so that two counts at the same moment can't overwrite each other.
ADD_TOKENS = """
    INSERT INTO token_counts (role, tokens_read, tokens_written, since) VALUES (?, ?, ?, ?)
    ON CONFLICT (role) DO UPDATE SET
        tokens_read = tokens_read + excluded.tokens_read,
        tokens_written = tokens_written + excluded.tokens_written
"""


def token_counter(database_file: Path | None, role: ModelRole) -> TokenCounter:
    """What a provider of this role calls after each request. A database in memory counts nothing."""
    if database_file is None:
        return ignore_tokens
    return partial(add_tokens, database_file, role)


def add_tokens(database_file: Path, role: ModelRole, read: int, written: int) -> None:
    """Add the tokens of one request to the total of this role. Never raises."""
    if read == 0 and written == 0:
        return
    try:
        # Not a session of the app: its connections wait 5 seconds while another one writes.
        connection = sqlite3.connect(database_file, timeout=0)
        with closing(connection), connection:
            connection.execute(ADD_TOKENS, (role, read, written, date.today().isoformat()))
    except Exception as error:
        # Whatever went wrong: an answer must never be lost over a count, and it may have cost money.
        logger.warning("A count of tokens could not be saved: %s", error)


def load_token_counts(db: Session) -> dict[str, TokenCount]:
    """The counts by role. A role that has none yet is missing."""
    return {count.role: count for count in db.scalars(select(TokenCount))}
