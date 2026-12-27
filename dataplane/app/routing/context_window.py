"""Check the selected deployment's token limits before calling the provider."""

import asyncio
import json

from langchain_core.messages import convert_to_messages

from app.routing.registry import MODEL_REGISTRY


class TokenLimitError(ValueError):
    """The requested input or output exceeds a deployment limit."""


class TokenizerUnavailable(Exception):
    """The configured local tokenizer could not count this request."""


def _serialized_tokens(client, value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return client.get_num_tokens(text)


def count_input_tokens(client, body):
    """Estimate the full conversation locally without fetching image URLs."""
    messages = body["messages"]
    try:
        count = client.get_num_tokens_from_messages(
            convert_to_messages(messages), allow_fetching_images=False
        )
    except (NotImplementedError, ValueError, KeyError, TypeError):
        # Some deployment names have a text encoding but no chat framing rules.
        count = _serialized_tokens(client, messages)

    # LangChain's message counter excludes external tool and schema definitions.
    for key in ("tools", "functions", "response_format"):
        if body.get(key):
            count += _serialized_tokens(client, body[key])
    return count


def _requested_output(body, output_limit):
    requested = body.get("max_completion_tokens")
    if requested is None:
        requested = body.get("max_tokens")
    if requested is None:
        return output_limit or 0
    if type(requested) is not int or requested < 1:
        raise TokenLimitError("Output tokens must be a positive integer.")
    return requested


async def validate_context_window(model, body):
    entry = MODEL_REGISTRY[model]
    input_limit = entry.get("max_input_tokens")
    output_limit = entry.get("max_output_tokens")
    window = entry.get("context_window_tokens")

    if input_limit is None and output_limit is None and window is None:
        return

    # Grok shares its entire window between input and output. Only reserve
    # an explicit output budget in that case, leaving at least one reply token.
    default_output = None if output_limit == window else output_limit
    output = _requested_output(body, default_output)
    if output_limit is not None and output > output_limit:
        raise TokenLimitError(
            f"{model} allows at most {output_limit} output tokens. You requested {output}."
        )
    if input_limit is None and window is None:
        return

    try:
        inputs = await asyncio.to_thread(count_input_tokens, entry["client"], body)
    except Exception as exc:
        raise TokenizerUnavailable(f"Cannot count input tokens for {model}.") from exc
    _validate_token_limits(model, inputs, output, input_limit, window)
    return inputs


def _validate_token_limits(model, inputs, output, input_limit, window):
    if input_limit is not None and inputs > input_limit:
        raise TokenLimitError(
            f"Estimated input of {inputs} tokens exceeds the {model} input limit "
            f"of {input_limit}. Shorten the conversation or tool definitions."
        )
    # Even when the client omits an output budget, leave room for a reply.
    reserved = max(output, 1)
    if window is not None and inputs + reserved > window:
        raise TokenLimitError(
            f"The {model} context window is {window} tokens. Estimated input "
            f"({inputs}) plus reserved output ({reserved}) exceeds it. "
            "Shorten the conversation or reduce the output budget."
        )
