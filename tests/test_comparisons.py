from quiz.generation.comparisons import most_related_sections, uncommon_words

STOIC_DUTY = "The emperor should do his duty. Justice and duty matter more than fame or power."
STOIC_RETREAT = "Retreat into your own soul, the quietest place. Judgements disturb the soul, not things."
PLATO_JUSTICE = "In a just city everyone does their duty. Justice keeps power away from those who want fame."
PLATO_CAVE = "Prisoners in a cave see shadows on the wall and take them for real things."


def test_finds_the_pair_that_shares_the_most_uncommon_words():
    sections = [STOIC_RETREAT, STOIC_DUTY]
    other_sections = [PLATO_CAVE, PLATO_JUSTICE]

    assert most_related_sections(sections, other_sections) == (STOIC_DUTY, PLATO_JUSTICE)


def test_none_when_nothing_meaningful_is_shared():
    assert most_related_sections([STOIC_RETREAT], [PLATO_CAVE]) is None


def test_common_words_do_not_count():
    first = "There were many people who would never have thought about these other things themselves."
    second = "These people would have thought that many other things were never there themselves."

    assert most_related_sections([first], [second]) is None


def test_none_when_a_topic_has_no_sections():
    assert most_related_sections([], [PLATO_CAVE]) is None
    assert most_related_sections([STOIC_DUTY], []) is None


def test_words_that_are_everywhere_count_less_than_rare_ones():
    everywhere = "Empire, emperor, province, legion and senate."
    sections = [everywhere, "Tariffs on grain, harbour taxes and merchant guilds."]
    other_sections = [
        everywhere + " Roads.",
        everywhere + " Walls.",
        everywhere + " Coins.",
        "Merchant guilds paid tariffs and harbour fees for grain.",
    ]

    assert most_related_sections(sections, other_sections) == (sections[1], other_sections[3])


def test_uncommon_words_ignore_case_plurals_short_and_common_words():
    assert uncommon_words("The Empires of 612 BC would fall; an EMPIRE falls.") == {"empire", "fall"}
