import time

import httpx
import pytest

from supplier_finder.backend.providers.extraction import LLMExtractor
from supplier_finder.backend.providers.http import ProviderRateLimitError, post_json
from supplier_finder.backend.services.collection import CollectionService
from tests.conftest import sample_data, sample_pages
from tests.test_graph_service import CrawlerStub, ExtractorStub, SearchStub


def test_http_429_is_not_retried_or_leaked(monkeypatch, settings):
    original = httpx.Client
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": "secret payload"})

    monkeypatch.setattr(
        "supplier_finder.backend.providers.http.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(ProviderRateLimitError) as caught:
        post_json(
            "https://example.org",
            {},
            {},
            name="Модель",
            timeout=1,
            runtime=settings.runtime,
            deadline=time.monotonic() + 10,
        )
    assert len(calls) == 1
    assert "secret" not in str(caught.value)


def test_rate_limit_stops_new_sites(settings, repository):
    class LimitedExtractor(ExtractorStub):
        def extract(self, *args):
            raise ProviderRateLimitError("API (429)")

    search = SearchStub()
    result = CollectionService(
        settings, repository, search=search, crawler=CrawlerStub(), extractor=LimitedExtractor()
    ).collect("fish", "Екатеринбург", 1)
    assert search.calls == 1
    assert not result.cards
    assert "API ограничил" in result.stopped_reason


def test_429_preserves_successful_parts_and_stops_queue(monkeypatch, settings):
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return {"choices": [{"message": {"content": sample_data().model_dump_json()}}]}
        raise ProviderRateLimitError("API (429)")

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", post)
    extractor = LLMExtractor(settings)
    result = extractor.extract(sample_pages() * 3, "fish", "Екатеринбург", time.monotonic() + 10)
    assert result.registration_name
    assert len(calls) == 2
    assert extractor.last_rate_limited and extractor.last_incomplete
