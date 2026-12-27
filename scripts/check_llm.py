"""Check whether the LLM from .env works, and say in plain words what to do if it does not.

Usage: uv run python scripts/check_llm.py

It checks that the LLM can be reached, that Ollama has the model, and that the LLM can grade a small built-in
example. With Claude, that example is sent to Anthropic. The API key is never printed.
"""

import sys
from pathlib import Path

# Lets the script import the quiz package when run from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quiz.config import Settings, get_settings  # noqa: E402
from quiz.llm.base import LLMError, LLMProvider, get_provider  # noqa: E402
from quiz.llm.grading import Grade, grade_answer  # noqa: E402
from quiz.llm.ollama import OllamaProvider  # noqa: E402


def check_llm(settings: Settings, provider: LLMProvider) -> bool:
    """Run all checks and print what they find. True if the LLM is ready to use."""
    if settings.llm_provider == "mock":
        print("LLM_PROVIDER is mock, so the app uses no LLM at all. To use one, see docs/SETUP-LLM.md.")
        return True

    try:
        if isinstance(provider, OllamaProvider):
            check_ollama_model(provider)
        print("Asking for a test grade. The first time can take a while, because the model has to start up.")
        grade = grade_example(provider)
    except LLMError as error:
        print(f"PROBLEM: {without_api_key(str(error), settings)}")
        return False

    print(f"OK: the test answer was graded as {grade.verdict!r}, with this feedback: {grade.feedback}")
    if grade.verdict != "correct":
        print("NOTE: that answer is right, so this model may grade too strictly. Consider another model.")
    print("The LLM is ready to use.")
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


def without_api_key(message: str, settings: Settings) -> str:
    if not settings.anthropic_api_key:
        return message
    return message.replace(settings.anthropic_api_key, "[API key]")


def describe_settings(settings: Settings) -> str:
    match settings.llm_provider:
        case "ollama":
            return f"Checking Ollama at {settings.ollama_url} with the model {settings.ollama_model}."
        case "anthropic":
            return f"Checking the Claude API with the model {settings.anthropic_model}."
        case _:
            return "Checking the LLM settings."


def main() -> int:
    settings = get_settings()
    print(describe_settings(settings))
    try:
        provider = get_provider(settings)
    except LLMError as error:
        print(f"PROBLEM: {error}")
        return 1
    return 0 if check_llm(settings, provider) else 1


if __name__ == "__main__":
    sys.exit(main())
