from typing import TypedDict

from supplier_finder.backend.domain.models import Candidate, Page, SupplierCard, SupplierExtraction


class CollectionState(TypedDict):
    category: str
    region: str
    target: int
    round: int
    seen_domains: list[str]
    processed_domains: list[str]
    excluded_known_domains: list[str]
    candidates: list[Candidate]
    cards: list[SupplierCard]
    errors: list[str]
    deadline: float
    search_blocked: bool
    provider_blocked: bool
    search_queries: list[str]
    rejected_results: list[dict[str, str]]
    active: Candidate | None
    pages: list[Page]
    warnings: list[str]
    extraction: SupplierExtraction | None
    current_card: SupplierCard | None
