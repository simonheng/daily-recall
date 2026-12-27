"""Split notes into sections of roughly equal size, so the LLM gets one manageable piece at a time.

Sections end on heading and paragraph boundaries where possible. A paragraph that is too long on its own is
split between sentences.
"""

import re

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
MARKDOWN_HEADING = re.compile(r"#{1,6}\s")


def split_into_sections(text: str, target_chars: int = 1500) -> list[str]:
    """Split text into sections of about `target_chars` characters.

    A new section starts when the next block would make the current one too long, or at a heading once the
    current section is at least half full. Headings stay attached to the paragraph that follows them.
    """
    sections: list[str] = []
    current_blocks: list[str] = []
    current_length = 0

    for block in split_into_blocks(text, target_chars):
        would_be_too_long = current_length + len(block) > target_chars
        is_good_heading_break = is_heading(block) and current_length >= target_chars / 2

        if current_blocks and (would_be_too_long or is_good_heading_break):
            sections.append(join_blocks(current_blocks))
            current_blocks = []
            current_length = 0

        current_blocks.append(block)
        current_length += len(block)

    if current_blocks:
        sections.append(join_blocks(current_blocks))
    return sections


def split_into_blocks(text: str, target_chars: int) -> list[str]:
    """Paragraphs of the text, with headings joined to their paragraph and long paragraphs cut up."""
    blocks: list[str] = []
    for paragraph in join_headings_to_next_paragraph(split_into_paragraphs(text)):
        if len(paragraph) <= target_chars:
            blocks.append(paragraph)
        else:
            blocks.extend(split_long_paragraph(paragraph, target_chars))
    return blocks


def split_into_paragraphs(text: str) -> list[str]:
    """Split on blank lines. A heading line always starts a paragraph of its own."""
    paragraphs: list[str] = []
    current_lines: list[str] = []

    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        starts_new_paragraph = not stripped or is_heading(stripped)
        if starts_new_paragraph and current_lines:
            paragraphs.append("\n".join(current_lines))
            current_lines = []
        if stripped:
            current_lines.append(stripped)

    if current_lines:
        paragraphs.append("\n".join(current_lines))
    return paragraphs


def join_headings_to_next_paragraph(paragraphs: list[str]) -> list[str]:
    """Merge a paragraph that is only a heading into the paragraph after it."""
    joined: list[str] = []
    pending_heading = ""

    for paragraph in paragraphs:
        if is_heading(paragraph) and "\n" not in paragraph:
            pending_heading = f"{pending_heading}\n{paragraph}" if pending_heading else paragraph
            continue
        if pending_heading:
            paragraph = f"{pending_heading}\n{paragraph}"
            pending_heading = ""
        joined.append(paragraph)

    if pending_heading:
        joined.append(pending_heading)
    return joined


def split_long_paragraph(paragraph: str, target_chars: int) -> list[str]:
    """Cut a paragraph between sentences into pieces up to `target_chars`, unless one sentence is longer."""
    pieces: list[str] = []
    current = ""

    for sentence in SENTENCE_END.split(paragraph):
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= target_chars:
            current = f"{current} {sentence}"
        else:
            pieces.append(current)
            current = sentence

    if current:
        pieces.append(current)
    return pieces


def is_heading(text: str) -> bool:
    """A Markdown heading such as '# Book II' or '## The Stoics'."""
    return MARKDOWN_HEADING.match(text) is not None


def join_blocks(blocks: list[str]) -> str:
    return "\n\n".join(blocks)
