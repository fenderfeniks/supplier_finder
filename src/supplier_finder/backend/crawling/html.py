from urllib.parse import urljoin

import trafilatura
from bs4 import BeautifulSoup

from supplier_finder.backend.crawling.urls import canonical_url, domain_key
from supplier_finder.config.settings import CrawlConfig


def parse_html(html: str, url: str, cfg: CrawlConfig) -> tuple[str, list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    contacts = []
    links: list[tuple[int, str]] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        label = anchor.get_text(" ", strip=True)
        if href.lower().startswith(("tel:", "mailto:")):
            # Do not keep email subject/body query strings.
            contacts.append(href.split("?", 1)[0])
            continue
        try:
            link = canonical_url(urljoin(url, href))
        except ValueError:
            continue
        if domain_key(link) != domain_key(url):
            continue
        haystack = (label + " " + link).casefold()
        matches = [i for i, word in enumerate(cfg.link_keywords) if word in haystack]
        if matches:
            links.append((min(matches), link))
            contacts.append(f"Ссылка: {label} {link}")
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    main = trafilatura.extract(html, include_tables=True, include_comments=False) or ""
    # Keep footer/header contacts that main-content extraction often removes.
    fallback = soup.get_text(" ", strip=True)
    table_text = "\n".join(table.get_text(" | ", strip=True) for table in soup.find_all("table"))
    contact_text = "\n".join(dict.fromkeys(contacts))[: cfg.max_text_chars_per_page // 4]
    prefix = f"{contact_text}\n{table_text}\n"[: cfg.max_text_chars_per_page // 2]
    text = (prefix + main + "\n" + fallback)[: cfg.max_text_chars_per_page]
    ordered = list(dict.fromkeys(link for _, link in sorted(links, key=lambda pair: pair[0])))
    return text, ordered
