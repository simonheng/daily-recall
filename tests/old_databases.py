"""The tables and rows of databases made before "book" became "topic", as SQL.

They keep the old names on purpose: the tests convert them. Also the way back to older versions.
"""

from datetime import date, timedelta

# What version 5 added. Without it a database of now is one of version 4.
WITHOUT_TIMELINE = [
    "DROP TABLE timeline_entries",
    "ALTER TABLE topics DROP COLUMN years_error",
    "ALTER TABLE note_sources DROP COLUMN timeline_status",
    "ALTER TABLE note_sources DROP COLUMN timeline_error",
]
BACK_TO_VERSION_4 = [*WITHOUT_TIMELINE, "PRAGMA user_version = 4"]

# What version 4 added. Without it a database of now is one of version 3.
WITHOUT_CATEGORIES = "ALTER TABLE topics DROP COLUMN categories"
BACK_TO_VERSION_3 = [*WITHOUT_TIMELINE, WITHOUT_CATEGORIES, "PRAGMA user_version = 3"]

# What the search on the internet added to version 2, before that number was published.
BEFORE_THE_WEB_SEARCH = [
    "ALTER TABLE cards DROP COLUMN web_url",
    "ALTER TABLE cards DROP COLUMN web_title",
    "ALTER TABLE note_sources DROP COLUMN ai_chosen",
    "ALTER TABLE note_sources DROP COLUMN nothing_left",
    # Not of the web search: the tokens came with version 3, so no database from before has them.
    "DROP TABLE token_counts",
    # Nor the categories, which came with version 4, or the timeline, with version 5.
    WITHOUT_CATEGORIES,
    *WITHOUT_TIMELINE,
]

# What version 2 added. Without it a database of now is one of version 1.
BACK_TO_VERSION_1 = [
    *BEFORE_THE_WEB_SEARCH,
    "ALTER TABLE cards DROP COLUMN ai_chosen",
    "ALTER TABLE cards DROP COLUMN explanation",
    "ALTER TABLE preferences DROP COLUMN ai_chosen_on",
    "PRAGMA user_version = 1",
]

# The tables exactly as the first version created them.
FIRST_VERSION_TABLES = [
    """
    CREATE TABLE books (
        id INTEGER NOT NULL,
        title VARCHAR(300) NOT NULL,
        author VARCHAR(200) NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id)
    )
    """,
    """
    CREATE TABLE study_days (
        day DATE NOT NULL,
        cards_reviewed INTEGER NOT NULL,
        PRIMARY KEY (day)
    )
    """,
    """
    CREATE TABLE note_sources (
        id INTEGER NOT NULL,
        book_id INTEGER NOT NULL,
        name VARCHAR(300) NOT NULL,
        text TEXT NOT NULL,
        status VARCHAR(20) NOT NULL,
        sections_total INTEGER NOT NULL,
        sections_done INTEGER NOT NULL,
        error TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(book_id) REFERENCES books (id)
    )
    """,
    """
    CREATE TABLE cards (
        id INTEGER NOT NULL,
        book_id INTEGER NOT NULL,
        source_id INTEGER NOT NULL,
        kind VARCHAR(20) NOT NULL,
        question TEXT NOT NULL,
        answer TEXT NOT NULL,
        choices JSON,
        source_quote TEXT NOT NULL,
        fsrs_state TEXT NOT NULL,
        due DATETIME NOT NULL,
        review_count INTEGER NOT NULL,
        suspended BOOLEAN NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(book_id) REFERENCES books (id),
        FOREIGN KEY(source_id) REFERENCES note_sources (id)
    )
    """,
    "CREATE INDEX ix_cards_due ON cards (due)",
    """
    CREATE TABLE reviews (
        id INTEGER NOT NULL,
        card_id INTEGER NOT NULL,
        rating INTEGER NOT NULL,
        answer_text TEXT NOT NULL,
        reviewed_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(card_id) REFERENCES cards (id)
    )
    """,
]

# A book with a flashcard that was reviewed twice and a multiple-choice card that was reviewed once.
FIRST_VERSION_ROWS = [
    "INSERT INTO books VALUES (1, 'Assyria', 'Eckart Frahm', '2026-12-01 10:00:00.000000')",
    """
    INSERT INTO note_sources
    VALUES (1, 1, 'Assyria.pages', 'Some notes.', 'done', 1, 1, '', '2026-12-01 10:00:00.000000')
    """,
    """
    INSERT INTO cards
    VALUES (1, 1, 1, 'flashcard', 'Who was Ashur?', 'A god and a city.', 'null', 'the god Ashur',
            '{"card_id": 1}', '2026-12-20 08:30:00.000000', 2, 0, '2026-12-01 10:00:00.000000')
    """,
    """
    INSERT INTO cards
    VALUES (2, 1, 1, 'multiple_choice', 'Which city fell in 612 BC?', 'Nineveh',
            '["Nineveh", "Ur", "Uruk", "Babylon"]', 'Nineveh fell in 612 BC',
            '{"card_id": 2}', '2026-12-21 08:30:00.000000', 1, 0, '2026-12-01 10:00:00.000000')
    """,
    "INSERT INTO reviews VALUES (1, 1, 1, '', '2026-12-02 08:00:00.000000')",
    "INSERT INTO reviews VALUES (2, 1, 3, '', '2026-12-05 08:00:00.000000')",
    "INSERT INTO reviews VALUES (3, 2, 3, 'Nineveh', '2026-12-05 08:01:00.000000')",
    "INSERT INTO study_days VALUES ('2026-12-05', 2)",
]

