import time

import httpx
import pytest

from supplier_finder.backend.discovery.filters import SourceFilter
from supplier_finder.backend.discovery.queries import apply_search_constraints, queries_for_round
from supplier_finder.backend.domain.models import Candidate, Page
from supplier_finder.backend.providers.search import DuckDuckGoSearch
from supplier_finder.backend.services.collection import CollectionService
from tests.test_search_locations import mock_search


@pytest.mark.parametrize(
    "category,term",
    [("fish", "рыба"), ("packaging", "пищевая упаковка"), ("ingredients", "ингредиенты для пекарен")],
)
def test_queries_are_category_specific_and_explicitly_wholesale(settings, category, term):
    settings.search.queries_per_round = 2
    queries = [
        query for index in range(3) for query in queries_for_round(settings, category, "Екатеринбург", index)
    ]
    assert len(set(queries)) == 6
    assert term in queries[0]
    assert "официальный сайт поставщика" in queries[0]
    assert any("производитель" in query for query in queries)
    assert all("Екатеринбург" in query and "-site:2gis.ru" in query for query in queries)
    assert all("-справочник" in query for query in queries)
    assert "контакты" not in queries[0]


def test_constraints_do_not_accumulate_on_repeated_application(settings):
    query = queries_for_round(settings, "fish", "Екатеринбург", 0)[0]
    assert apply_search_constraints(query, settings.search) == query
    assert query.count("-site:2gis.ru") == 1
    assert "-карта" not in query  # Supplier contact pages may contain a driving map.


@pytest.mark.parametrize(
    "url,title,snippet",
    [
        ("https://ekaterinburg.2gis.ru/firm/123", "Оптовая рыба", ""),
        ("https://2gis.com/ekaterinburg", "Поставщики рыбы", ""),
        ("https://new-directory.example/maps/food", "Рыба", ""),
        ("https://unknown.example/food", "Рыба — каталог организаций и фирм", ""),
        ("https://unknown.example/food", "Рыба в Екатеринбурге", "Найдено 150 компаний на карте"),
        ("https://unknown.example/food", "Рыба в Екатеринбурге — 2ГИС", ""),
    ],
)
def test_maps_and_unknown_directories_rejected(settings, url, title, snippet):
    assert SourceFilter(settings.search).rejection(url, title, snippet)


def test_supplier_catalog_and_driving_map_are_not_a_directory(settings):
    assert (
        SourceFilter(settings.search).rejection(
            "https://supplier.example/catalog/fish",
            "Рыба оптом — официальный сайт производителя",
            "Каталог продукции, контакты, карта проезда на склад",
        )
        is None
    )
    assert SourceFilter(settings.search).rejection("https://2gis.ru.supplier.example/") is None


def test_unknown_directory_filtered_from_search_metadata(monkeypatch, settings):
    html = """<div class="result"><a class="result__a" href="https://directory.example/">Рыба</a>
    <a class="result__snippet">Справочник организаций, оптовые компании на карте</a></div>
    <div class="result"><a class="result__a" href="https://supplier.example/">Рыба оптом</a>
    <a class="result__snippet">Каталог продукции, склад и карта проезда</a></div>"""
    requests = mock_search(monkeypatch, httpx.Response(200, text=html))
    search = DuckDuckGoSearch(settings)
    candidates = search.search("рыба оптом Екатеринбург", time.monotonic() + 10)
    assert [candidate.domain for candidate in candidates] == ["supplier.example"]
    assert search.last_rejections[0]["url"] == "directory.example"
    assert "-site:2gis.ru" in requests[0].url.params["q"]


def test_blocked_source_never_reaches_crawler_or_model(settings, repository):
    class Search:
        def search(self, query, deadline):
            return [Candidate(url="https://2gis.ru/firm/123", domain="2gis.ru")]

    class NeverCalled:
        def crawl(self, *args):
            raise AssertionError("Map must not be fetched")

        def extract(self, *args):
            raise AssertionError("Map must not reach model")

    result = CollectionService(
        settings, repository, search=Search(), crawler=NeverCalled(), extractor=NeverCalled()
    ).collect("fish", "Екатеринбург", 1)
    assert not result.cards and not repository.list_cards()
    assert result.rejected_results[0]["url"] == "2gis.ru"
    assert result.search_queries
    assert repository.recent_runs()[0]["result"]["rejected_results"]


def test_redirect_to_map_never_reaches_model(settings, repository):
    class Search:
        def search(self, query, deadline):
            return [Candidate(url="https://supplier.example/", domain="supplier.example")]

    class Crawler:
        def crawl(self, *args):
            return [Page(url="https://2gis.ru/firm/123", text="Карта организаций")], []

    class Extractor:
        def extract(self, *args):
            raise AssertionError("Redirected map must not reach model")

    result = CollectionService(
        settings, repository, search=Search(), crawler=Crawler(), extractor=Extractor()
    ).collect("fish", "Екатеринбург", 1)
    assert not result.cards
    assert "После перенаправления" in result.rejected_results[0]["reason"]


def test_reclassify_legacy_map_preserves_notes_and_evidence(repository, card, settings):
    card.domain = "2gis.ru"
    card.website = "https://2gis.ru/firm/123"
    key = repository.save_card(card)
    repository.save_notes(key, "Старая заметка")
    timestamp = card.checked_at
    assert repository.apply_source_exclusions(SourceFilter(settings.search).rejection) == 1
    row = repository.list_cards()[0]
    assert row["card"]["status"] == "excluded"
    assert row["notes"] == "Старая заметка"
    assert row["card"]["checked_at"] == timestamp
    assert row["card"]["data"]["registration_name"] == card.data.registration_name.model_dump()
    assert repository.apply_source_exclusions(SourceFilter(settings.search).rejection) == 0
