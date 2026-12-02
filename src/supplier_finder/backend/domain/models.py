from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Match = Literal["confirmed", "rejected", "unknown"]
Status = Literal["suitable", "needs_review", "excluded"]


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=1500)
    source_url: str = Field(max_length=2048)
    quote: str = Field(min_length=3, max_length=2000)


class SupplierExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    registration_name: Fact | None = None
    category_match: Match = "unknown"
    category_evidence: Fact | None = None
    region_match: Match = "unknown"
    region_evidence: Fact | None = None
    phones: list[Fact] = Field(default_factory=list, max_length=10)
    emails: list[Fact] = Field(default_factory=list, max_length=10)
    contact_form: Fact | None = None
    address: Fact | None = None
    delivery: Fact | None = None
    service_regions: Fact | None = None
    minimum_order: Fact | None = None
    price: Fact | None = None
    certificates: Fact | None = None


class Page(BaseModel):
    url: str
    text: str


class Candidate(BaseModel):
    url: str
    domain: str


class SupplierCard(BaseModel):
    domain: str
    website: str
    category: str
    requested_region: str
    status: Status
    reasons: list[str]
    data: SupplierExtraction
    checked_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    pages: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    extraction_model: str = ""
    extraction_models: list[str] = Field(default_factory=list)
    extraction_id: str = ""
    extraction_parts: int = 0


class RunResult(BaseModel):
    run_id: str
    only_new: bool = False
    known_domains_count: int = 0
    cards: list[SupplierCard] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    rounds: int = 0
    sites_seen: int = 0
    elapsed_seconds: float = 0
    stopped_reason: str = ""
    model: str = ""
    models_used: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    rejected_results: list[dict[str, str]] = Field(default_factory=list)
