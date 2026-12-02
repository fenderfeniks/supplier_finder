import socket
import time

import httpx
import pytest

from supplier_finder.backend.crawling.client import SiteCrawler
from supplier_finder.backend.crawling.html import parse_html
from supplier_finder.backend.crawling.urls import assert_public_url, canonical_url, domain_key


def test_extract_preserves_tel_mailto_and_tables(settings):
    html = """<html><script>ignore_me()</script><main>Оптовый поставщик</main>
    <footer><a href="tel:+73431234567">Позвонить</a>
    <a href="mailto:sales@example.org?subject=Hello">Письмо</a>
    <a href="/contacts">Контакты</a></footer>
    <table><tr><td>Треска</td><td>500 руб/кг</td></tr></table></html>"""
    text, links = parse_html(html, "https://example.org/", settings.crawl)
    assert "tel:+73431234567" in text
    assert "mailto:sales@example.org" in text
    assert "subject=" not in text
    assert "500 руб/кг" in text
    assert "ignore_me" not in text
    assert "https://example.org/contacts" in links


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "http://user:pass@example.org/", "http://example.org:8080/"]
)
def test_invalid_urls_rejected(url):
    with pytest.raises(ValueError):
        canonical_url(url)


def test_url_canonicalization():
    assert canonical_url("https://WWW.Example.org/?utm_source=x&a=1#test") == "https://www.example.org/?a=1"
    assert domain_key("https://www.example.org/") == "example.org"


def test_private_dns_is_rejected(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 80))])
    with pytest.raises(ValueError):
        assert_public_url("https://example.org/")


def mocked_client(monkeypatch, handler):
    original = httpx.Client
    monkeypatch.setattr("supplier_finder.backend.crawling.client.assert_public_url", lambda u: None)
    monkeypatch.setattr(
        "supplier_finder.backend.crawling.client.httpx.Client",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )


def test_robots_disallow_skips_page(monkeypatch, settings):
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /", headers={"content-type": "text/plain"})

    mocked_client(monkeypatch, handler)
    pages, warnings = SiteCrawler(settings).crawl("https://example.org/", time.monotonic() + 10)
    assert not pages
    assert paths == ["/robots.txt"]
    assert "robots" in warnings[0]


def test_large_page_rejected(monkeypatch, settings):
    settings.crawl.respect_robots = False
    settings.crawl.max_response_bytes = 20
    mocked_client(
        monkeypatch, lambda req: httpx.Response(200, text="x" * 100, headers={"content-type": "text/html"})
    )
    pages, warnings = SiteCrawler(settings).crawl("https://example.org/", time.monotonic() + 10)
    assert not pages
    assert "лимит размера" in warnings[0]


def test_redirect_target_revalidated(monkeypatch, settings):
    settings.crawl.respect_robots = False
    visited = []
    mocked_client(monkeypatch, lambda req: httpx.Response(302, headers={"location": "http://127.0.0.1/"}))

    def check(url):
        visited.append(url)
        if "127.0.0.1" in url:
            raise ValueError("private")

    monkeypatch.setattr("supplier_finder.backend.crawling.client.assert_public_url", check)
    pages, _ = SiteCrawler(settings).crawl("https://example.org/", time.monotonic() + 10)
    assert not pages
    assert "http://127.0.0.1/" in visited


def test_legacy_russian_encoding_from_meta(monkeypatch, settings):
    settings.crawl.respect_robots = False
    html = '<html><meta charset="windows-1251"><body>' + "Оптовые поставки рыбы. " * 10 + "</body></html>"
    mocked_client(
        monkeypatch,
        lambda req: httpx.Response(200, content=html.encode("cp1251"), headers={"content-type": "text/html"}),
    )
    pages, _ = SiteCrawler(settings).crawl("https://example.org/", time.monotonic() + 10)
    assert "Оптовые поставки рыбы" in pages[0].text


def test_redirect_to_map_is_not_downloaded(monkeypatch, settings):
    settings.crawl.respect_robots = False
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://2gis.ru/firm/123"})

    mocked_client(monkeypatch, handler)
    pages, warnings = SiteCrawler(settings).crawl("https://supplier.example/", time.monotonic() + 10)
    assert requested == ["https://supplier.example/"]
    assert not pages
    assert any("Источник исключён" in warning for warning in warnings)
