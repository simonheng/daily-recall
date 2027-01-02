"""Database tables, which all modules share.

A change to a table that is already in use also needs a step in quiz/migrations.py. Every change to the
tables needs a higher DATABASE_VERSION there.
"""

from datetime import date, datetime
from enum import IntEnum, StrEnum

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, false, true
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from quiz.quiz_days import utc_now


class Base(DeclarativeBase):
    pass


class Topic(Base):
    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    author: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # What the topic is about, as names of quiz/categories.py.
    categories: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # Why the last search for the years that its timeline is missing failed.
    years_error: Mapped[str] = mapped_column(Text, default="", server_default="")

    sources: Mapped[list["NoteSource"]] = relationship(back_populates="topic", cascade="all, delete-orphan")
    cards: Mapped[list["Card"]] = relationship(back_populates="topic", cascade="all, delete-orphan")

    @property
    def notes(self) -> list["NoteSource"]:
        """The sources that hold notes, oldest first: without the special one of the AI-chosen cards."""
        notes = [source for source in self.sources if not source.ai_chosen]
        return sorted(notes, key=lambda source: source.id)


class SourceStatus(StrEnum):
    """The values of NoteSource.status."""

    PENDING = "pending"
    GENERATING = "generating"
    DONE = "done"
    FAILED = "failed"


class TimelineStatus(StrEnum):
    """The values of NoteSource.timeline_status: how far reading notes for the timeline is."""

    UNREAD = ""
    READING = "reading"
    READ = "read"


class NoteSource(Base):
    """One batch of notes for a topic: a paste or an uploaded file, with its extracted text."""

    __tablename__ = "note_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    # The uploaded file name, or "Pasted notes".
    name: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=SourceStatus.PENDING)
    sections_total: Mapped[int] = mapped_column(Integer, default=0)
    sections_done: Mapped[int] = mapped_column(Integer, default=0)
    # Last problem during generation, shown to the user. Empty when all went well.
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # The one source per topic that holds its AI-chosen cards, with an empty text. It is not notes: see
    # Topic.notes.
    ai_chosen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Only for that source: the last search found nothing that the topic did not have yet.
    nothing_left: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # A value of TimelineStatus. Only for notes of a topic with a timeline does it ever change.
    timeline_status: Mapped[str] = mapped_column(String(20), default=TimelineStatus.UNREAD, server_default="")
    # Why the last reading for the timeline did not get to these notes. Empty when all went well.
    timeline_error: Mapped[str] = mapped_column(Text, default="", server_default="")

    topic: Mapped[Topic] = relationship(back_populates="sources")
    cards: Mapped[list["Card"]] = relationship(
        back_populates="source", foreign_keys="Card.source_id", cascade="all, delete-orphan"
    )
    # Cards about two topics, made for another one, with these notes as their second source: comparisons and
    # questions between timelines. Deleting either source deletes the card.
    comparison_cards: Mapped[list["Card"]] = relationship(
        back_populates="other_source", foreign_keys="Card.other_source_id", cascade="all"
    )
    # What the last reading of these notes for the timeline found, in the order it was read.
    timeline_entries: Mapped[list["TimelineEntry"]] = relationship(
        cascade="all, delete-orphan", order_by="TimelineEntry.id"
    )


class TimelineKind(StrEnum):
    """The values of TimelineEntry.kind: what its years mean."""

    RULED = "ruled"  # When a person ruled.
    LIVED = "lived"  # When a person was born and died.
    WORKED = "worked"  # When a person was active.
    EVENT = "event"
    PERIOD = "period"  # An empire, a dynasty or an age.


class YearPrecision(StrEnum):
    """The values of TimelineEntry.precision."""

    YEAR = "year"
    ABOUT = "about"
    CENTURY = "century"


