import time
from typing import Callable

from langgraph.graph import END, START, StateGraph

from supplier_finder.backend.agent.state import CollectionState
from supplier_finder.backend.crawling.urls import domain_key
from supplier_finder.backend.discovery.filters import SourceFilter
from supplier_finder.backend.discovery.queries import queries_for_round
from supplier_finder.backend.providers.http import ProviderError, ProviderRateLimitError
from supplier_finder.backend.providers.search import SearchBlockedError
from supplier_finder.backend.validation.rules import make_card
from supplier_finder.config.settings import Settings


def build_graph(settings: Settings, search, crawler, extractor, repository, progress: Callable[[str], None]):
    """One supplier per cycle, separate nodes for each observable operation."""
    source_filter = SourceFilter(settings.search)

    def enough(state):
        return sum(card.status == "suitable" for card in state["cards"]) >= state["target"]

    def timed_out(state):
        return time.monotonic() >= state["deadline"]

    def search_node(state: CollectionState) -> dict:
        round_index = state["round"]
        progress(f"Поиск: раунд {round_index + 1} из {settings.search.max_rounds}")
        seen = set(state["seen_domains"])
        candidates = []
        errors = list(state["errors"])
        blocked = False
        provider_blocked = False
        queries = list(state.get("search_queries", []))
        rejected = list(state.get("rejected_results", []))
        known = set(state.get("excluded_known_domains", []))
        for query in queries_for_round(settings, state["category"], state["region"], round_index):
            if timed_out(state) or len(seen) >= settings.search.max_sites:
                break
            queries.append(query)
            try:
                for candidate in search.search(query, state["deadline"]):
                    if candidate.domain in known:
                        rejected.append(
                            {"url": candidate.domain, "reason": "Уже сохранён для этой категории и региона"}
                        )
                        continue
                    if candidate.domain not in seen and len(seen) < settings.search.max_sites:
                        seen.add(candidate.domain)
                        candidates.append(candidate)
            except ProviderRateLimitError as exc:
                errors.append(str(exc))
                provider_blocked = True
                break
            except SearchBlockedError as exc:
                errors.append(str(exc))
                blocked = True
                break
            except ProviderError as exc:
                errors.append(str(exc))
            finally:
                rejected.extend(getattr(search, "last_rejections", []))
        return {
            "round": round_index + 1,
            "seen_domains": sorted(seen),
            "candidates": candidates,
            "errors": errors,
            "search_blocked": blocked,
            "provider_blocked": provider_blocked,
            "search_queries": queries,
            "rejected_results": rejected,
        }

    def select_node(state: CollectionState) -> dict:
        candidates = list(state["candidates"])
        active = None
        if not enough(state) and not timed_out(state) and not state.get("provider_blocked", False):
            while candidates:
                candidate = candidates.pop(0)
                if candidate.domain not in state["processed_domains"]:
                    active = candidate
                    break
        return {
            "active": active,
            "candidates": candidates,
            "pages": [],
            "warnings": [],
            "extraction": None,
            "current_card": None,
        }

    def selected_route(state: CollectionState) -> str:
        if state["active"] is not None:
            return "fetch"
        queries_left = state["round"] * settings.search.queries_per_round < len(
            settings.search.query_templates
        )
        if (
            enough(state)
            or state.get("search_blocked", False)
            or state.get("provider_blocked", False)
            or timed_out(state)
            or state["round"] >= settings.search.max_rounds
            or len(state["seen_domains"]) >= settings.search.max_sites
            or not queries_left
        ):
            return "finish"
        return "search"

    def fetch_node(state: CollectionState) -> dict:
        candidate = state["active"]
        processed = set(state["processed_domains"])
        processed.add(candidate.domain)
        rejected = list(state.get("rejected_results", []))
        reason = source_filter.rejection(candidate.url)
        if reason:
            rejected.append({"url": candidate.domain, "reason": reason})
            return {"pages": [], "processed_domains": sorted(processed), "rejected_results": rejected}
        progress(f"Загружаем страницы: {candidate.domain}")
        pages, warnings = crawler.crawl(candidate.url, state["deadline"])
        errors = list(state["errors"])
        if pages:
            actual_domain = domain_key(pages[0].url)
            reason = source_filter.rejection(pages[0].url)
            if actual_domain in state.get("excluded_known_domains", []):
                rejected.append(
                    {"url": actual_domain, "reason": "Перенаправление на уже сохранённого поставщика"}
                )
                pages = []
            elif reason:
                rejected.append({"url": actual_domain, "reason": "После перенаправления: " + reason})
                pages = []
            elif actual_domain != candidate.domain and actual_domain in processed:
                pages = []
            else:
                processed.add(actual_domain)
        else:
            errors.append(f"{candidate.domain}: данные не получены. {'; '.join(warnings)}")
        return {
            "pages": pages,
            "warnings": warnings,
            "processed_domains": sorted(processed),
            "errors": errors,
            "rejected_results": rejected,
        }

    def extract_node(state: CollectionState) -> dict:
        progress(f"Извлекаем факты: {domain_key(state['pages'][0].url)}")
        try:
            data = extractor.extract(state["pages"], state["category"], state["region"], state["deadline"])
            return {"extraction": data, "provider_blocked": getattr(extractor, "last_rate_limited", False)}
        except ProviderRateLimitError as exc:
            return {
                "errors": [*state["errors"], f"{state['active'].domain}: {exc}"],
                "extraction": None,
                "provider_blocked": True,
            }
        except ProviderError as exc:
            return {"errors": [*state["errors"], f"{state['active'].domain}: {exc}"], "extraction": None}

    def validate_node(state: CollectionState) -> dict:
        pages = state["pages"]
        progress(f"Проверяем источники и признаки: {domain_key(pages[0].url)}")
        card = make_card(
            domain_key(pages[0].url),
            pages[0].url,
            state["category"],
            state["region"],
            state["extraction"],
            pages,
            state["warnings"],
        )
        card.extraction_model = getattr(extractor, "last_model", "") or settings.llm.model
        card.extraction_models = getattr(extractor, "last_models", [])
        card.extraction_id = getattr(extractor, "last_extraction_id", "")
        card.extraction_parts = getattr(extractor, "last_parts_count", 0)
        card.warnings.extend(getattr(extractor, "last_warnings", []))
        if getattr(extractor, "last_incomplete", False) and card.status != "excluded":
            card.status = "needs_review"
            card.reasons.append("Не все сведения удалось объединить; проверьте ограничения сбора")
        return {"current_card": card}

    def save_node(state: CollectionState) -> dict:
        repository.save_card(state["current_card"])
        return {"cards": [*state["cards"], state["current_card"]]}

    graph = StateGraph(CollectionState)
    for name, function in (
        ("search", search_node),
        ("select", select_node),
        ("fetch", fetch_node),
        ("extract", extract_node),
        ("validate", validate_node),
        ("save", save_node),
    ):
        graph.add_node(name, function)
    graph.add_edge(START, "search")
    graph.add_edge("search", "select")
    graph.add_conditional_edges(
        "select", selected_route, {"fetch": "fetch", "search": "search", "finish": END}
    )
    graph.add_conditional_edges(
        "fetch",
        lambda s: "extract" if s["pages"] and not timed_out(s) else "select",
        {"extract": "extract", "select": "select"},
    )
    graph.add_conditional_edges(
        "extract",
        lambda s: "validate" if s["extraction"] is not None else "select",
        {"validate": "validate", "select": "select"},
    )
    graph.add_edge("validate", "save")
    graph.add_edge("save", "select")
    return graph.compile()
