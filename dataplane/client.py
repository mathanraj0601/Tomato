import os
from time import perf_counter

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model

load_dotenv(interpolate=False)

PROMPT = "Write a ten-word story about tomatoes."


def gateway_model(name: str):
    key = os.getenv("TOMATO_API_KEY")
    if not key:
        raise SystemExit("Set TOMATO_API_KEY in dataplane/.env to your team API key.")
    return init_chat_model(
        model=name,
        model_provider="openai",
        base_url=os.getenv("TOMATO_BASE_URL") or "http://127.0.0.1:18080/v1",
        use_responses_api=False,
        api_key=key,
        max_retries=0,
    )


def ask(name: str, *, stream: bool):
    model = gateway_model(name)
    print(f"\n{name} (stream={stream})", flush=True)
    if stream:
        started = perf_counter()
        first = None
        count = 0
        for chunk in model.stream(PROMPT):
            text = chunk.text
            if not text:
                continue
            last = perf_counter()
            if first is None:
                first = last
            count += 1
            print(text, end="", flush=True)
        if first is None:
            print("Stream ended without text.")
        else:
            print(f"\n{count} text chunks | first text after {first - started:.2f}s"
                  f" | first to last {(last - first) * 1000:.1f} ms")
    else:
        print(model.invoke(PROMPT).text)


def ask_with_tool(name: str):
    from langchain.messages import HumanMessage
    from langchain.tools import tool

    @tool
    def multiply(a: int, b: int) -> int:
        """Multiply two integers."""
        return a * b

    print(f"\n{name} (tool=multiply)", flush=True)
    model = gateway_model(name)
    messages = [HumanMessage(content="Use the multiply tool to calculate 25 × 48.")]
    response = model.bind_tools(
        [multiply], tool_choice="multiply", reasoning_effort="none"
    ).invoke(messages)
    if not response.tool_calls:
        raise RuntimeError("The model did not request the multiply tool.")

    messages.append(response)
    for call in response.tool_calls:
        if call["name"] != multiply.name:
            raise ValueError("Unexpected tool requested.")
        result = multiply.invoke(call)
        print(f"multiply({call['args']}) returned {result.content}", flush=True)
        messages.append(result)

    print(model.invoke(messages).text)


if __name__ == "__main__":
    ask(os.environ["GROK_MODEL"], stream=True)
    ask(os.environ["LUNA_MODEL"], stream=False)
    ask_with_tool(os.environ["LUNA_MODEL"])
    ask("cheapest", stream=False)
    ask("speed", stream=True)
    ask("quality", stream=False)
