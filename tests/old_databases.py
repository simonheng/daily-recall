"""The tables and rows of databases made by older versions of the app, as SQL, and the way back to them."""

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

# The tables exactly as the first published version created them, the oldest that the app updates.
FIRST_VERSION_TABLES = [
    """
    CREATE TABLE topics (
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
        topic_id INTEGER NOT NULL,
        name VARCHAR(300) NOT NULL,
        text TEXT NOT NULL,
        status VARCHAR(20) NOT NULL,
        sections_total INTEGER NOT NULL,
        sections_done INTEGER NOT NULL,
        error TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(topic_id) REFERENCES topics (id)
    )
    """,
    """
    CREATE TABLE cards (
        id INTEGER NOT NULL,
        topic_id INTEGER NOT NULL,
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
        FOREIGN KEY(topic_id) REFERENCES topics (id),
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

# Something in every table: a topic with a free-text card that was reviewed twice and a multiple-choice card
# that was reviewed once.
FIRST_VERSION_ROWS = [
    "INSERT INTO topics VALUES (1, 'Assyria', 'Eckart Frahm', '2026-12-01 10:00:00.000000')",
    """
    INSERT INTO note_sources
    VALUES (1, 1, 'Assyria.pages', 'Some notes.', 'done', 1, 1, '', '2026-12-01 10:00:00.000000')
    """,
    """
    INSERT INTO cards
    VALUES (1, 1, 1, NULL, 'free_text', 'Who was Ashur?', 'A god and a city.', 'null', NULL, 'the god Ashur',
            '{"card_id": 1}', '2026-12-20 08:30:00.000000', 2, 0, '2026-12-01 10:00:00.000000')
    """,
    """
    INSERT INTO cards
    VALUES (2, 1, 1, NULL, 'multiple_choice', 'Which city fell in 612 BC?', 'Nineveh',
            '["Nineveh", "Ur", "Uruk", "Babylon"]', NULL, 'Nineveh fell in 612 BC',
            '{"card_id": 2}', '2026-12-21 08:30:00.000000', 1, 0, '2026-12-01 10:00:00.000000')
    """,
    "INSERT INTO reviews VALUES (1, 1, 1, '', '2026-12-02 08:00:00.000000')",
    "INSERT INTO reviews VALUES (2, 1, 3, '', '2026-12-05 08:00:00.000000')",
    "INSERT INTO reviews VALUES (3, 2, 3, 'Nineveh', '2026-12-05 08:01:00.000000')",
    "INSERT INTO study_days VALUES ('2026-12-05', 2)",
    "INSERT INTO daily_quizzes VALUES ('2026-12-05', '[1, 2]', 2)",
    """INSERT INTO preferences VALUES (1, 5, '["defend_view"]')""",
]
