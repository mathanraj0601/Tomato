import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
import httpx
from openai import APIConnectionError, APIStatusError
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletion

from .gateway import app
from app.routing.request_context import RequestContext
from app.routing.routing_policy import MODEL_REGISTRY, config, rank_models, resolve_model


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(MODEL_REGISTRY, clear=True))
        self.enterContext(patch.dict(config, AUTO_ROUTING_POLICY="quality"))
        for name, rate, latency in [("Fast", 2, 50), ("Cheap", 1, 90)]:
            MODEL_REGISTRY[name] = dict(
                client=AsyncMock(), supports_streaming=True, supports_tool_calling=True,
                default_latency_ms=latency, quality_score=None, cost_per_request=0,
                input_price_per_million=rate, output_price_per_million=rate,
                cached_input_price_per_million=0,
            )

    def test_selection(self):
        self.assertEqual(resolve_model("Fast"), "Fast")
        self.assertEqual(resolve_model("ChEaPeSt"), "Cheap")
        self.assertEqual(resolve_model("SPEED"), "Fast")
        MODEL_REGISTRY["Fast"]["last_latency_ms"] = 100
        self.assertEqual(resolve_model("speed"), "Fast")
        with patch("app.routing.routing_policy.get_last_latency_ms", side_effect={"Fast": 100, "Cheap": 90}.get):
            self.assertEqual(resolve_model("speed"), "Cheap")
        with patch("app.routing.routing_policy.get_cost_per_request", side_effect={"Fast": 0, "Cheap": 1}.get):
            self.assertEqual(resolve_model("cheapest"), "Fast")
        self.assertEqual(resolve_model("quality"), "Fast")
        MODEL_REGISTRY["Cheap"]["quality_score"] = 8
        self.assertEqual(resolve_model("AUTO"), "Cheap")
        MODEL_REGISTRY["Fast"]["quality_score"] = 9
        self.assertEqual(resolve_model("Quality"), "Fast")
        config["AUTO_ROUTING_POLICY"] = "Cheapest"
        self.assertEqual(resolve_model("auto"), "Cheap")
        MODEL_REGISTRY["Cheap"]["supports_streaming"] = False
        self.assertEqual(resolve_model("auto", stream=True), "Fast")
        MODEL_REGISTRY["Fast"]["client"] = None
        with self.assertRaises(ValueError):
            resolve_model("speed", stream=True)

    def test_custom_items_and_fallback(self):
        items = {"Custom": MODEL_REGISTRY["Fast"]}.items()
        self.assertEqual(resolve_model("speed", items), "Custom")
        self.assertEqual(resolve_model("cheapest", items), "Custom")
        self.assertEqual(resolve_model("Missing", items), "Missing")
        request_context = RequestContext(is_fallback=True)
        self.assertEqual(resolve_model("Missing", items, request_context=request_context), "Custom")
        self.assertEqual(resolve_model("Cheap", request_context=request_context), "Cheap")
        with self.assertRaises(ValueError):
            resolve_model("Missing", [], request_context=request_context)

    def test_concurrent_completions_keep_separate_retry_state(self):
        both_started = asyncio.Barrier(2)
        seen = set()

        async def complete(model, messages):
            prompt = messages[0]["content"]
            if prompt not in seen:
                seen.add(prompt)
                await asyncio.wait_for(both_started.wait(), timeout=5)
                raise APIConnectionError(request=httpx.Request("POST", "https://example.test"))
            return ChatCompletion(id=prompt, created=1, model=model, object="chat.completion", choices=[])

        MODEL_REGISTRY["Fast"]["client"].async_client.create.side_effect = complete
        with TestClient(app) as client, ThreadPoolExecutor(2) as pool, self.assertLogs(
            "uvicorn.error.router", "WARNING"
        ) as logs:
            requests = [
                pool.submit(client.post, "/v1/chat/completions", json={
                    "model": "Fast", "messages": [{"role": "user", "content": prompt}]
                }) for prompt in ("first", "second")
            ]
            responses = [request.result() for request in requests]

        self.assertEqual([r.json()["id"] for r in responses], ["first", "second"])
        ids = {r.headers["X-Request-ID"] for r in responses}
        self.assertEqual(len(ids), 2)
        retries = [line for line in logs.output if "retry=" in line]
        self.assertEqual(len(retries), 2)
        for request_id in ids:
            self.assertTrue(any("model=Fast retry=1/2" in line and
                                line.endswith(f"request_id={request_id}\n") for line in retries))

    def test_primary_retries_without_switching(self):
        first = MODEL_REGISTRY["Fast"]["client"].async_client.create
        first.side_effect = APIConnectionError(request=httpx.Request("POST", "https://example.test"))
        with self.assertLogs("uvicorn.error.router", "WARNING") as logs:
            response = TestClient(app).post(
                "/v1/chat/completions", json={"model": "speed", "messages": [], "fallback": False}
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(first.await_count, 3)
        first.assert_awaited_with(model="Fast", messages=[])
        MODEL_REGISTRY["Cheap"]["client"].async_client.create.assert_not_awaited()
        retries = [line for line in logs.output if "retry=" in line]
        self.assertEqual(len(retries), 2)
        for number, line in enumerate(retries, 1):
            self.assertIn(f"model=Fast retry={number}/2", line)
            self.assertIn(response.headers["X-Request-ID"], line)
            self.assertIn("delay_s=", line)

    def test_fallback_after_retries(self):
        rank = self.enterContext(patch("app.routing.routing_policy.rank_models", wraps=rank_models))
        # Registry order puts Slow before Cheap, but speed routing should prefer Cheap.
        slow = AsyncMock()
        MODEL_REGISTRY["Slow"] = {**MODEL_REGISTRY["Fast"], "client": slow, "default_latency_ms": 150}
        MODEL_REGISTRY["Cheap"] = MODEL_REGISTRY.pop("Cheap")
        first = MODEL_REGISTRY["Fast"]["client"].async_client.create
        first.side_effect = APIConnectionError(request=httpx.Request("POST", "https://example.test"))
        second = MODEL_REGISTRY["Cheap"]["client"].async_client.create
        second.return_value = ChatCompletion(
            id="ok", created=1, model="Cheap", object="chat.completion", choices=[],
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        )
        with self.assertLogs("uvicorn.error.router", "INFO") as logs, patch(
            "app.routes.chat.finish_request"
        ) as updates:
            response = TestClient(app).post(
                "/v1/chat/completions", json={"model": "speed", "messages": []},
                headers={"X-Team-ID": "untrusted"},
            )
        self.assertEqual(rank.call_count, 2)
        self.assertEqual(set(rank.call_args.args[1]), {"Cheap", "Slow"})
        slow.async_client.create.assert_not_called()
        updates.assert_awaited_once()
        rows = updates.await_args.args[1].attempts
        self.assertEqual(len({row.attempt_id for row in rows}), 4)
        self.assertEqual({row.request_id for row in rows}, {response.headers["X-Request-ID"]})
        self.assertEqual({row.team_id for row in rows}, {"team-a"})
        self.assertEqual([row.status for row in rows], ["failed"] * 3 + ["completed"])
        self.assertEqual([row.model_name for row in rows], ["Fast"] * 3 + ["Cheap"])
        self.assertTrue(rows[-1].is_fallback)
        self.assertEqual(rows[-1].output_tokens, 20)
        self.assertTrue(all(row.ended_at and row.attempt_latency_ms >= 0 for row in rows))
        self.assertEqual(response.json()["model"], "Cheap")
        self.assertEqual(first.await_count, 3)
        second.assert_awaited_once_with(model="Cheap", messages=[])
        for number in (1, 2, 3):
            self.assertTrue(any(f"Attempt {number}/3 failed" in line for line in logs.output))
        self.assertTrue(any("Fallback | model=Cheap | Attempt 1/1 succeeded" in line for line in logs.output))
        for line in logs.output:
            self.assertTrue(line.endswith(f"request_id={response.headers['X-Request-ID']}\n"))
        self.assertIn("total_cost_usd=0.00012", logs.output[-1])
        self.assertNotIn("last_latency_ms", MODEL_REGISTRY["Fast"])
        self.assertIn("last_latency_ms", MODEL_REGISTRY["Cheap"])

    def test_status_retry_filter(self):
        create = MODEL_REGISTRY["Fast"]["client"].async_client.create
        request = httpx.Request("POST", "https://example.test")
        def failure(status):
            return APIStatusError("failed", response=httpx.Response(status, request=request), body={})

        success = ChatCompletion(id="ok", created=1, model="Fast", object="chat.completion", choices=[])
        create.side_effect = [failure(400), failure(429), success]
        client = TestClient(app)
        body = {"model": "Fast", "messages": [], "fallback": True}
        url = "/v1/chat/completions"
        self.assertEqual(client.post(url, json=body).status_code, 400)
        self.assertEqual(create.await_count, 1)
        self.assertEqual(client.post(url, json=body).status_code, 200)
        self.assertEqual(create.await_count, 3)
        MODEL_REGISTRY["Cheap"]["client"].async_client.create.assert_not_awaited()

    def test_routing_errors_reach_caller(self):
        client = TestClient(app)
        for entry in MODEL_REGISTRY.values():
            entry["client"] = None
        for model, status, message in [
            ("Missing", 503, "No configured model supports this request."),
            ("Fast", 503, "Set the model endpoint and API key in .env."),
            ("speed", 503, "No configured model supports this request."),
        ]:
            with self.subTest(model=model):
                response = client.post("/v1/chat/completions", json={"model": model, "messages": []})
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["error"]["message"], message)

    def test_forwarding(self):
        entry = MODEL_REGISTRY["Cheap"]
        create = entry["client"].async_client.create
        create.return_value = ChatCompletion(
            id="test", created=1, model="Cheap", object="chat.completion", choices=[]
        )
        client = TestClient(app)
        response = client.post("/v1/chat/completions", json={"model": "CHEAPEST", "messages": []})
        self.assertEqual(response.status_code, 200)
        create.assert_awaited_once_with(model="Cheap", messages=[])
        self.assertIn("last_latency_ms", entry)
        MODEL_REGISTRY["Fast"]["client"].async_client.create.return_value = ChatCompletion(
            id="fast", created=1, model="Fast", object="chat.completion", choices=[]
        )
        response = client.post("/v1/chat/completions", json={"model": "unknown", "messages": []})
        self.assertEqual(response.status_code, 200)
