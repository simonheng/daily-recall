"""Sort into groups: four to six statements, each with a button for each of the two or three groups."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, list_of, object_with
from quiz.notes.texts import contains_words
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

SORT_GROUPS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 4 to 6 statements that the reader sorts into 2 or 3 groups, such as two schools, two
peoples, or causes and consequences.
- "question": says what to sort.
- "groups": the names of the groups.
- "statements": each statement has:
  - "text": the statement in a few words, without the name of any group.
  - "group": the group it belongs to, copied exactly from "groups". It fits only this group.
  - "quote": the sentence of the notes that says so.

Every group has at least one statement. If the notes do not describe 2 groups with 4 statements in total,
answer {"cards": []}.
""",
    example_notes=(
        "The Epicureans saw pleasure as the goal of life and stayed out of politics. The Stoics held that "
        "only virtue is good and saw public service as a duty."
    ),
    example_cards=[
        {
            "question": "Who thought this: the Epicureans or the Stoics?",
            "content": {
                "groups": ["Epicureans", "Stoics"],
                "statements": [
                    {
                        "text": "Pleasure is the goal of life",
                        "group": "Epicureans",
                        "quote": "The Epicureans saw pleasure as the goal of life",
                    },
                    {
                        "text": "Only virtue is good",
                        "group": "Stoics",
                        "quote": "The Stoics held that only virtue is good",
                    },
                    {
                        "text": "Stay out of politics",
                        "group": "Epicureans",
                        "quote": "and stayed out of politics",
                    },
                    {
                        "text": "Public service is a duty",
                        "group": "Stoics",
                        "quote": "and saw public service as a duty",
                    },
                ],
            },
        }
    ],
    card_schema=object_with(
        question=TEXT,
        content=object_with(
            groups=list_of(TEXT, max_items=3),
            statements=list_of(object_with(text=TEXT, group=TEXT, quote=TEXT), max_items=6),
        ),
    ),
)


class Statement(BaseModel):
    text: CleanText
    # The name of the group it belongs to, exactly as in SortGroups.groups.
    group: CleanText
    quote: CleanText


class SortGroups(PlacementQuestion):
    kind = Kind.SORT_GROUPS
    label = "Sort into groups"
    special_prompt = SORT_GROUPS_PROMPT
    # Several statements can go into one group.
    choices_can_repeat = True

    groups: list[CleanText] = Field(min_length=2, max_length=3)
    statements: list[Statement] = Field(min_length=4, max_length=6)

    @model_validator(mode="after")
    def check_groups_and_statements(self) -> "SortGroups":
        require_all_different(self.groups, "The groups must all be different.")
        statement_texts = [statement.text for statement in self.statements]
        require_all_different(statement_texts, "The statements must all be different.")

        used_groups = {statement.group for statement in self.statements}
        if used_groups != set(self.groups):
            raise ValueError("Every statement needs one of the groups, and every group needs a statement.")
        return self

    def quotes(self) -> list[str]:
        return [statement.quote for statement in self.statements]

    def with_quotes(self, quotes: list[str]) -> "SortGroups":
        statements = [
            Statement(text=statement.text, group=statement.group, quote=quote)
            for statement, quote in zip(self.statements, quotes, strict=True)
        ]
        return SortGroups(groups=self.groups, statements=statements)

    def solution(self) -> str:
        """One line per group: "Stoics: Virtue is the only good; Public life is a duty"."""
        lines = []
        for group in self.groups:
            texts = [statement.text for statement in self.statements if statement.group == group]
            lines.append(f"{group}: {'; '.join(texts)}")
        return "\n".join(lines)

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        # The name of any group, its own or another one, gives the answer away.
        for statement in self.statements:
            if any(contains_words(statement.text, group) for group in self.groups):
                return "a statement contains the name of a group"
        return ""

    def editable_texts(self) -> dict[str, str]:
        groups = {f"Group {number}": group for number, group in enumerate(self.groups, start=1)}
        statements = {
            f"Statement {number}": statement.text for number, statement in enumerate(self.statements, start=1)
        }
        return groups | statements

    def with_texts(self, texts: dict[str, str]) -> "SortGroups":
        """Statements move along when their group gets a new name."""
        new_names = {group: texts[f"Group {number}"] for number, group in enumerate(self.groups, start=1)}
        statements = [
            Statement(
                text=texts[f"Statement {number}"], group=new_names[statement.group], quote=statement.quote
            )
            for number, statement in enumerate(self.statements, start=1)
        ]
        return SortGroups(groups=list(new_names.values()), statements=statements)

    # A place is a statement, and a choice is a group.

    def place_texts(self) -> list[str]:
        return [statement.text for statement in self.statements]

    def choice_texts(self) -> list[str]:
        return self.groups

    def right_placements(self) -> list[int]:
        return [self.groups.index(statement.group) for statement in self.statements]
