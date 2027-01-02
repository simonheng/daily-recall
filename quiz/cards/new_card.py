"""The row of a new card, for every card that is saved."""

from quiz.cards.checks import GeneratedCard
from quiz.models import Card, NoteSource
from quiz.scheduler import new_card_schedule


def make_card(source: NoteSource, generated_card: GeneratedCard, other_source_id: int | None = None) -> Card:
    """A new card from the LLM's output, due right away so it can appear in the next quiz.

    `other_source_id` is only for a card about two topics: the notes of the second one.
    """
    fsrs_state, due = new_card_schedule()
    return Card(
        topic_id=source.topic_id,
        source_id=source.id,
        other_source_id=other_source_id,
        kind=generated_card.kind,
        question=generated_card.question,
        answer=generated_card.answer,
        choices=generated_card.choices,
        content=generated_card.content,
        source_quote=generated_card.source_quote,
        ai_chosen=generated_card.ai_chosen,
        explanation=generated_card.explanation,
        web_url=generated_card.web_url,
        web_title=generated_card.web_title,
        fsrs_state=fsrs_state,
        due=due,
    )
