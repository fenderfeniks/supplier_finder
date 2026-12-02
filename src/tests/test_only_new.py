from supplier_finder.backend.domain.models import Candidate
from supplier_finder.backend.services.collection import CollectionService
from tests.test_graph_service import CrawlerStub, ExtractorStub


class FixedSearch:
    def search(self, query, deadline):
        return [
            Candidate(url="https://example.org/", domain="example.org"),
            Candidate(url="https://site2.example/", domain="site2.example"),
        ]


def test_new_mode_skips_known_before_crawl_and_does_not_consume_limit(settings, repository, card):
    supplier_id = repository.save_card(card)
    repository.save_notes(supplier_id, "Существующая заметка")
    settings.search.max_sites = 1
    visited = []

    class RecordingCrawler(CrawlerStub):
        def crawl(self, url, deadline):
            visited.append(url)
            return super().crawl(url, deadline)

    result = CollectionService(
        settings, repository, search=FixedSearch(), crawler=RecordingCrawler(), extractor=ExtractorStub()
    ).collect("fish", " ЕКАТЕРИНБУРГ ", 1, only_new=True)
    assert visited == ["https://site2.example/"]
    assert result.only_new and result.known_domains_count == 1
    assert result.sites_seen == 1
    assert result.cards[0].domain == "site2.example"
    assert result.cards[0].status == "suitable"
    old = next(row for row in repository.list_cards() if row["id"] == supplier_id)
    assert old["notes"] == "Существующая заметка"
    assert old["card"] == card.model_dump(mode="json")
    assert repository.recent_runs()[0]["result"]["only_new"] is True


def test_known_domains_are_scoped_and_not_limited_by_display(repository, card):
    repository.save_card(card)
    card.domain = "second.example"
    card.status = "excluded"
    repository.save_card(card)
    assert len(repository.list_cards(limit=1)) == 1
    assert set(repository.known_domains("fish", "екатеринбург")) == {"example.org", "second.example"}
    assert repository.known_domains("packaging", "Екатеринбург") == []
    assert repository.known_domains("fish", "Москва") == []


def test_regular_mode_can_refresh_existing_cards(settings, repository, card):
    repository.save_card(card)
    result = CollectionService(
        settings, repository, search=FixedSearch(), crawler=CrawlerStub(), extractor=ExtractorStub()
    ).collect("fish", "Екатеринбург", 1)
    assert not result.only_new
    assert result.known_domains_count == 0
    assert result.cards[0].domain == "example.org"


def test_new_mode_passes_bounded_hints_without_mutating_settings(monkeypatch, settings, repository, card):
    repository.save_card(card)
    captured = []

    def factory(cfg):
        captured.append(cfg)

        class EmptySearch:
            def search(self, query, deadline):
                return []

        return EmptySearch()

    monkeypatch.setattr("supplier_finder.backend.services.collection.create_search_provider", factory)
    service = CollectionService(settings, repository)
    result = service.collect("fish", "Екатеринбург", 1, only_new=True)
    assert "example.org" in captured[-1].search.excluded_domains
    assert "example.org" in captured[-1].search.query_excluded_domains
    assert "example.org" not in settings.search.excluded_domains
    assert not result.cards and "новых" in result.stopped_reason


def test_redirect_to_saved_supplier_does_not_call_model(settings, repository, card):
    repository.save_card(card)

    class RedirectCrawler:
        def crawl(self, url, deadline):
            from tests.conftest import sample_pages

            return sample_pages("example.org"), []

    class NeverExtract:
        def extract(self, *args):
            raise AssertionError("Existing supplier must not reach the model")

    result = CollectionService(
        settings, repository, search=FixedSearch(), crawler=RedirectCrawler(), extractor=NeverExtract()
    ).collect("fish", "Екатеринбург", 1, only_new=True)
    assert not result.cards
    assert any("Перенаправление" in item["reason"] for item in result.rejected_results)
