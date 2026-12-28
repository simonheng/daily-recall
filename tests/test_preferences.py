import pytest
from sqlalchemy import func, select

from quiz.models import Preferences
from quiz.preferences import (
    COLOR_SCHEMES,
    PreferencesError,
    load_color_scheme,
    load_preferences,
    save_preferences,
)
from quiz.question_types.kinds import Kind

ALL_KINDS = [Kind.MULTIPLE_CHOICE, Kind.ORDER_EVENTS, Kind.FREE_TEXT]


def test_without_saved_settings_there_are_ten_questions_of_every_type(db):
    preferences = load_preferences(db)

    assert (preferences.questions_per_day, preferences.switched_off_kinds) == (10, [])


def test_saved_settings_are_loaded_again(db):
    save_preferences(db, "15", [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT], ALL_KINDS, "violet")

    preferences = load_preferences(db)
    assert (preferences.questions_per_day, preferences.switched_off_kinds) == (15, [Kind.ORDER_EVENTS])


def test_saving_again_replaces_the_earlier_settings(db):
    save_preferences(db, "15", [Kind.FREE_TEXT], ALL_KINDS, "violet")
    save_preferences(db, "5", ALL_KINDS, ALL_KINDS, "violet")

    preferences = load_preferences(db)
    assert (preferences.questions_per_day, preferences.switched_off_kinds) == (5, [])
    assert db.scalar(select(func.count(Preferences.id))) == 1


@pytest.mark.parametrize("questions_per_day", ["0", "51", "-3", "2.5", "ten", ""])
def test_a_wrong_number_is_refused_and_changes_nothing(db, questions_per_day):
    save_preferences(db, "15", ALL_KINDS, ALL_KINDS, "violet")

    with pytest.raises(PreferencesError, match="from 1 to 50"):
        save_preferences(db, questions_per_day, ALL_KINDS, ALL_KINDS, "violet")

    assert load_preferences(db).questions_per_day == 15


def test_at_least_one_question_type_must_be_chosen(db):
    with pytest.raises(PreferencesError, match="at least one"):
        save_preferences(db, "10", [], ALL_KINDS, "violet")


def test_without_saved_settings_the_colour_scheme_is_violet(db):
    assert load_color_scheme(db) == "violet"


@pytest.mark.parametrize("color_scheme", COLOR_SCHEMES)
def test_a_saved_colour_scheme_is_loaded_again(db, color_scheme):
    save_preferences(db, "10", ALL_KINDS, ALL_KINDS, color_scheme)

    assert load_color_scheme(db) == color_scheme


@pytest.mark.parametrize("color_scheme", ["pink", ""])
def test_an_unknown_colour_scheme_is_refused_and_changes_nothing(db, color_scheme):
    save_preferences(db, "15", ALL_KINDS, ALL_KINDS, "ocean")

    with pytest.raises(PreferencesError, match="colour scheme"):
        save_preferences(db, "5", ALL_KINDS, ALL_KINDS, color_scheme)

    assert (load_preferences(db).questions_per_day, load_color_scheme(db)) == (15, "ocean")


def test_an_unknown_colour_scheme_in_the_database_counts_as_violet(db):
    db.add(Preferences(id=1, questions_per_day=10, switched_off_kinds=[], color_scheme="pink"))
    db.flush()

    assert load_color_scheme(db) == "violet"
    # Reading does not change what is saved.
    assert load_preferences(db).color_scheme == "pink"
