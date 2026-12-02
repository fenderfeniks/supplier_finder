import time

import pytest
from pydantic import SecretStr

from supplier_finder.backend.domain.models import Candidate
from supplier_finder.backend.providers.http import ProviderError
from supplier_finder.backend.services.collection import CollectionService
from tests.conftest import sample_data, sample_pages


class SearchStub:
    def __init__(self):
        self.calls = 0

    def search(self, query, deadline):
        self.calls += 1
        return [Candidate(url=f"https://site{self.calls}.example/", domain=f"site{self.calls}.example")]


class CrawlerStub:
    def crawl(self, url, deadline):
        return sample_pages(url.split("/")[2]), []


class ExtractorStub:
    def extract(self, pages, category, region, deadline):
        domain = pages[0].url.split("/")[2]
        return sample_data(domain, "unknown" if "site1" in domain else "confirmed")


def test_graph_repeats_until_target_and_saves_partial(settings, repository):
    search = SearchStub()
    result = CollectionService(
        settings, repository, search=search, crawler=CrawlerStub(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert result.rounds == 2
    assert search.calls == 2
    assert [c.status for c in result.cards] == ["needs_review", "suitable"]
    assert len(repository.list_cards()) == 2
    assert repository.recent_runs()[0]["state"] == "completed"


def test_search_failure_is_bounded(settings, repository):
    class BrokenSearch:
        def search(self, query, deadline):
            raise ProviderError("Поиск недоступен")

    result = CollectionService(
        settings, repository, search=BrokenSearch(), crawler=CrawlerStub(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert result.rounds == settings.search.max_rounds
    assert not result.cards
    assert result.errors == ["Поиск недоступен"]


def test_incomplete_parts_cannot_produce_suitable_card(settings, repository):
    class PartialExtractor(ExtractorStub):
        last_incomplete = True
        last_warnings = ["Не все части обработаны"]
        last_extraction_id = "shared-id"
        last_parts_count = 1
        last_models = ["test/actual:free"]

    settings.search.max_rounds = 1
    result = CollectionService(
        settings, repository, search=SearchStub(), crawler=CrawlerStub(), extractor=PartialExtractor()
    ).collect("fish", "Екатеринбург", 1)
    assert result.cards[0].status == "needs_review"
    assert result.cards[0].extraction_id == "shared-id"
    assert result.cards[0].warnings[-1] == "Не все части обработаны"
    assert result.models_used == ["test/actual:free"]


def test_duplicates_not_reprocessed(settings, repository):
    class DuplicateSearch:
        def search(self, query, deadline):
            return [Candidate(url="https://site1.example/", domain="site1.example")] * 2

    result = CollectionService(
        settings, repository, search=DuplicateSearch(), crawler=CrawlerStub(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 2)
    assert len(result.cards) == 1
    assert result.rounds == settings.search.max_rounds


def test_deadline_prevents_extraction(settings, repository):
    class SlowCrawler:
        def crawl(self, url, deadline):
            time.sleep(0.03)
            return sample_pages("site1.example"), []

    settings.runtime.max_run_seconds = 0.01
    result = CollectionService(
        settings, repository, search=SearchStub(), crawler=SlowCrawler(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert not result.cards
    assert "времени" in result.stopped_reason


def test_missing_credentials_do_not_start_run(settings, repository):
    settings.llm_key = SecretStr("")
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        CollectionService(settings, repository).collect("fish", "Екатеринбург", 1)
    assert not repository.recent_runs()


def test_failed_site_does_not_stop_next_candidate(settings, repository):
    class PartlyBrokenCrawler(CrawlerStub):
        def crawl(self, url, deadline):
            if "site1" in url:
                return [], ["HTTP 403"]
            return super().crawl(url, deadline)

    result = CollectionService(
        settings, repository, search=SearchStub(), crawler=PartlyBrokenCrawler(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert len(result.cards) == 1
    assert result.cards[0].status == "suitable"
    assert any("403" in error for error in result.errors)
