"""Sort into groups: four to six statements, each with a button for each of the two or three groups."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with
from quiz.notes.texts import contains_words
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

SORT_GROUPS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 4 to 6 statements that the reader sorts into 2 or 3 groups.

First look for 2 or 3 things of the same sort that the notes compare or set against each other, such as two
schools, two peoples, two kings, or causes and consequences. The notes must say at least 2 things about each.
Most notes do not have this. Then answer {"cards": []}.
- "groups_are": what every group is, such as "school of thought". It must be true of each group.
- "question": asks which group each statement belongs to.
- "groups": the names of the groups.
- "statements": each statement has:
  - "text": the statement in a few words, without the name of any group.
  - "group": the group it belongs to, copied exactly from "groups". It is clearly wrong for the other groups.
  - "quote": the sentence of the notes that says so.
""",
    example_notes=(
        "The Epicureans saw pleasure as the goal of life and stayed out of politics. The Stoics held that "
        "only virtue is good and saw public service as a duty."
    ),
    example_cards=[
        {
            "groups_are": "school of philosophy",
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
    # "groups_are" is never stored: writing it first makes the model think about what the groups are.
    card_schema=object_with(
        groups_are=TEXT,
        question=TEXT,
        content=object_with(
            groups=list_of(TEXT, max_items=3),
            statements=list_of(object_with(text=TEXT, group=TEXT, quote=TEXT), max_items=6),
        ),
    ),
)

SORT_GROUPS_CHECK = PuzzleCheckPrompt(
    instructions="""\
The reader sees the statements and puts each one in the right group.
- "groups_are": for each group, what it is, in one or two words, such as "king", "people", "school" or
  "period".
- "also_fit": the statements that the notes, or common sense, also make true of another group than the
  intended one.
- "reason": one short sentence.
- "good": true only if the groups are of the same sort and clearly different, and each statement fits one
  group only.""",
    schema=object_with(
        groups_are=list_of(TEXT, max_items=3),
        also_fit=list_of(TEXT, max_items=6),
        reason=TEXT,
        good=YES_OR_NO,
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
    puzzle_check = SORT_GROUPS_CHECK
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

    def puzzle_text(self, answer: str) -> str:
        groups = ", ".join(self.groups)
        statements = "\n".join(f"- {statement.text} -> {statement.group}" for statement in self.statements)
        return f"Groups: {groups}\nStatements and their intended group:\n{statements}"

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
