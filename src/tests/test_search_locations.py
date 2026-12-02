import time

import httpx
import pytest

from supplier_finder.backend.domain.locations import load_locations, location_options
from supplier_finder.backend.providers.search import DuckDuckGoSearch
from supplier_finder.backend.services.collection import CollectionService
from tests.test_graph_service import CrawlerStub, ExtractorStub


def mock_search(monkeypatch, response):
    original = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        return response

    monkeypatch.setattr(
        "supplier_finder.backend.providers.search.httpx.Client",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    return requests


def test_duckduckgo_links_decoded_filtered_and_deduplicated(monkeypatch, settings):
    html = """<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.example.org%2Fcontact">Компания</a>
    <a class="result__a" href="https://example.org/">Дубль</a>
    <a class="result__a" href="https://youtube.com/watch">Видео</a>
    <a class="result__a" href="file:///etc/passwd">Некорректный</a>"""
    requests = mock_search(monkeypatch, httpx.Response(200, text=html))
    found = DuckDuckGoSearch(settings).search("рыба Екатеринбург", time.monotonic() + 10)
    assert len(found) == 1
    assert found[0].domain == "example.org"
    assert found[0].url == "https://www.example.org/contact"
    assert requests[0].url.params["kl"] == "ru-ru"


def test_captcha_stops_graph_without_repeated_requests(monkeypatch, settings, repository):
    requests = mock_search(monkeypatch, httpx.Response(202, text='<form id="challenge-form"></form>'))
    result = CollectionService(
        settings, repository, crawler=CrawlerStub(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert len(requests) == 1
    assert result.rounds == 1
    assert not result.cards
    assert "не означает" in result.stopped_reason
    assert "CAPTCHA" in result.errors[0]


def test_missing_search_key_not_required_for_duckduckgo(settings):
    from pydantic import SecretStr

    settings.tavily_key = SecretStr("")
    assert settings.missing_credentials() == []
    settings.search.provider = "tavily"
    assert settings.missing_credentials() == ["TAVILY_API_KEY"]


def test_unknown_search_page_is_not_treated_as_zero_results(monkeypatch, settings):
    mock_search(monkeypatch, httpx.Response(200, text="<html>Unexpected search markup</html>"))
    with pytest.raises(Exception, match="без распознаваемой"):
        DuckDuckGoSearch(settings).search("рыба", time.monotonic() + 10)


def test_location_catalog_is_offline_and_disambiguates_names(settings):
    locations = load_locations(settings.locations.data_file)
    assert len(locations) > 1000
    assert any(location.query == "Екатеринбург" for location in locations)
    kirov = [location for location in locations if location.label.startswith("Киров —")]
    assert len(kirov) >= 2
    assert len({location.query for location in kirov}) == len(kirov)
    assert any(
        location.kind == "region" and location.query == "Свердловская область" for location in locations
    )


def test_legacy_saved_queries_remain_selectable(settings):
    locations = load_locations(settings.locations.data_file)
    options = location_options(locations, ["Екатеринбург", "Мой прежний запрос"])
    assert "saved:Екатеринбург" not in options
    assert options["saved:Мой прежний запрос"].query == "Мой прежний запрос"