class TimelineEntry(Base):
    """A person, event or period that notes are about, with its years; see quiz/timeline.py."""

    __tablename__ = "timeline_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("note_sources.id"))
    kind: Mapped[str] = mapped_column(String(20))
    # What a person has in common with others, such as "Kings of England". Empty for events and periods.
    group_name: Mapped[str] = mapped_column(String(200), default="")
    name: Mapped[str] = mapped_column(String(300))
    # The time in the words of the notes, or of the app for years from the internet. Empty without a year.
    when_text: Mapped[str] = mapped_column(Text, default="")
    # Years before Christ are negative. Both are None without a year, and the end also while it is unknown.
    start_year: Mapped[int | None] = mapped_column(Integer, default=None)
    end_year: Mapped[int | None] = mapped_column(Integer, default=None)
    precision: Mapped[str] = mapped_column(String(20), default=YearPrecision.YEAR)
    # The passage of the notes that says it. For years from the internet it only names the thing.
    quote: Mapped[str] = mapped_column(Text)
    # Only for years that are not from the notes: the page that says them, with its title.
    web_url: Mapped[str] = mapped_column(Text, default="", server_default="")
    web_title: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Its years were asked of a search, with or without a result, so they are not asked again.
    looked_up: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Card(Base):
    __tablename__ = "cards"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("note_sources.id"))
    # Only for a card about two topics, a comparison or a question between timelines: the notes of the other
    # one. Null for all other cards.
    other_source_id: Mapped[int | None] = mapped_column(ForeignKey("note_sources.id"), default=None)
    # A value of quiz.question_types.kinds.Kind.
    kind: Mapped[str] = mapped_column(String(20))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    # Only for multiple choice and same_time: four options, one of which equals `answer`.
    choices: Mapped[list[str] | None] = mapped_column(JSON, default=None)
    # What the kind needs besides question and answer; read it with load_content() in quiz/question_types/.
    # Null for multiple_choice, free_text and defend_view.
    content: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)
    # The passage of the notes this card was made from. Several quotes are joined by line breaks. Empty only
    # for an AI-chosen card.
    source_quote: Mapped[str] = mapped_column(Text)

    # Spaced-repetition state, as JSON produced by quiz.scheduler.
    fsrs_state: Mapped[str] = mapped_column(Text)
    due: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # A card that has never been reviewed is "new".
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    # Removed by the user: kept in the database, never shown in quizzes.
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    # Set aside while cards were made, as a small detail or because of its question: in no quiz until the user
    # puts it back. `suspended` is what the user chose with Remove; this the user never chose. The default in
    # the database is for older versions of the app, which don't know the column.
    set_aside: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Only for a card set aside because of its question: an answer that may be right too, from the model's own
    # knowledge. Empty means a small detail, so there is no column for the reason, and cards set aside before
    # are details by themselves.
    other_answer: Mapped[str] = mapped_column(Text, default="", server_default="")
    # The "* AI-chosen" mark on the page: something on the card is from the internet, not from the notes. That
    # can be the whole fact, and then `source_quote` is empty, or only years of a timeline question, with
    # links in `content`. `is_web_fact` tells the two apart.
    ai_chosen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Only for an AI-chosen card: why the fact matters.
    explanation: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Only for an AI-chosen card: the page that says the fact, with its title. Not "source_...", which means
    # notes here.
    web_url: Mapped[str] = mapped_column(Text, default="", server_default="")
    web_title: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    topic: Mapped[Topic] = relationship(back_populates="cards")
    source: Mapped[NoteSource] = relationship(back_populates="cards", foreign_keys=[source_id])
    other_source: Mapped[NoteSource | None] = relationship(
        back_populates="comparison_cards", foreign_keys=[other_source_id]
    )
    reviews: Mapped[list["Review"]] = relationship(back_populates="card", cascade="all, delete-orphan")

    @property
    def is_active(self) -> bool:
        """Neither removed by the user nor set aside."""
        return not self.suspended and not self.set_aside

    @property
    def is_web_fact(self) -> bool:
        """The whole fact is from the internet, as on the cards of "Generate 5 questions"."""
        return self.web_url != ""


# The same rules as Card.is_active and Card.is_web_fact, for queries: .where(*ACTIVE_CARDS)
ACTIVE_CARDS = (Card.suspended.is_(False), Card.set_aside.is_(False))
WEB_FACT_CARDS = (Card.web_url != "",)
# Set aside while cards were made, and not removed by the user since.
LEFT_OUT_CARDS = (Card.set_aside.is_(True), Card.suspended.is_(False))


class Rating(IntEnum):
    """The values of Review.rating, as used by FSRS."""

    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id"))
    rating: Mapped[int] = mapped_column(Integer)
    # What the user typed or chose. Can be empty.
    answer_text: Mapped[str] = mapped_column(Text, default="")
    # What the LLM said about a typed answer. Empty for tap questions, and for answers from before this was
    # saved.
    feedback: Mapped[str] = mapped_column(Text, default="", server_default="")
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    card: Mapped[Card] = relationship(back_populates="reviews")


class StudyDay(Base):
    """A quiz day (see quiz/quiz_days.py) on which the daily session was finished. Streaks count these."""

    __tablename__ = "study_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    cards_reviewed: Mapped[int] = mapped_column(Integer, default=0)


class DailyQuiz(Base):
    """The quiz of one quiz day, shared by all devices. A second quiz on the same day takes its place."""

    __tablename__ = "daily_quizzes"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    # In the order they are asked. The list is fixed when the quiz starts, so cards made or due meanwhile do
    # not make it longer. A card can be removed or deleted meanwhile; it is skipped then. SQLAlchemy does not
    # notice a change inside the list.
    card_ids: Mapped[list[int]] = mapped_column(JSON)
    # How many cards are behind us: answered, or skipped.
    cards_done: Mapped[int] = mapped_column(Integer, default=0)

    @property
    def is_finished(self) -> bool:
        return self.cards_done >= len(self.card_ids)

    @property
    def current_card_id(self) -> int:
        """Only for a quiz that is not finished."""
        return self.card_ids[self.cards_done]

    @property
    def position(self) -> int:
        """1-based number of the card being shown, for "Card 3 of 10"."""
        return min(self.cards_done + 1, len(self.card_ids))

    @property
    def total(self) -> int:
        return len(self.card_ids)


class Preferences(Base):
    """What the user chose on the settings page. One row at most; see quiz/preferences.py."""

    __tablename__ = "preferences"

    id: Mapped[int] = mapped_column(primary_key=True)
    questions_per_day: Mapped[int] = mapped_column(Integer)
    # The kinds that are off, not the ones that are on, so a kind added to the app later starts switched on.
    switched_off_kinds: Mapped[list[str]] = mapped_column(JSON)
    # A name from quiz.preferences.COLOR_SCHEMES.
    color_scheme: Mapped[str] = mapped_column(String(20), server_default="violet")
    # Whether AI-chosen cards are asked.
    ai_chosen_on: Mapped[bool] = mapped_column(Boolean, server_default=true())


class ModelRole(StrEnum):
    """The values of TokenCount.role: the two jobs a model has."""

    CARD_MAKER = "card_maker"
    ANSWER_CHECKER = "answer_checker"


class TokenCount(Base):
    """The tokens used for one job since its first count. A row per role, once something was counted; see
    quiz/token_counts.py.
    """

    __tablename__ = "token_counts"

    role: Mapped[str] = mapped_column(String(20), primary_key=True)
    tokens_read: Mapped[int] = mapped_column(Integer)
    tokens_written: Mapped[int] = mapped_column(Integer)
    # The local date of the first count.
    since: Mapped[date] = mapped_column(Date)
