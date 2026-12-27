import os
from pathlib import Path

from dotenv import dotenv_values
from langchain.chat_models import init_chat_model

config = {**dotenv_values(Path(__file__).resolve().parents[2] / ".env", interpolate=False), **os.environ}
GROK_MODEL = config.get("GROK_MODEL") or "grok-4"
LUNA_MODEL = config.get("LUNA_MODEL") or "gpt-6-luna"


def load_model(prefix, name):
    endpoint = config.get(f"{prefix}_ENDPOINT")
    key = config.get(f"{prefix}_API_KEY")
    if not endpoint or not key:
        return None
    return init_chat_model(
        model=name,
        model_provider="azure_ai",
        endpoint=endpoint,
        credential=key,
        max_retries=0,
        use_responses_api=False,
    )
