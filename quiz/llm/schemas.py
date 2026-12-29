"""Small helpers to write the JSON schemas of the LLM's answers.

Only plain objects, lists, texts and booleans: Ollama turns a schema into a grammar and does not support every
JSON-schema feature, such as nested references (which pydantic's own schemas use).
"""

TEXT = {"type": "string"}
YES_OR_NO = {"type": "boolean"}


def one_of(options: list[str]) -> dict:
    return {"type": "string", "enum": options}


def object_with(**properties: dict) -> dict:
    """An object with exactly the given properties, all required. OpenAI accepts no other kind."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def list_of(item_schema: dict, max_items: int) -> dict:
    """A list that may also be empty."""
    return {"type": "array", "items": item_schema, "maxItems": max_items}
