from quiz.question_types.kinds import Kind


def test_kind_values_are_the_stored_ones():
    assert [kind.value for kind in Kind] == [
        "multiple_choice",
        "order_events",
        "match_pairs",
        "timeline_order",
        "same_time",
        "sort_groups",
        "spot_mistake",
        "free_text",
        "who_am_i",
        "compare_topics",
        "defend_view",
    ]
