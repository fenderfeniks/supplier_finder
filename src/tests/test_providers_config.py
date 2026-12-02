import json
import time

import httpx
import pytest

from supplier_finder.backend.providers.extraction import LLMExtractor
from supplier_finder.backend.providers.http import ProviderError, post_json
from supplier_finder.backend.providers.search import TavilySearch
from tests.conftest import sample_data, sample_pages


def test_openrouter_request_is_free_only_and_parsed(monkeypatch, settings):
    calls = []

    def fake_post(endpoint, headers, payload, **kwargs):
        calls.append((endpoint, payload))
        return {
            "choices": [{"message": {"content": "```json\n" + sample_data().model_dump_json() + "\n```"}}]
        }

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", fake_post)
    result = LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)
    endpoint, payload = calls[0]
    assert endpoint == "https://openrouter.ai/api/v1/chat/completions"
    assert payload["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
    assert payload["provider"]["require_parameters"] is True
    assert payload["response_format"]["type"] == "json_schema"
    schema = payload["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["additionalProperties"] is False
    assert result.registration_name.value == "Рыбный склад"


def test_paid_model_rejected_before_request(settings):
    settings.llm.model = "vendor/paid-model"
    with pytest.raises(ProviderError, match="бесплатная"):
        LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)


def test_paid_fallback_rejected_before_request(settings):
    settings.llm.fallback_models = ["vendor/paid-model"]
    with pytest.raises(ProviderError, match="резервные"):
        LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)


def test_free_fallback_order_and_actual_model_are_recorded(monkeypatch, settings):
    settings.llm.fallback_models = ["nvidia/nemotron-3.5-super-vl:free", settings.llm.model]

    def fake_post(endpoint, headers, payload, **kwargs):
        assert payload["models"] == [settings.llm.model, "nvidia/nemotron-3.5-super-vl:free"]
        assert "model" not in payload
        assert payload["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
        return {
            "model": "nvidia/nemotron-3.5-super-vl:free",
            "choices": [{"message": {"content": sample_data().model_dump_json()}}],
        }

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", fake_post)
    extractor = LLMExtractor(settings)
    extractor.extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)
    assert extractor.last_models == ["nvidia/nemotron-3.5-super-vl:free"]


def test_unselected_model_blocks_collection(settings):
    settings.llm.model = ""
    assert "Выберите модель" in settings.model_issue()


def test_no_json_mode_can_be_configured(monkeypatch, settings):
    settings.llm.response_format = "prompt"

    def fake_post(endpoint, headers, payload, **kwargs):
        assert "response_format" not in payload
        return {"choices": [{"message": {"content": sample_data().model_dump_json()}}]}

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", fake_post)
    LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)


def test_malformed_model_answer_is_safe(monkeypatch, settings):
    monkeypatch.setattr(
        "supplier_finder.backend.providers.extraction.post_json",
        lambda *a, **k: {"choices": [{"message": {"content": "not JSON secret"}}]},
    )
    with pytest.raises(ProviderError) as caught:
        LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)
    assert "secret" not in str(caught.value)


def test_api_errors_do_not_leak_key_or_response(monkeypatch, settings):
    original = httpx.Client

    def handler(request):
        return httpx.Response(401, json={"error": "super-secret-value"})

    monkeypatch.setattr(
        "supplier_finder.backend.providers.http.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(ProviderError) as caught:
        post_json(
            "https://example.org/",
            {"Authorization": "Bearer super-secret-value"},
            {},
            name="Тест",
            timeout=1,
            runtime=settings.runtime,
            deadline=time.monotonic() + 5,
        )
    assert "super-secret-value" not in str(caught.value)
    assert "401" in str(caught.value)


def test_search_ignores_invalid_urls_and_snippets(monkeypatch, settings):
    monkeypatch.setattr(
        "supplier_finder.backend.providers.search.post_json",
        lambda *a, **k: {
            "results": [
                {"url": "file:///etc/passwd"},
                {"url": "https://www.example.org/?utm_source=x", "content": "untrusted"},
                {"url": "https://youtube.com/watch"},
            ]
        },
    )
    result = TavilySearch(settings).search("рыба", time.monotonic() + 10)
    assert len(result) == 1
    assert result[0].domain == "example.org"
    assert "untrusted" not in result[0].model_dump_json()


def test_render_requires_persistent_storage(settings):
    settings.on_render = True
    with pytest.raises(ValueError, match="PostgreSQL"):
        settings.storage_url()


def test_database_url_is_redacted(settings):
    assert "test-search-key" not in repr(settings)
    assert "test-llm-key" not in repr(settings)
    assert "test-search-key" not in json.dumps(settings.model_dump(mode="json"))
