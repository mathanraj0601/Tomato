import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletion, ChatCompletionChunk

from app.routing.registry import MODEL_REGISTRY
from .gateway import app
from app.routing.router_log import logger
from app.routing.request_helper import request_summary


USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 20,
    "total_tokens": 120,
    "prompt_tokens_details": {"cached_tokens": 40},
}
MODEL = next(iter(MODEL_REGISTRY))


class RequestTests(unittest.TestCase):
    def test_cost_and_latency(self):
        rates = {
            "input_price_per_million": 2,
            "cached_input_price_per_million": 0.5,
            "output_price_per_million": 6,
            "cost_per_request": 0.01,
        }
        with patch.dict(MODEL_REGISTRY, {"test": rates}), patch(
            "app.routing.request_helper.perf_counter", return_value=11.5
        ):
            for data in [USAGE, {"usage": USAGE}, {"usage_metadata": {
                "input_tokens": 100, "output_tokens": 20,
                "input_token_details": {"cache_read": 40},
            }}]:
                result = request_summary("id", "test", data, 10)
                self.assertEqual(result["input_tokens"], 60)
                self.assertEqual(result["total_cost_usd"], Decimal("0.01026"))
                self.assertEqual(result["latency_ms"], 1500)
            self.assertIsNone(request_summary("id", "test", None, 10)["total_cost_usd"])

    def test_normal_and_streamed_usage(self):
        fields = dict(id="test", created=1, model=MODEL, choices=[], usage=USAGE)
        completion = ChatCompletion(object="chat.completion", **fields)
        final = ChatCompletionChunk(object="chat.completion.chunk", **fields)
        text = ChatCompletionChunk(
            id="test", created=1, model=MODEL, object="chat.completion.chunk",
            choices=[{"index": 0, "delta": {"content": "Hello"}}],
        )
        for stream, include in [(False, False), (True, False), (True, True)]:
            client = AsyncMock()
            client.get_num_tokens_from_messages = Mock(return_value=3)
            chunks = AsyncMock()
            chunks.__aiter__.return_value = [text, final]
            client.async_client.create.return_value = chunks if stream else completion
            body = {"model": MODEL, "messages": [], "stream": stream}
            if include:
                body["stream_options"] = {"include_usage": True}
            with patch.dict(MODEL_REGISTRY[MODEL], {"client": client}), self.assertLogs(
                logger, "INFO"
            ) as logs, patch("app.routes.chat.finish_request") as update:
                response = TestClient(app).post("/v1/chat/completions", json=body)
            update.assert_awaited_once()
            row = update.await_args.args[1].attempts[0]
            self.assertEqual(row.stream, stream)
            self.assertEqual(row.status, "completed")
            self.assertEqual(row.request_id, response.headers["X-Request-ID"])
            self.assertEqual((row.input_tokens, row.cached_input_tokens, row.output_tokens), (60, 40, 20))
            self.assertIsNotNone(row.total_cost_usd)
            self.assertEqual(response.status_code, 200)
            reports = [line for line in logs.output if "total_cost_usd=" in line]
            self.assertEqual(len(reports), 1)
            self.assertIn(response.headers["X-Request-ID"], reports[0])
            self.assertIn("cached_input_tokens=40", reports[0])
            if stream:
                self.assertTrue(client.async_client.create.call_args.kwargs["stream_options"]["include_usage"])
                self.assertIn("Hello", response.text)
                self.assertEqual('"usage"' in response.text, include)
                self.assertTrue(response.text.endswith("data: [DONE]\n\n"))
