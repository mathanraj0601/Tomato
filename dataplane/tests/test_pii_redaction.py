import json
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from openai import APIConnectionError
from openai.types.chat import ChatCompletion

from app import pii_redaction as pii
from app.routing.completion import complete
from app.routing.registry import MODEL_REGISTRY
from app.routing.transactions import RequestTransactions

CASES = json.loads((Path(__file__).parent / "fixtures/refunds.json").read_text(encoding="utf8"))
EMAIL = "synthetic.person@example.com"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_refunds(case):
    assert pii.redact_pii(case["text"]) == case["expected"]


def test_held_out():
    assert pii.redact_pii("processing statements repeatedly") == "processing statements repeatedly"
    assert pii.redact_pii("Call +91 98765 43210") == "Call <PHONE_NUMBER>"
    assert pii.redact_pii("Mobile: 9876543210") == "Mobile: <PHONE_NUMBER>"
    assert pii.redact_pii("Aadhaar: 2345-6789-0123") == "Aadhaar: <IN_AADHAAR>"
    assert pii.redact_pii(EMAIL, thresholds={"EMAIL_ADDRESS": 1.1}) == EMAIL
    assert pii.redact_pii("") == ""


@pytest.mark.asyncio
async def test_only_user_text_is_masked():
    args = {"name": EMAIL, "list": [EMAIL, 4, True, None]}
    body = {
        "model": "auto",
        "messages": [
            {"role": role, "content": EMAIL} for role in ("user", "developer", "system", "tool", "function", "assistant")
        ] + [
            {"role": "user", "content": [{"type": "text", "text": EMAIL}, {"type": "image_url", "image_url": {"url": EMAIL}}]},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "function": {"name": "send", "arguments": json.dumps(args)}}
            ]},
        ],
        "metadata": {"name": EMAIL},
        "tools": [{"type": "function", "function": {"name": "send", "description": EMAIL}}],
    }
    original = deepcopy(body)
    with patch.object(pii, "detect_pii", wraps=pii.detect_pii) as detect:
        safe, detected = await pii.redact_request(body)
    assert detected
    assert detect.call_count == 2
    assert body == original
    expected = deepcopy(original)
    expected["messages"][0]["content"] = "<EMAIL_ADDRESS>"
    expected["messages"][-2]["content"][0]["text"] = "<EMAIL_ADDRESS>"
    assert safe == expected


@pytest.mark.asyncio
async def test_redaction_before_count_retry_and_fallback(monkeypatch, caplog):
    monkeypatch.setattr("app.routing.model_chain.MAX_RETRIES", 1)
    monkeypatch.setattr("app.routing.model_chain.RETRY_INITIAL_SECONDS", 0)
    monkeypatch.setattr("app.routing.model_chain.RETRY_JITTER_SECONDS", 0)
    primary, backup = Mock(), Mock()
    primary.async_client.create = AsyncMock(side_effect=APIConnectionError(
        request=httpx.Request("POST", "https://example.test")))
    backup.async_client.create = AsyncMock(return_value=ChatCompletion(
        id="test", model="backup", created=1, choices=[], object="chat.completion"))
    entries = {}
    for name, client in [("primary", primary), ("backup", backup)]:
        client.get_num_tokens_from_messages.return_value = 5
        entries[name] = dict(client=client, quality_score=1, max_input_tokens=100,
                             input_price_per_million=1, output_price_per_million=1,
                             cached_input_price_per_million=0, cost_per_request=0)
    history = RequestTransactions("id", "team", "primary", False, perf_counter())
    with patch.dict(MODEL_REGISTRY, entries, clear=True), patch.object(
        pii, "_sanitize", wraps=pii._sanitize
    ) as redact:
        response = await complete({"model": "primary", "messages": [
            {"role": "user", "content": EMAIL}]}, history)
    assert response.status_code == 200
    redact.assert_called_once()
    assert primary.async_client.create.await_count == 2
    for client in (primary, backup):
        assert client.get_num_tokens_from_messages.call_args.args[0][0].content == "<EMAIL_ADDRESS>"
        for call in client.async_client.create.await_args_list:
            assert call.kwargs["messages"][0]["content"] == "<EMAIL_ADDRESS>"
    assert EMAIL not in caplog.text + str(history)


@pytest.mark.asyncio
async def test_failure_blocks_delivery(caplog):
    history = RequestTransactions("id", "team", "auto", True, perf_counter())
    body = {"model": "auto", "stream": True, "messages": [{"role": "user", "content": EMAIL}]}
    with patch("app.routing.completion.invoke_primary") as invoke:
        with patch.object(pii, "detect_pii", side_effect=RuntimeError(EMAIL)):
            response = await complete(body, history)
        assert response.status_code == 503
        assert EMAIL not in caplog.text + response.body.decode()
        body["messages"] = [{"role": "user", "content": [{"type": "text", "text": 42}]}]
        assert (await complete(body, history)).status_code == 400
        invoke.assert_not_called()
    assert not history.attempts


@pytest.mark.asyncio
async def test_stream_uses_redacted_copy():
    history = RequestTransactions("id", "team", "auto", True, perf_counter())
    body = {"model": "auto", "stream": True, "messages": [{"role": "user", "content": EMAIL}]}
    stream = AsyncMock()
    stream.__aiter__.return_value = []
    with patch("app.routing.completion.invoke_primary", return_value=("test", perf_counter(), stream)) as invoke, (
        patch("app.routing.completion.report")
    ):
        response = await complete(body, history)
        assert [part async for part in response.body_iterator] == ["data: [DONE]\n\n"]
        assert invoke.await_args.args[0]["messages"][0]["content"] == "<EMAIL_ADDRESS>"
    assert body["messages"][0]["content"] == EMAIL
