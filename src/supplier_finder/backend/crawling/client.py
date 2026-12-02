import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import UnicodeDammit

from supplier_finder.backend.crawling.html import parse_html
from supplier_finder.backend.crawling.urls import assert_public_url, canonical_url, domain_key
from supplier_finder.backend.discovery.filters import SourceFilter
from supplier_finder.backend.domain.models import Page
from supplier_finder.config.settings import Settings


class CrawlError(RuntimeError):
    pass


class SiteCrawler:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.source_filter = SourceFilter(settings.search)
        self.robots: dict[str, RobotFileParser] = {}
        self.last_request: dict[str, float] = {}

    def _robots_allows(self, url: str, deadline: float) -> bool:
        if not self.settings.crawl.respect_robots:
            return True
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            parser = RobotFileParser()
            try:
                _, content, status = self._download(origin + "/robots.txt", deadline, robots_request=True)
                if status in {401, 403}:
                    parser.parse(["User-agent: *", "Disallow: /"])
                elif status == 404:
                    parser.parse([])
                elif status >= 400:
                    return False
                else:
                    parser.parse(content.splitlines())
            except CrawlError:
                return False
            self.robots[origin] = parser
        return self.robots[origin].can_fetch(self.settings.crawl.user_agent, url)

    def _download(self, url: str, deadline: float, *, robots_request: bool = False) -> tuple[str, str, int]:
        cfg = self.settings.crawl
        current = canonical_url(url)
        try:
            with httpx.Client(
                follow_redirects=False, trust_env=False, headers={"User-Agent": cfg.user_agent}
            ) as client:
                for _ in range(cfg.max_redirects + 1):
                    reason = self.source_filter.rejection(current)
                    if reason:
                        raise CrawlError("Источник исключён: " + reason)
                    assert_public_url(current)
                    if not robots_request and not self._robots_allows(current, deadline):
                        raise CrawlError("Доступ запрещён robots.txt или robots.txt недоступен")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise CrawlError("Исчерпан бюджет времени")
                    domain = domain_key(current)
                    parts = urlsplit(current)
                    parser = self.robots.get(f"{parts.scheme}://{parts.netloc}")
                    robots_delay = (
                        (parser.crawl_delay(cfg.user_agent) or parser.crawl_delay("*") or 0) if parser else 0
                    )
                    interval = max(cfg.delay_seconds, robots_delay)
                    delay = max(0, interval - (time.monotonic() - self.last_request.get(domain, 0)))
                    if delay >= remaining:
                        raise CrawlError("Исчерпан бюджет времени")
                    if delay:
                        time.sleep(delay)
                    self.last_request[domain] = time.monotonic()
                    with client.stream(
                        "GET",
                        current,
                        timeout=min(cfg.timeout_seconds, max(0.01, deadline - time.monotonic())),
                    ) as resp:
                        if resp.status_code in {301, 302, 303, 307, 308}:
                            location = resp.headers.get("location")
                            if not location:
                                raise CrawlError("Перенаправление без адреса")
                            current = canonical_url(urljoin(current, location))
                            continue
                        if resp.status_code >= 400:
                            if robots_request:
                                return current, "", resp.status_code
                            raise CrawlError(f"HTTP {resp.status_code}")
                        mime = resp.headers.get("content-type", "").lower()
                        if not robots_request and not any(
                            x in mime for x in ("text/html", "application/xhtml")
                        ):
                            raise CrawlError("Формат страницы не HTML; PDF/XLS пока не обрабатываются")
                        content = bytearray()
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            if time.monotonic() >= deadline:
                                raise CrawlError("Исчерпан бюджет времени")
                            content.extend(chunk)
                            if len(content) > cfg.max_response_bytes:
                                raise CrawlError("Страница превышает лимит размера")
                        declared = [resp.charset_encoding] if resp.charset_encoding else []
                        decoded = UnicodeDammit(
                            bytes(content), known_definite_encodings=declared, is_html=not robots_request
                        ).unicode_markup
                        return current, decoded or "", resp.status_code
            raise CrawlError("Слишком много перенаправлений")
        except (httpx.HTTPError, ValueError, UnicodeError, LookupError):
            raise CrawlError("Страница недоступна или её адрес не разрешён") from None

    def crawl(self, url: str, deadline: float) -> tuple[list[Page], list[str]]:
        pages: list[Page] = []
        warnings: list[str] = []
        queue = [canonical_url(url)]
        origin = urlsplit(url)
        homepage = canonical_url(f"{origin.scheme}://{origin.netloc}/")
        if homepage != queue[0]:
            queue.append(homepage)
        seen: set[str] = set()
        attempts = 0
        while queue and attempts < self.settings.crawl.max_pages_per_site and time.monotonic() < deadline:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            attempts += 1
            try:
                final_url, html, _ = self._download(current, deadline)
                if pages and domain_key(final_url) != domain_key(pages[0].url):
                    warnings.append("Пропущено перенаправление на другой сайт")
                    continue
                text, links = parse_html(html, final_url, self.settings.crawl)
                if len(text.strip()) < self.settings.runtime.minimum_text_chars:
                    warnings.append("Недостаточно текста: возможно, сайт требует JavaScript")
                    continue
                if final_url not in {page.url for page in pages}:
                    pages.append(Page(url=final_url, text=text))
                seen.add(final_url)
                queue.extend(link for link in links if link not in seen and link not in queue)
            except CrawlError as exc:
                warnings.append(str(exc))
        return pages, list(dict.fromkeys(warnings))
