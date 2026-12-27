
from app.routing.models import GROK_MODEL, LUNA_MODEL, config, load_model


def configured_rpm(prefix):
    value = config.get(f"{prefix}_RPM")
    return int(value) if value and value.isdecimal() and int(value) > 0 else None

# Microsoft Foundry token limits for Chat Completions.

MODEL_REGISTRY = {
    GROK_MODEL: {
        "provider": config.get("GROK_PROVIDER") or "grok",
        "budget_output_cap": int(config.get("GROK_BUDGET_OUTPUT_CAP") or 1024),
        "rpm": configured_rpm("GROK"),
        "client": None,
        "max_input_tokens": 500_000,
        "max_output_tokens": 500_000,
        "context_window_tokens": 500_000,
        "quality_score": None,
        "supports_tool_calling": True,
        "supports_streaming": True,
        "tpm": 10000,
        "default_latency_ms": 800,
        "cost_per_request": 0.0,
        "input_price_per_million": 2.00,
        "output_price_per_million": 6.00,
        "cached_input_price_per_million": 0.50,
    },
    LUNA_MODEL: {
        # Luna Chat Completions requires reasoning disabled with function tools.
        "tool_reasoning_effort": "none" if LUNA_MODEL == "gpt-6-luna" else None,
        "provider": config.get("LUNA_PROVIDER") or "luna",
        "budget_output_cap": int(config.get("LUNA_BUDGET_OUTPUT_CAP") or 1024),
        "rpm": configured_rpm("LUNA"),
        "client": None,
        "max_input_tokens": 922_000,
        "max_output_tokens": 128_000,
        "context_window_tokens": 1_050_000,
        "quality_score": None,
        "supports_tool_calling": True,
        "supports_streaming": True,
        "tpm": 10000,
        "default_latency_ms": 1200,
        "cost_per_request": 0.0,
        "input_price_per_million": 0.10,
        "output_price_per_million": 0.50,
        "cached_input_price_per_million": 0.01,
    }
}

def initialize_models():
    for prefix, name in (("GROK", GROK_MODEL), ("LUNA", LUNA_MODEL)):
        MODEL_REGISTRY[name]["client"] = load_model(prefix, name)


async def close_models():
    for name in (GROK_MODEL, LUNA_MODEL):
        entry = MODEL_REGISTRY.get(name)
        if entry and entry["client"] is not None:
            client = entry["client"]
            entry["client"] = None
            await client.root_async_client.close()
            client.root_client.close()


def provider_names():
    return sorted({entry.get("provider", name) for name, entry in MODEL_REGISTRY.items()
                   if entry["client"] is not None})
