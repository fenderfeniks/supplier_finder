import time
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from supplier_finder.backend.crawling.urls import canonical_url, domain_key
from supplier_finder.backend.discovery.filters import SourceFilter
from supplier_finder.backend.discovery.queries import apply_search_constraints
from supplier_finder.backend.domain.models import Candidate
from supplier_finder.backend.providers.http import ProviderError, post_json
from supplier_finder.config.settings import Settings


class SearchBlockedError(ProviderError):
    """Stop discovery instead of repeatedly requesting a search CAPTCHA."""


def select_candidates(items: list[dict], settings: Settings) -> tuple[list[Candidate], list[dict[str, str]]]:
    gate = SourceFilter(settings.search)
    candidates = []
    rejected = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_url = str(item.get("url") or "")
        reason = gate.rejection(raw_url, str(item.get("title") or ""), str(item.get("snippet") or ""))
        if reason:
            rejected.append(
                {
                    "url": "Некорректный адрес"
                    if reason == "Некорректный адрес страницы"
                    else domain_key(raw_url),
                    "reason": reason,
                }
            )
            continue
        url = canonical_url(raw_url)
        domain = domain_key(url)
        if domain in seen:
            continue
        seen.add(domain)
        candidates.append(Candidate(url=url, domain=domain))
        if len(candidates) >= settings.search.results_per_query:
            break
    return candidates, rejected


class DuckDuckGoSearch:
    """Parse public DuckDuckGo HTML results without an API key or alternate engines."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.last_rejections: list[dict[str, str]] = []

    def search(self, query: str, deadline: float) -> list[Candidate]:
        cfg = self.settings
        self.last_rejections = []
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError("Исчерпан бюджет времени поиска.")
        try:
            with httpx.Client(
                timeout=min(cfg.runtime.api_timeout_seconds, remaining),
                follow_redirects=True,
                trust_env=False,
                headers={"User-Agent": cfg.crawl.user_agent},
            ) as client:
                response = client.get(
                    cfg.search.duckduckgo_endpoint,
                    params={
                        "q": apply_search_constraints(query, cfg.search),
                        "kl": cfg.search.region,
                    },
                )
        except httpx.HTTPError:
            raise ProviderError("DuckDuckGo временно недоступен. Повторите поиск позже.") from None
        soup = BeautifulSoup(response.text, "html.parser")
        if response.status_code in {202, 403, 429} or soup.select_one("#challenge-form, .anomaly-modal"):
            raise SearchBlockedError(
                "DuckDuckGo ограничил автоматический поиск (CAPTCHA или лимит). "
                "Новые запросы остановлены; это не означает отсутствие поставщиков."
            )
        if response.status_code >= 400:
            raise ProviderError(f"DuckDuckGo: ошибка поиска HTTP {response.status_code}.")
        anchors = soup.select("a.result__a")
        if not anchors and not soup.select_one(".no-results, .no-results__message"):
            raise ProviderError("DuckDuckGo вернул страницу без распознаваемой выдачи. Повторите позже.")
        items = []
        for anchor in anchors:
            href = urljoin(cfg.search.duckduckgo_endpoint, anchor.get("href", ""))
            parts = urlsplit(href)
            if parts.hostname and (
                parts.hostname == "duckduckgo.com" or parts.hostname.endswith(".duckduckgo.com")
            ):
                href = parse_qs(parts.query).get("uddg", [""])[0]
            parent = anchor.find_parent(class_="result")
            snippet = parent.select_one(".result__snippet") if parent else None
            items.append(
                {
                    "url": href,
                    "title": anchor.get_text(" ", strip=True),
                    "snippet": snippet.get_text(" ", strip=True) if snippet else "",
                }
            )
        candidates, self.last_rejections = select_candidates(items, cfg)
        return candidates


def create_search_provider(settings: Settings):
    if settings.search.provider == "duckduckgo":
        return DuckDuckGoSearch(settings)
    if settings.search.provider == "firecrawl":
        return FirecrawlSearch(settings)
    return TavilySearch(settings)


class FirecrawlSearch:
    """Search only: fetched supplier pages remain the source of evidence."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.last_rejections: list[dict[str, str]] = []

    def search(self, query: str, deadline: float) -> list[Candidate]:
        cfg = self.settings
        self.last_rejections = []
        remaining = min(cfg.runtime.api_timeout_seconds, deadline - time.monotonic())
        if remaining <= 0:
            raise ProviderError("Исчерпан бюджет времени поиска.")
        if not cfg.firecrawl_key.get_secret_value():
            raise ProviderError("Firecrawl: задайте FIRECRAWL_API_KEY в .env.")
        response = post_json(
            cfg.search.firecrawl.endpoint,
            {"Authorization": f"Bearer {cfg.firecrawl_key.get_secret_value()}"},
            {
                "query": query,
                "limit": cfg.search.results_per_query,
                "sources": ["web"],
                "country": cfg.search.firecrawl.country,
                "location": cfg.search.firecrawl.location,
                "excludeDomains": cfg.search.excluded_domains,
                "timeout": max(1, int(remaining * 1000)),
            },
            name="Firecrawl",
            timeout=cfg.runtime.api_timeout_seconds,
            runtime=cfg.runtime,
            deadline=deadline,
        )
        data = response.get("data")
        items = data.get("web") if isinstance(data, dict) else None
        if response.get("success") is not True or not isinstance(items, list):
            raise ProviderError("Firecrawl: API вернул некорректный список результатов.")
        candidates, self.last_rejections = select_candidates(
            [
                {"url": item.get("url"), "title": item.get("title"), "snippet": item.get("description")}
                for item in items
                if isinstance(item, dict)
            ],
            cfg,
        )
        return candidates


class TavilySearch:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.last_rejections: list[dict[str, str]] = []

    def search(self, query: str, deadline: float) -> list[Candidate]:
        cfg = self.settings
        self.last_rejections = []
        response = post_json(
            cfg.search.endpoint,
            {"Authorization": f"Bearer {cfg.tavily_key.get_secret_value()}"},
            {
                "query": query,
                "search_depth": cfg.search.depth,
                "max_results": cfg.search.results_per_query,
                "include_answer": False,
                "include_raw_content": False,
                "exclude_domains": cfg.search.excluded_domains,
            },
            name="Поиск",
            timeout=cfg.runtime.api_timeout_seconds,
            runtime=cfg.runtime,
            deadline=deadline,
        )
        items = response.get("results")
        if not isinstance(items, list):
            raise ProviderError("Поиск: API вернул некорректный список результатов.")
        result, self.last_rejections = select_candidates(
            [
                {"url": item.get("url"), "title": item.get("title"), "snippet": item.get("content")}
                for item in items
                if isinstance(item, dict)
            ],
            cfg,
        )
        return result