# The tables of the last version that still said "book", as it created them for a new database.
BEFORE_TOPICS_TABLES = [
    """
    CREATE TABLE books (
        id INTEGER NOT NULL,
        title VARCHAR(300) NOT NULL,
        author VARCHAR(200) NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id)
    )
    """,
    """
    CREATE TABLE study_days (
        day DATE NOT NULL,
        cards_reviewed INTEGER NOT NULL,
        PRIMARY KEY (day)
    )
    """,
    """
    CREATE TABLE daily_quizzes (
        day DATE NOT NULL,
        card_ids JSON NOT NULL,
        cards_done INTEGER NOT NULL,
        PRIMARY KEY (day)
    )
    """,
    """
    CREATE TABLE preferences (
        id INTEGER NOT NULL,
        questions_per_day INTEGER NOT NULL,
        switched_off_kinds JSON NOT NULL,
        PRIMARY KEY (id)
    )
    """,
    """
    CREATE TABLE note_sources (
        id INTEGER NOT NULL,
        book_id INTEGER NOT NULL,
        name VARCHAR(300) NOT NULL,
        text TEXT NOT NULL,
        status VARCHAR(20) NOT NULL,
        sections_total INTEGER NOT NULL,
        sections_done INTEGER NOT NULL,
        error TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(book_id) REFERENCES books (id)
    )
    """,
    """
    CREATE TABLE cards (
        id INTEGER NOT NULL,
        book_id INTEGER NOT NULL,
        source_id INTEGER NOT NULL,
        other_source_id INTEGER,
        kind VARCHAR(20) NOT NULL,
        question TEXT NOT NULL,
        answer TEXT NOT NULL,
        choices JSON,
        content JSON,
        source_quote TEXT NOT NULL,
        fsrs_state TEXT NOT NULL,
        due DATETIME NOT NULL,
        review_count INTEGER NOT NULL,
        suspended BOOLEAN NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(book_id) REFERENCES books (id),
        FOREIGN KEY(source_id) REFERENCES note_sources (id),
        FOREIGN KEY(other_source_id) REFERENCES note_sources (id)
    )
    """,
    "CREATE INDEX ix_cards_due ON cards (due)",
    """
    CREATE TABLE reviews (
        id INTEGER NOT NULL,
        card_id INTEGER NOT NULL,
        rating INTEGER NOT NULL,
        answer_text TEXT NOT NULL,
        reviewed_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(card_id) REFERENCES cards (id)
    )
    """,
]

# The comparison, card 2, is the next question of the quiz in before_topics_rows().
COMPARISON_CARD_ID = 2


def before_topics_rows(today: date) -> list[str]:
    """Something in every table: two books, a comparison of them, two study days in a row up to yesterday,
    and a quiz of `today` with 1 of 3 cards done."""
    yesterday = today - timedelta(days=1)
    day_before = today - timedelta(days=2)
    return [
        "INSERT INTO books VALUES (1, 'Meditations', 'Marcus Aurelius', '2026-12-01 10:00:00.000000')",
        "INSERT INTO books VALUES (2, 'The Republic', '', '2026-12-02 10:00:00.000000')",
        """
        INSERT INTO note_sources
        VALUES (1, 1, 'Pasted notes', 'Virtue is enough.', 'done', 1, 1, '', '2026-12-01 10:00:00.000000')
        """,
        """
        INSERT INTO note_sources
        VALUES (2, 2, 'republic.md', 'Justice is harmony.', 'failed', 2, 1, 'No model.',
                '2026-12-02 10:00:00.000000')
        """,
        """
        INSERT INTO cards
        VALUES (1, 1, 1, NULL, 'multiple_choice', 'What is enough?', 'Virtue',
                '["Virtue", "Money", "Fame", "Luck"]', NULL, 'Virtue is enough.', '{"card_id": 1}',
                '2026-12-20 08:30:00.000000', 2, 0, '2026-12-01 10:00:00.000000')
        """,
        """
        INSERT INTO cards
        VALUES (2, 1, 1, 2, 'compare_books', 'What makes a good life?', 'Virtue, or harmony.', NULL,
                '{"other_quote": "Justice is harmony."}', 'Virtue is enough.', '{"card_id": 2}',
                '2026-12-21 08:30:00.000000', 1, 0, '2026-12-02 10:00:00.000000')
        """,
        """
        INSERT INTO cards
        VALUES (3, 2, 2, NULL, 'free_text', 'What is justice?', 'Harmony.', NULL, NULL,
                'Justice is harmony.', '{"card_id": 3}', '2026-12-22 08:30:00.000000', 0, 0,
                '2026-12-02 10:00:00.000000')
        """,
        """
        INSERT INTO cards
        VALUES (4, 2, 2, NULL, 'free_text', 'A removed question?', 'Yes.', NULL, NULL,
                'Justice is harmony.', '{"card_id": 4}', '2026-12-23 08:30:00.000000', 1, 1,
                '2026-12-02 10:00:00.000000')
        """,
        "INSERT INTO reviews VALUES (1, 1, 3, 'Virtue', '2026-12-05 08:00:00.000000')",
        "INSERT INTO reviews VALUES (2, 2, 1, 'No idea', '2026-12-05 08:01:00.000000')",
        "INSERT INTO reviews VALUES (3, 4, 3, '', '2026-12-05 08:02:00.000000')",
        f"INSERT INTO study_days VALUES ('{day_before}', 2)",
        f"INSERT INTO study_days VALUES ('{yesterday}', 1)",
        f"INSERT INTO daily_quizzes VALUES ('{today}', '[1, {COMPARISON_CARD_ID}, 3]', 1)",
        """INSERT INTO preferences VALUES (1, 7, '["compare_books", "defend_view"]')""",
    ]
