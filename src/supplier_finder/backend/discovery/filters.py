import re
from urllib.parse import urlsplit

from supplier_finder.backend.crawling.urls import canonical_url, domain_key
from supplier_finder.config.settings import SearchConfig


class SourceFilter:
    """Reject source formats, without inferring supplier facts from search snippets."""

    def __init__(self, config: SearchConfig):
        self.config = config
        self.path_patterns = [re.compile(pattern, re.I) for pattern in config.excluded_path_patterns]
        self.title_patterns = [re.compile(pattern, re.I) for pattern in config.excluded_title_patterns]
        self.snippet_patterns = [re.compile(pattern, re.I) for pattern in config.excluded_snippet_patterns]

    def rejection(self, url: str, title: str = "", snippet: str = "") -> str | None:
        try:
            url = canonical_url(url)
            domain = domain_key(url)
        except ValueError:
            return "Некорректный адрес страницы"
        if any(
            domain == blocked or domain.endswith("." + blocked) for blocked in self.config.excluded_domains
        ):
            return "Домен карты, справочника или другой исключённой площадки"
        if any(pattern.search(urlsplit(url).path) for pattern in self.path_patterns):
            return "Адрес страницы карты или каталога организаций"
        limit = self.config.max_result_text_chars
        title = " ".join(title.split())[:limit]
        snippet = " ".join(snippet.split())[:limit]
        if any(pattern.search(title) for pattern in self.title_patterns):
            return "Заголовок карты или списка компаний"
        if any(pattern.search(snippet) for pattern in self.snippet_patterns):
            return "Описание справочника или списка компаний"
        return None
