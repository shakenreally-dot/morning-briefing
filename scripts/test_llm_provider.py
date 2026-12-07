import io
import json
from email.message import Message
from unittest import TestCase, main, mock
from urllib.error import HTTPError

import daily_pipeline as pipeline


def http_error(code, *, headers=None, message=None, limit_source=None):
    response_headers = Message()
    for name, value in (headers or {}).items():
        response_headers.add_header(name, value)
    content = {
        "error": {
            "message": message or "",
            "metadata": {"limit_source": limit_source} if limit_source else {},
        }
    }
    return HTTPError("https://api.example.test/chat/completions", code, "", response_headers,
                     io.BytesIO(json.dumps(content).encode()))


def valid_response():
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"articles":[]}'}}]}).encode())


class EditorialProviderRetryTest(TestCase):
    def setUp(self):
        pipeline._LLM_MISSING_MODELS.clear()
        pipeline._LLM_FREE_RESET_AT.clear()
        self.addCleanup(pipeline._LLM_MISSING_MODELS.clear)
        self.addCleanup(pipeline._LLM_FREE_RESET_AT.clear)

    @staticmethod
    def requested_models(client):
        return [json.loads(call.args[0].data)["model"] for call in client.call_args_list]

    def test_expired_route_is_skipped_without_spending_forever_on_free_daily_quota(self):
        config = ("https://openrouter.ai/api/v1", "local-test-key", "inactive:free,available:free,openrouter/free")
        failed = mock.Mock()
        with mock.patch.object(pipeline, "urlopen", side_effect=[
            http_error(404), http_error(429, limit_source="openrouter_free_tier_daily"),
        ]) as client, mock.patch.object(pipeline.pytime, "time", return_value=90_000),                 mock.patch.object(pipeline.pytime, "monotonic", return_value=42),                 mock.patch.object(pipeline.pytime, "sleep") as sleep:
            self.assertIsNone(pipeline.call_llm_json(config, "", "", on_unavailable=failed))
            self.assertIsNone(pipeline.call_llm_json(config, "", "", on_unavailable=failed))
            self.assertEqual(self.requested_models(client), ["inactive:free", "available:free"])
            sleep.assert_not_called()
            self.assertEqual(failed.call_args_list, [mock.call(429, 82_800), mock.call(429, 82_800)])

    def test_preserves_existing_model_order_and_old_return_contract(self):
        config = ("https://another-provider.example.test/v1", "local-test-key", "first,second")
        failed = mock.Mock()
        with mock.patch.object(pipeline, "urlopen", side_effect=[http_error(404), valid_response()]) as client:
            self.assertEqual(pipeline.call_llm_json(config, "", "", 2, on_unavailable=failed), {"articles": []})
            self.assertEqual(self.requested_models(client), ["first", "second"])
            self.assertEqual(client.call_args.args[0].unredirected_hdrs["Authorization"], "Bearer local-test-key")
        failed.assert_not_called()

    def test_respects_short_retry_delay(self):
        config = ("https://another-provider.example.test/v1", "local-test-key", "exact-model")
        with mock.patch.object(pipeline, "urlopen", side_effect=[
            http_error(429, headers={"Retry-After": "3"}), valid_response(),
        ]) as client, mock.patch.object(pipeline.pytime, "sleep") as sleep:
            self.assertEqual(pipeline.call_llm_json(config, "", ""), {"articles": []})
            self.assertEqual(self.requested_models(client), ["exact-model", "exact-model"])
            sleep.assert_called_once_with(3)

    def test_long_delay_returns_to_caller_without_sleeping(self):
        config = ("https://another-provider.example.test/v1", "local-test-key", "exact-model")
        failed = mock.Mock()
        with mock.patch.object(pipeline, "urlopen", side_effect=http_error(
            429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"},
        )) as client, mock.patch.object(pipeline.pytime, "time", return_value=1445412400),                 mock.patch.object(pipeline.pytime, "sleep") as sleep:
            self.assertIsNone(pipeline.call_llm_json(config, "", "", on_unavailable=failed))
            self.assertEqual(self.requested_models(client), ["exact-model"])
            sleep.assert_not_called()
            failed.assert_called_once_with(429, 80)

    def test_upstream_free_throttle_tries_already_configured_route(self):
        config = ("https://openrouter.ai/api/v1", "local-test-key", "blocked:free,known:free")
        with mock.patch.object(pipeline, "urlopen", side_effect=[
            http_error(429, limit_source="upstream_provider_shared_pool"), valid_response(),
        ]) as client, mock.patch.object(pipeline.pytime, "sleep") as sleep:
            self.assertEqual(pipeline.call_llm_json(config, "", ""), {"articles": []})
            self.assertEqual(self.requested_models(client), ["blocked:free", "known:free"])
            sleep.assert_not_called()


if __name__ == "__main__":
    main()
