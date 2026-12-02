import time
from uuid import uuid4

from filelock import FileLock, Timeout

from supplier_finder.backend.agent.graph import build_graph
from supplier_finder.backend.crawling.client import SiteCrawler
from supplier_finder.backend.domain.models import RunResult
from supplier_finder.backend.providers.extraction import LLMExtractor
from supplier_finder.backend.providers.search import create_search_provider
from supplier_finder.config.settings import ROOT, Settings


class CollectionService:
    def __init__(self, settings: Settings, repository, *, search=None, crawler=None, extractor=None):
        self.settings = settings
        self.repository = repository
        self.search = search or create_search_provider(settings)
        self.custom_search = search is not None
        self.crawler = crawler or SiteCrawler(settings)
        self.extractor = extractor or LLMExtractor(settings)

    def collect(
        self,
        category: str,
        region: str,
        target: int,
        progress=lambda message: None,
        *,
        only_new: bool = False,
    ) -> RunResult:
        cfg = self.settings
        region = " ".join(region.split())
        if category not in cfg.categories:
            raise ValueError("Неизвестная категория")
        if not region or len(region) > cfg.app.max_region_length:
            raise ValueError("Укажите регион допустимой длины")
        if not 1 <= target <= cfg.app.max_target:
            raise ValueError("Недопустимое количество поставщиков")
        missing = cfg.missing_credentials()
        if missing:
            raise ValueError("Для живого сбора заполните " + ", ".join(missing) + " в .env.")
        if cfg.model_issue():
            raise ValueError(cfg.model_issue())
        path = ROOT / cfg.runtime.lock_file
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(path), timeout=0):
                return self._run(category, region, target, progress, only_new)
        except Timeout:
            raise ValueError("Уже выполняется сбор. Дождитесь его завершения и повторите попытку.") from None

    def _run(self, category: str, region: str, target: int, progress, only_new: bool) -> RunResult:
        started = time.monotonic()
        deadline = started + self.settings.runtime.max_run_seconds
        known = self.repository.known_domains(category, region) if only_new else []
        result = RunResult(
            run_id=str(uuid4()),
            model=self.settings.llm.model,
            only_new=only_new,
            known_domains_count=len(known),
        )
        self.repository.start_run(result.run_id, category, region)
        try:
            search = self.search
            if only_new:
                progress(
                    f"Ищем новых: пропускаем {len(known)} сохранённых сайтов в этой категории и регионе."
                )
                if not self.custom_search:
                    hints = self.settings.model_copy(deep=True)
                    hints.search.excluded_domains = list(
                        dict.fromkeys(
                            hints.search.excluded_domains + known[: hints.search.known_domain_api_hints]
                        )
                    )
                    hints.search.query_excluded_domains = list(
                        dict.fromkeys(
                            hints.search.query_excluded_domains
                            + known[: hints.search.known_domain_query_hints]
                        )
                    )
                    search = create_search_provider(hints)
            graph = build_graph(
                self.settings, search, self.crawler, self.extractor, self.repository, progress
            )
            final = graph.invoke(
                {
                    "category": category,
                    "region": region,
                    "target": target,
                    "round": 0,
                    "seen_domains": [],
                    "processed_domains": [],
                    "excluded_known_domains": known,
                    "candidates": [],
                    "cards": [],
                    "errors": [],
                    "deadline": deadline,
                    "search_blocked": False,
                    "provider_blocked": False,
                    "search_queries": [],
                    "rejected_results": [],
                },
                {
                    "recursion_limit": self.settings.search.max_sites * 6
                    + self.settings.search.max_rounds * 3
                    + 5
                },
            )
            result.cards = final["cards"]
            result.search_queries = final["search_queries"]
            result.rejected_results = final["rejected_results"]
            result.models_used = sorted(
                {
                    model
                    for card in result.cards
                    for model in (card.extraction_models or [card.extraction_model])
                    if model
                }
            )
            result.errors = list(dict.fromkeys(final["errors"]))
            result.rounds = final["round"]
            result.sites_seen = len(final["seen_domains"])
            suitable = sum(card.status == "suitable" for card in result.cards)
            if suitable >= target:
                result.stopped_reason = "Достигнуто целевое число подтверждённых поставщиков."
            elif final.get("provider_blocked"):
                result.stopped_reason = "API ограничил запросы или исчерпана квота. Сбор остановлен; полученные карточки сохранены. Повторите позже."
            elif final.get("search_blocked"):
                result.stopped_reason = (
                    "DuckDuckGo ограничил автоматический поиск. Это не означает, что поставщиков нет."
                )
            elif time.monotonic() >= deadline:
                result.stopped_reason = "Исчерпан бюджет времени. Доступны частичные результаты."
            else:
                result.stopped_reason = (
                    "Достигнут лимит поиска новых поставщиков. Новых подтверждённых меньше запрошенного."
                    if only_new
                    else "Достигнут лимит поиска. Подходящих поставщиков меньше запрошенного."
                )
            result.elapsed_seconds = round(time.monotonic() - started, 1)
            self.repository.finish_run(result)
            return result
        except Exception:
            result.stopped_reason = (
                "Запуск прерван внутренней ошибкой. Завершённые карточки сохранены в базе."
            )
            result.elapsed_seconds = round(time.monotonic() - started, 1)
            self.repository.finish_run(result, "failed")
            raise RuntimeError(result.stopped_reason) from None
