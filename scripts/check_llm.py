"""Check whether the models from .env work, and say in plain words what to do if one does not.

Usage: uv run python scripts/check_llm.py

It checks that each model can be reached, that Ollama has it, and that it can do its work on a small built-in
example: the answer checker grades an answer, and a card maker of its own makes a card. With Claude, the
example is sent to Anthropic. The API key is never printed.
"""

import sys
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

# Lets the script import the quiz package when run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quiz.cards.checks import GeneratedCard  # noqa: E402
from quiz.config import Settings, get_settings  # noqa: E402
from quiz.llm.base import LLMError, LLMProvider, get_answer_checker, get_card_maker  # noqa: E402
from quiz.llm.card_requests import generate_cards  # noqa: E402
from quiz.llm.grading import Grade, grade_answer  # noqa: E402
from quiz.llm.ollama import OllamaProvider  # noqa: E402

EXAMPLE_TOPIC = "Meditations"
EXAMPLE_NOTES = (
    "Marcus Aurelius says that other people can't harm him. Harm comes from our own judgement, not from "
    'what others do. Remove the judgement "I have been harmed" and the harm is gone.'
)


def check_answer_checker(settings: Settings, provider: LLMProvider) -> bool:
    """Run all checks and print what they find. True if the model is ready to check answers."""
    if settings.answer_checker().provider == "mock":
        if settings.uses_two_models():
            print("There is nothing to check.")
        else:
            print("LLM_PROVIDER is mock, so the app uses no LLM at all. To use one, see docs/SETUP-LLM.md.")
        return True

    try:
        if isinstance(provider, OllamaProvider):
            check_ollama_model(provider)
        print("Asking for a test grade. The first time can take a while, because the model has to start up.")
        grade = grade_example(provider)
    except LLMError as error:
        print(f"PROBLEM: {error}")
        return False

    print(f"OK: the test answer was graded as {grade.verdict!r}, with this feedback: {grade.feedback}")
    if grade.verdict != "correct":
        print("NOTE: that answer is right, so this model may grade too strictly. Consider another model.")
    if not settings.uses_two_models():
        print("The LLM is ready to use.")
    return True


def check_card_maker(settings: Settings, provider: LLMProvider) -> bool:
    """Run all checks and print what they find. True if the model is ready to make cards."""
    if settings.card_maker().provider == "mock":
        print("There is nothing to check.")
        return True

    try:
        if isinstance(provider, OllamaProvider):
            check_ollama_model(provider)
        print("Asking for a test card. The first time can take a while, because the model has to start up.")
        card = first_example_card(provider)
    except LLMError as error:
        print(f"PROBLEM: {error}")
        return False

    if card is None:
        # The model works: one small example can also simply give nothing.
        print("NOTE: the model made no usable card from the example. Consider another model.")
    else:
        print(f"OK: it made a card, with this question: {card.question}")
    return True


def check_ollama_model(provider: OllamaProvider) -> None:
    """Raises LLMError when Ollama can't be reached or does not have the model."""
    installed_models = provider.installed_models()
    print(f"OK: Ollama answers at {provider.base_url}.")

    # Ollama lists a model without a tag, such as "mistral", as "mistral:latest".
    full_name = provider.model if ":" in provider.model else f"{provider.model}:latest"
    if full_name not in installed_models:
        raise LLMError(
            f"This Ollama does not have the model {provider.model}. "
            f"Run this on the computer with Ollama: ollama pull {provider.model}\n"
            f"Models it does have: {', '.join(installed_models) or 'none'}"
        )
    print(f"OK: the model {provider.model} is there.")


def grade_example(provider: LLMProvider) -> Grade:
    """Let the LLM grade a right answer in other words than the expected one."""
    return grade_answer(
        provider,
        question="Why does Marcus Aurelius say that other people can't harm him?",
        expected_answer="Because harm comes from our own judgement, not from what others do.",
        source_quote='Remove the judgement "I have been harmed" and the harm is gone.',
        user_answer="Because he is only harmed if he himself decides that he is.",
    )


def first_example_card(provider: LLMProvider) -> GeneratedCard | None:
    """The first good card from the example, or None. Stops there, as every further card can cost requests."""
    for cards in generate_cards(provider, EXAMPLE_TOPIC, EXAMPLE_NOTES):
        if cards:
            return cards[0]
    return None


def check_model(
    settings: Settings,
    get_model: Callable[[Settings], LLMProvider],
    check: Callable[[Settings, LLMProvider], bool],
) -> bool:
    """Make the model of one role and check it. Some problems, such as a missing key, show at once."""
    try:
        provider = get_model(settings)
    except LLMError as error:
        print(f"PROBLEM: {error}")
        return False
    return check(settings, provider)


def check_both_models(settings: Settings) -> bool:
    print(f"The model that makes the cards: {settings.card_maker().description()}.")
    maker_is_ready = check_model(settings, get_card_maker, check_card_maker)
    print(f"\nThe model that checks your answers: {settings.answer_checker().description()}.")
    checker_is_ready = check_model(settings, get_answer_checker, check_answer_checker)

    is_ready = maker_is_ready and checker_is_ready
    print("\nBoth models are ready to use." if is_ready else "\nNot ready yet: see PROBLEM above.")
    return is_ready


def describe_settings(settings: Settings) -> str:
    match settings.llm_provider:
        case "ollama":
            return f"Checking Ollama at {settings.ollama_url} with the model {settings.ollama_model}."
        case "anthropic":
            return f"Checking the Claude API with the model {settings.anthropic_model}."
        case _:
            return "Checking the LLM settings."


def settings_problems(error: ValidationError) -> list[str]:
    """What is wrong with the settings, in plain words and without any value: one could be the API key."""
    problems = {}
    for details in error.errors():
        if details["type"] == "value_error":
            # A check of our own, which names the settings itself.
            problems[""] = str(details["ctx"]["error"])
        else:
            # A setting with two allowed forms is refused twice. The first time says it all.
            setting = str(details["loc"][0]).upper()
            problems.setdefault(setting, f"{setting}: {details['msg']}.")
    return list(problems.values())


def main() -> int:
    try:
        settings = get_settings()
    except ValidationError as error:
        for problem in settings_problems(error):
            print(f"PROBLEM: {problem}")
        return 1

    if settings.uses_two_models():
        is_ready = check_both_models(settings)
    else:
        # One model does both, so grading an answer shows that it works.
        print(describe_settings(settings))
        is_ready = check_model(settings, get_answer_checker, check_answer_checker)
    return 0 if is_ready else 1


if __name__ == "__main__":
    sys.exit(main())
