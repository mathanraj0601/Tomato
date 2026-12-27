import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient
from openai import APIConnectionError
from openai.types.chat import ChatCompletion

from app.routing.context_window import count_input_tokens
from .gateway import app
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_context import RequestContext
from app.routing.routing_policy import resolve_eligible_model


class ResolverTests(unittest.IsolatedAsyncioTestCase):
    async def test_prior_exclusions_and_unavailable_tokenizer(self):
        clients = {name: Mock() for name in ("Excluded", "Unsupported", "Broken", "Fits", "Later")}
        entries = {
            name: dict(client=client, supports_streaming=name != "Unsupported",
                       quality_score=1, max_input_tokens=10)
            for name, client in clients.items()
        }
        clients["Broken"].get_num_tokens_from_messages.side_effect = RuntimeError("offline")
        clients["Fits"].get_num_tokens_from_messages.return_value = 6
        request_context = RequestContext()
        request_context.exclude("Excluded")
        body = {"model": "quality", "stream": True, "messages": []}
        with patch.dict(MODEL_REGISTRY, entries, clear=True):
            selected_model = await resolve_eligible_model(
                request_context=request_context,
                body=body,
                requested_llm_model=body["model"],
            )
            self.assertEqual(selected_model, "Fits")
            self.assertEqual(set(MODEL_REGISTRY), set(entries))
        self.assertEqual(request_context.ineligible_models, {"Excluded", "Unsupported", "Broken"})
        for name in ("Excluded", "Unsupported", "Later"):
            clients[name].get_num_tokens_from_messages.assert_not_called()


class ContextWindowTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.async_client.create = AsyncMock()
        self.client.get_num_tokens_from_messages.return_value = 8
        self.entry = dict(client=self.client, max_input_tokens=8, max_output_tokens=5,
                          context_window_tokens=12, supports_streaming=True,
                          supports_tool_calling=True, quality_score=1)
        self.enterContext(patch.dict(MODEL_REGISTRY, {"Test": self.entry}, clear=True))
        self.body = dict(model="Test", messages=[{"role": "user", "content": "Hello"}])
        self.http = TestClient(app)

    def post(self, **fields):
        return self.http.post("/v1/chat/completions", json={**self.body, **fields})

    def test_reject_before_attempt(self):
        for key in ("max_tokens", "max_completion_tokens"):
            with self.subTest(key=key):
                response = self.post(**{key: 6})
                self.assertEqual(response.status_code, 400)
                self.assertIn("output tokens", response.json()["error"]["message"])
        self.client.get_num_tokens_from_messages.assert_not_called()
        response = self.post(model="quality", stream=True, max_completion_tokens=5)
        self.assertEqual(response.status_code, 400)
        self.assertIn("context window", response.json()["error"]["message"])
        self.client.get_num_tokens_from_messages.return_value = 9
        response = self.post()
        self.assertEqual(response.status_code, 400)
        self.assertIn("input limit", response.json()["error"]["message"])
        self.client.async_client.create.assert_not_called()

    def test_eligibility_is_shared_with_fallback_only_for_this_request(self):
        self.entry["max_input_tokens"] = 7
        for name in ("Primary", "Backup", "Disabled"):
            client = Mock()
            client.get_num_tokens_from_messages.return_value = 6
            client.async_client.create = AsyncMock()
            MODEL_REGISTRY[name] = {**self.entry, "client": client,
                                    "supports_tool_calling": name != "Disabled"}
        primary = MODEL_REGISTRY["Primary"]["client"]
        primary.async_client.create.side_effect = APIConnectionError(
            request=httpx.Request("POST", "https://example.test")
        )
        backup = MODEL_REGISTRY["Backup"]["client"]
        backup.async_client.create.return_value = ChatCompletion(
            id="test", created=1, model="Backup", object="chat.completion", choices=[]
        )
        body = {**self.body, "model": "quality", "tools": [{"type": "function"}]}
        for entry in MODEL_REGISTRY.values():
            entry["client"].get_num_tokens.return_value = 1
        request_context = RequestContext()
        self.assertEqual(request_context.ineligible_models, set())
        with patch("app.routing.model_chain.MAX_RETRIES", 0), patch("app.routing.completion.RequestContext", return_value=request_context):
            response = self.post(**body)
        self.assertEqual(response.json()["model"], "Backup")
        self.assertTrue(request_context.is_fallback)
        self.assertFalse(RequestContext().is_fallback)
        self.assertEqual(request_context.ineligible_models, {"Test", "Primary", "Disabled"})
        self.assertEqual(RequestContext().ineligible_models, set())
        self.client.get_num_tokens_from_messages.assert_called_once()
        primary.get_num_tokens_from_messages.assert_called_once()
        backup.get_num_tokens_from_messages.assert_called_once()
        self.client.async_client.create.assert_not_called()
        MODEL_REGISTRY["Disabled"]["client"].get_num_tokens_from_messages.assert_not_called()

    def test_default_output_reserves_registry_limit(self):
        response = self.post()
        self.assertEqual(response.status_code, 400)
        self.assertIn("reserved output (5)", response.json()["error"]["message"])
        self.client.async_client.create.assert_not_called()

    def test_shared_window_allows_implicit_output_and_checks_explicit_budget(self):
        self.entry.update(max_input_tokens=500_000, max_output_tokens=500_000,
                          context_window_tokens=500_000)
        self.client.get_num_tokens_from_messages.return_value = 499_999
        self.client.async_client.create.return_value = ChatCompletion(
            id="test", created=1, model="Test", object="chat.completion", choices=[]
        )
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post(max_tokens=2).status_code, 400)
        self.client.get_num_tokens_from_messages.return_value = 500_000
        self.assertEqual(self.post().status_code, 400)
        self.client.async_client.create.assert_awaited_once()

    def test_twenty_token_boundary(self):
        self.entry.update(max_input_tokens=None, max_output_tokens=None, context_window_tokens=20)
        self.client.async_client.create.return_value = ChatCompletion(
            id="test", created=1, model="Test", object="chat.completion", choices=[]
        )
        self.client.get_num_tokens_from_messages.return_value = 19
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post(max_completion_tokens=2).status_code, 400)
        self.client.get_num_tokens_from_messages.return_value = 20
        self.assertEqual(self.post().status_code, 400)
        self.client.async_client.create.assert_awaited_once()

    def test_oversized_request_exhausts_all_candidates_before_execution(self):
        self.entry.update(max_input_tokens=None, max_output_tokens=None, context_window_tokens=20)
        other = Mock()
        MODEL_REGISTRY["Other"] = {**self.entry, "client": other}
        for client in (self.client, other):
            client.get_num_tokens_from_messages.return_value = 100
        with patch("app.routing.transactions.RequestTransactions.start_attempt") as insert:
            for stream in (False, True):
                response = self.post(model="quality", stream=stream)
                self.assertEqual(response.status_code, 400)
                self.assertIn("context window is 20 tokens", response.json()["error"]["message"])
            insert.assert_not_called()
        for client in (self.client, other):
            self.assertEqual(client.get_num_tokens_from_messages.call_count, 2)
            client.async_client.create.assert_not_called()

    def test_invalid_output_does_not_use_default(self):
        for value in (0, False, -1, "4"):
            response = self.post(max_completion_tokens=value)
            self.assertEqual(response.status_code, 400)
            self.assertIn("positive integer", response.json()["error"]["message"])

    def test_exact_fit_and_smaller_fallback(self):
        other = Mock()
        other.get_num_tokens_from_messages.return_value = 10
        MODEL_REGISTRY["Other"] = {**self.entry, "client": other}
        self.client.async_client.create.side_effect = APIConnectionError(
            request=httpx.Request("POST", "https://example.test")
        )
        with patch("app.routing.model_chain.MAX_RETRIES", 0):
            response = self.post(max_completion_tokens=4)
        self.client.async_client.create.assert_awaited_once()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Other", response.json()["error"]["message"])
        other.async_client.create.assert_not_called()

    def test_each_candidate_counts_once_per_request(self):
        other = Mock()
        other.get_num_tokens_from_messages.return_value = 8
        MODEL_REGISTRY["Other"] = {**self.entry, "client": other, "max_input_tokens": 7}
        self.client.async_client.create.side_effect = APIConnectionError(
            request=httpx.Request("POST", "https://example.test")
        )
        with patch("app.routing.model_chain.MAX_RETRIES", 0):
            for _ in range(2):
                response = self.post(max_tokens=4)
                self.assertEqual(response.status_code, 400)
                self.assertIn("Other input limit", response.json()["error"]["message"])
        self.assertEqual(self.client.get_num_tokens_from_messages.call_count, 2)
        self.assertEqual(other.get_num_tokens_from_messages.call_count, 2)
        other.async_client.create.assert_not_called()

    def test_tool_schema_and_unknown_chat_format(self):
        self.client.get_num_tokens_from_messages.side_effect = NotImplementedError
        self.client.get_num_tokens.side_effect = [7, 4]
        self.body["tools"] = [{"type": "function", "function": {"name": "multiply"}}]
        self.assertEqual(count_input_tokens(self.client, self.body), 11)

    def test_no_limits_skips_counting(self):
        self.entry.update(max_input_tokens=None, max_output_tokens=None, context_window_tokens=None)
        self.client.async_client.create.side_effect = TypeError
        self.post()
        self.client.get_num_tokens_from_messages.assert_not_called()
        self.client.async_client.create.assert_awaited_once()
