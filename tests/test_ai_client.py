import json
import os
import unittest
from secrets import token_hex
from unittest.mock import patch

import httpx

from generator.ai_client import LLMClient, TogetherAIClient


class TestClient(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "OPENAI_API_KEY": "test-openai",
            "OPENAI_ORG_ID": "test-org",
            "OPENAI_PROJECT_ID": "test-project",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.messages = [{"role": "user", "content": "  図形 🌍\n" * 300}]
        self.calls = []
        self.replies = []

        def respond(request):
            self.calls.append(request)
            if self.replies:
                return self.replies.pop(0)
            return httpx.Response(200, json={"choices": [{"message": {
                "role": "assistant", "content": '{"ok":true}'
            }}]})

        transport = patch.object(httpx.HTTPTransport, "handle_request", side_effect=respond)
        transport.start()
        self.addCleanup(transport.stop)

    def client(self, cls=LLMClient, **kwargs):
        client = cls(**kwargs)
        self.addCleanup(client.client.close)
        return client

    def test_routes(self):
        for provider, endpoint, variable, host in [
            ("openai", "", "OPENAI_API_KEY", "https://api.openai.com/v1"),
            ("azure", "https://demo.openai.azure.com/openai/v1/", "AZURE_OPENAI_API_KEY",
             "https://demo.openai.azure.com/openai/v1"),
            ("compatible", "https://example.org/gateway/v1/", "MANIMBOT_API_KEY",
             "https://example.org/gateway/v1"),
            ("compatible", "http://127.0.0.1:8000/v1", None, "http://127.0.0.1:8000/v1"),
        ]:
            with self.subTest(host=host), patch.dict(os.environ, {
                "MANIMBOT_PROVIDER": provider, "MANIMBOT_BASE_URL": endpoint,
                "MANIMBOT_MODEL": "test/deployment", "MANIMBOT_TEMPERATURE": "0",
                "MANIMBOT_MAX_TOKENS": "300",
            }):
                if variable:
                    os.environ[variable] = "test-scope"
                self.calls.clear()
                self.assertEqual(self.client().generate_json(self.messages), '{"ok":true}')
                request, = self.calls
                self.assertEqual(str(request.url), host + "/chat/completions")
                self.assertEqual(request.headers["Authorization"],
                                 "Bearer test-scope" if variable else "Bearer local")
                if provider != "openai":
                    self.assertNotIn("OpenAI-Organization", request.headers)
                    self.assertNotIn("OpenAI-Project", request.headers)
                data = json.loads(request.content)
                self.assertEqual(data["model"], "test/deployment")
                self.assertEqual(data["messages"], self.messages)
                self.assertEqual(data["max_tokens"], 300)
                self.assertEqual(data["temperature"], 0)

    def test_together_uses_k3_without_spending_the_output_budget_on_reasoning(self):
        os.environ["TOGETHER_API_KEY"] = "test-original"
        original = self.client(TogetherAIClient, api_key=os.environ["TOGETHER_API_KEY"])
        for client in (self.client(), original):
            client.generate_code(self.messages)
            req = self.calls[-1]
            self.assertEqual(req.url.host, "api.together.ai")
            self.assertEqual(req.headers["Authorization"], "Bearer test-original")
            data = json.loads(req.content)
            self.assertEqual(data["model"], "moonshotai/Kimi-K3")
            self.assertEqual(data["reasoning"], {"enabled": False})
            self.assertEqual(data["max_tokens"], 8000)
            self.assertNotIn("OpenAI-Organization", req.headers)
            self.assertNotIn("OpenAI-Project", req.headers)

    def test_custom_route_does_not_borrow_openai_key(self):
        os.environ.update(MANIMBOT_PROVIDER="compatible", MANIMBOT_MODEL="local")
        for url in ("", "http://example.org/v1", "https://example.org/v1", "http://user@localhost"):
            os.environ["MANIMBOT_BASE_URL"] = url
            with self.assertRaises(ValueError):
                self.client()
        self.assertEqual(self.calls, [])

    def test_no_repeat_after_rejection_or_ambiguous_success(self):
        for status in (307, 400, 401, 429, 503, 200):
            with self.subTest(status=status):
                self.calls.clear()
                self.replies.append(httpx.Response(
                    status, headers={"Location": "https://example.org/elsewhere"},
                    json={"error": {"message": "private prompt"}} if status != 200 else
                         {"choices": [{"message": {"role": "assistant", "content": "not JSON"}}]},
                ))
                with self.assertRaises(RuntimeError) as raised:
                    self.client().generate_json(self.messages)
                self.assertNotIn("private prompt", str(raised.exception))
                self.assertEqual(len(self.calls), 1)

    def test_retry_only_for_unsupported_json_mode(self):
        self.replies.append(httpx.Response(400, json={"error": {
            "param": "response_format", "code": "unsupported_parameter",
            "message": "Unsupported parameter"
        }}))
        self.assertEqual(self.client().generate_json(self.messages), '{"ok":true}')
        first, second = [json.loads(r.content) for r in self.calls]
        self.assertEqual(first.pop("response_format"), {"type": "json_object"})
        self.assertEqual(first, second)

    def test_planner_timeout_does_not_replay_the_prompt(self):
        self.replies.append(httpx.Response(504, json={"error": {"message": "timeout"}}))
        with self.assertRaisesRegex(RuntimeError, "504"):
            self.client().generate_json(self.messages)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_options_do_not_start_a_request(self):
        for name, value in (("MANIMBOT_TEMPERATURE", "nan"), ("MANIMBOT_MAX_TOKENS", "-1"),
                            ("MANIMBOT_PROVIDER", "unknown"), ("MANIMBOT_MODEL", "")):
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                with self.assertRaises(ValueError):
                    self.client()
        self.assertEqual(self.calls, [])

    def test_custom_model_keeps_its_own_options(self):
        os.environ.update(MANIMBOT_PROVIDER="together", MANIMBOT_MODEL="other/model")
        os.environ["TOGETHER_API_KEY"] = token_hex()
        self.client().generate_json(self.messages)
        data = json.loads(self.calls[0].content)
        self.assertNotIn("reasoning", data)
        self.assertEqual(data["model"], "other/model")
        self.assertEqual(data["max_tokens"], 2000)

    @patch("time.sleep")
    def test_code_retries_twice_but_planner_does_not(self, sleep):
        client = self.client()
        self.replies.extend(httpx.Response(status, json={"error": {"message": "busy"}})
                            for status in (429, 503))
        self.assertEqual(client.generate_code(self.messages), '{"ok":true}')
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len({r.content for r in self.calls}), 1)
        self.replies.append(httpx.Response(503, json={"error": {"message": "busy"}}))
        with self.assertRaisesRegex(RuntimeError, "503"):
            client.generate_json(self.messages)
        self.assertEqual(len(self.calls), 4)
        self.replies.extend(httpx.Response(503, json={"error": {"message": "busy"}})
                            for _ in range(3))
        with self.assertRaisesRegex(RuntimeError, "503"):
            client.generate_code(self.messages)
        self.assertEqual(len(self.calls), 7)

    @patch("time.sleep")
    def test_json_fallback_is_single_shot_even_on_busy_servers(self, sleep):
        for status, error in [
            (422, {"detail": [{"loc": ["body", "response_format"], "type": "extra_forbidden"}]}),
            (400, {"error": {"message": "JSON mode is not supported by this model"}}),
            (400, {"error": {"param": "response_format", "code": "invalid_request_error"}}),
        ]:
            with self.subTest(status=status):
                self.calls.clear()
                self.replies.extend([httpx.Response(status, json=error),
                                     httpx.Response(503, json={"error": {"message": "busy"}})])
                with self.assertRaisesRegex(RuntimeError, "503"):
                    self.client().generate_json(self.messages)
                self.assertEqual(len(self.calls), 2)
                self.assertNotIn("response_format", json.loads(self.calls[1].content))

    def test_error_identifies_model_and_code_without_echoing_message(self):
        for status, code in [(404, "model_not_found"), (422, "invalid input"), (401, "test-openai")]:
            self.replies.append(httpx.Response(status, json={"error": {
                "code": code, "message": "private prompt"
            }}))
            with self.assertRaises(RuntimeError) as raised:
                self.client().generate_json(self.messages)
            msg = str(raised.exception)
            self.assertIn("gpt-4.1", msg)
            self.assertIn(str(status), msg)
            self.assertNotIn("private prompt", msg)
            self.assertNotIn("invalid input", msg)
            self.assertNotIn("test-openai", msg)
            if status == 404:
                self.assertIn(code, msg)
        self.assertEqual(len(self.calls), 3)
