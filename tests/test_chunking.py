from quiz.notes.chunking import split_into_sections


def paragraph(word: str, length: int) -> str:
    """A paragraph of roughly `length` characters made of sentences."""
    sentence = f"{word} is a sentence. "
    return (sentence * (length // len(sentence) + 1))[:length].strip()


def test_empty_text_gives_no_sections():
    assert split_into_sections("") == []
    assert split_into_sections("  \n\n  ") == []


def test_short_text_is_one_section():
    assert split_into_sections("Virtue is the only good.\n\nThe rest is indifferent.") == [
        "Virtue is the only good.\n\nThe rest is indifferent."
    ]


def test_paragraphs_are_packed_up_to_the_target_size():
    paragraphs = [paragraph(f"P{number}", 400) for number in range(6)]

    sections = split_into_sections("\n\n".join(paragraphs), target_chars=1000)

    assert len(sections) == 3
    assert sections[0] == f"{paragraphs[0]}\n\n{paragraphs[1]}"
    # No paragraph is lost or cut.
    assert "\n\n".join(sections) == "\n\n".join(paragraphs)


def test_heading_starts_a_new_section_once_half_full():
    text = f"{paragraph('Intro', 600)}\n\n# Book II\n\n{paragraph('Second', 200)}"

    sections = split_into_sections(text, target_chars=1000)

    assert len(sections) == 2
    assert sections[1].startswith("# Book II\n")


def test_heading_does_not_split_a_nearly_empty_section():
    text = f"{paragraph('Intro', 100)}\n\n# Book II\n\n{paragraph('Second', 100)}"

    assert len(split_into_sections(text, target_chars=1000)) == 1


def test_heading_stays_with_its_paragraph_when_the_section_is_full():
    text = f"{paragraph('First', 450)}\n\n## Chapter\n\n{paragraph('Next', 450)}"

    sections = split_into_sections(text, target_chars=500)

    assert sections[-1].startswith("## Chapter\n")
    assert not sections[0].endswith("## Chapter")


def test_heading_without_blank_line_still_starts_a_paragraph():
    text = f"{paragraph('Intro', 600)}\n# Book II\n{paragraph('Second', 200)}"

    sections = split_into_sections(text, target_chars=1000)

    assert sections[1].startswith("# Book II\n")


def test_hashtag_is_not_a_heading():
    text = f"{paragraph('Intro', 600)}\n\n#stoicism is a tag\n\n{paragraph('More', 100)}"

    assert len(split_into_sections(text, target_chars=1000)) == 1


def test_long_paragraph_is_split_between_sentences():
    long_paragraph = paragraph("Kant", 2500)

    sections = split_into_sections(long_paragraph, target_chars=1000)

    assert len(sections) == 3
    for section in sections:
        assert len(section) <= 1000
        assert section.endswith(".")
