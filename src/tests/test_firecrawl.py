import time

import pytest
from pydantic import SecretStr

from supplier_finder.backend.providers.http import ProviderError
from supplier_finder.backend.providers.search import FirecrawlSearch, create_search_provider


def test_firecrawl_uses_web_only_and_filters_before_crawling(monkeypatch, settings):
    settings.search.provider = "firecrawl"
    calls = []

    def fake_post(endpoint, headers, payload, **kwargs):
        calls.append(payload)
        assert endpoint == settings.search.firecrawl.endpoint
        assert headers["Authorization"] == "Bearer test-firecrawl-key"
        return {
            "success": True,
            "data": {
                "web": [
                    {"url": "https://2gis.ru/ekaterinburg/firm/1", "title": "Поставщик"},
                    {"url": "https://example.org/catalog", "title": "Рыба оптом"},
                    {"url": "https://example.org/contacts", "title": "Контакты"},
                    {"url": "https://www.google.com/goto?url=opaque", "title": "Поставщик"},
                    {"url": "https://other.org", "description": "Каталог организаций города"},
                ],
                "tools": [{"url": "https://unexpected.org"}],
            },
        }

    monkeypatch.setattr("supplier_finder.backend.providers.search.post_json", fake_post)
    provider = create_search_provider(settings)
    assert isinstance(provider, FirecrawlSearch)
    found = provider.search("рыба оптом Екатеринбург", time.monotonic() + 10)
    assert [item.domain for item in found] == ["example.org"]
    assert len(provider.last_rejections) == 3
    payload = calls[0]
    assert payload["sources"] == ["web"]
    assert payload["country"] == "RU"
    assert "2gis.ru" in payload["excludeDomains"]
    assert 0 < payload["timeout"] <= 10000
    assert "scrapeOptions" not in payload


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"success": False, "error": "secret"},
        {"success": True, "data": {}},
        {"success": True, "data": {"web": None}},
    ],
)
def test_firecrawl_invalid_response_is_not_empty_success(monkeypatch, settings, response):
    monkeypatch.setattr("supplier_finder.backend.providers.search.post_json", lambda *a, **k: response)
    with pytest.raises(ProviderError, match="некорректный") as caught:
        FirecrawlSearch(settings).search("рыба", time.monotonic() + 10)
    assert "secret" not in str(caught.value)


def test_firecrawl_empty_success_and_credentials(monkeypatch, settings):
    settings.search.provider = "firecrawl"
    monkeypatch.setattr(
        "supplier_finder.backend.providers.search.post_json",
        lambda *a, **k: {"success": True, "data": {"web": []}},
    )
    assert FirecrawlSearch(settings).search("рыба", time.monotonic() + 10) == []
    settings.firecrawl_key = SecretStr("")
    assert settings.missing_credentials() == ["FIRECRAWL_API_KEY"]
    with pytest.raises(ProviderError, match="FIRECRAWL_API_KEY"):
        FirecrawlSearch(settings).search("рыба", time.monotonic() + 10)
    with pytest.raises(ProviderError, match="времени"):
        FirecrawlSearch(settings).search("рыба", time.monotonic() - 1)
