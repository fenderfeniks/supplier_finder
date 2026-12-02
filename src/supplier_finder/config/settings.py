"""Validated non-secret YAML configuration and environment-only credentials."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr

ROOT = Path(__file__).resolve().parents[3]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppConfig(ConfigModel):
    title: str
    default_region: str
    max_region_length: int
    default_target: int
    max_target: int
    max_notes_length: int
    require_password_on_render: bool


class DatabaseConfig(ConfigModel):
    local_url: str
    connect_timeout_seconds: int = Field(gt=0)
    pool_timeout_seconds: int = Field(gt=0)
    pool_size: int = Field(gt=0)
    sqlite_timeout_seconds: int = Field(gt=0)


class FirecrawlConfig(ConfigModel):
    endpoint: str
    country: str
    location: str


class SearchConfig(ConfigModel):
    provider: Literal["duckduckgo", "tavily", "firecrawl"]
    firecrawl: FirecrawlConfig
    duckduckgo_endpoint: str
    region: str
    endpoint: str
    depth: str
    results_per_query: int = Field(ge=1, le=20)
    max_rounds: int = Field(ge=1, le=5)
    max_sites: int = Field(ge=1, le=50)
    known_domain_api_hints: int = Field(ge=1, le=1000)
    known_domain_query_hints: int = Field(ge=1, le=10)
    queries_per_round: int = Field(ge=1, le=3)
    excluded_domains: list[str]
    excluded_terms: list[str]
    query_excluded_domains: list[str]
    max_result_text_chars: int = Field(gt=0)
    excluded_path_patterns: list[str]
    excluded_title_patterns: list[str]
    excluded_snippet_patterns: list[str]
    query_templates: list[str]


class CrawlConfig(ConfigModel):
    user_agent: str
    timeout_seconds: float = Field(gt=0)
    max_pages_per_site: int = Field(ge=1, le=8)
    max_response_bytes: int = Field(gt=0)
    max_text_chars_per_page: int = Field(gt=0)
    max_redirects: int = Field(ge=0, le=10)
    delay_seconds: float = Field(ge=0)
    respect_robots: bool
    link_keywords: list[str]


class LLMConfig(ConfigModel):
    context_window_tokens: int = Field(gt=0)
    safety_tokens: int = Field(ge=0)
    chunk_chars: int = Field(gt=0)
    chunk_overlap_chars: int = Field(ge=0)
    max_calls: int = Field(ge=1, le=20)
    split_retry_depth: int = Field(ge=0, le=3)
    min_chunk_chars: int = Field(gt=0)
    reasoning_enabled: bool
    provider: Literal["openrouter", "openai_compatible"]
    base_url: str
    model: str
    fallback_models: list[str] = Field(default_factory=list, max_length=3)
    free_only: bool
    response_format: Literal["json_schema", "json_object", "prompt"]
    require_parameters: bool
    temperature: float
    max_tokens: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0)
    prompt_file: str


class RuntimeConfig(ConfigModel):
    max_run_seconds: float = Field(gt=0)
    api_timeout_seconds: float = Field(gt=0)
    provider_attempts: int = Field(ge=1, le=3)
    provider_max_response_bytes: int = Field(gt=0)
    retry_delay_seconds: float = Field(ge=0)
    lock_file: str
    minimum_text_chars: int = Field(ge=1)


class FrontendConfig(ConfigModel):
    location_scroll_reset_ms: int = Field(gt=0, le=2000)
    host: str
    port: int
    max_visible_suppliers: int
    csv_filename: str
    status_labels: dict[str, str]
    run_status_labels: dict[str, str]


class Category(ConfigModel):
    label: str
    search_terms: list[str] = Field(min_length=1)
    description: str


class LocationsConfig(ConfigModel):
    data_file: str
    source_repo: str
    source_revision: str
    source_snapshot: str
    saved_region_limit: int = Field(gt=0)
    region_overrides: dict[str, str]


class Settings(ConfigModel):
    app: AppConfig
    database: DatabaseConfig
    search: SearchConfig
    crawl: CrawlConfig
    llm: LLMConfig
    runtime: RuntimeConfig
    frontend: FrontendConfig
    categories: dict[str, Category]
    locations: LocationsConfig
    tavily_key: SecretStr = SecretStr("")
    firecrawl_key: SecretStr = SecretStr("")
    llm_key: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("")
    access_password: SecretStr = SecretStr("")
    on_render: bool = False

    def missing_credentials(self) -> list[str]:
        required = [("LLM_API_KEY", self.llm_key)]
        if self.search.provider == "tavily":
            required.append(("TAVILY_API_KEY", self.tavily_key))
        elif self.search.provider == "firecrawl":
            required.append(("FIRECRAWL_API_KEY", self.firecrawl_key))
        return [name for name, value in required if not value.get_secret_value()]

    def model_issue(self) -> str:
        if not self.llm.model.strip():
            return "Выберите модель в configs/app.yaml (llm.model)."
        if self.llm.free_only and (
            self.llm.provider != "openrouter"
            or not (self.llm.model.endswith(":free") or self.llm.model == "openrouter/free")
        ):
            return "В режиме free_only разрешена только бесплатная модель OpenRouter (:free)."
        if self.llm.fallback_models and self.llm.provider != "openrouter":
            return "Резервные модели поддерживаются только для OpenRouter."
        if self.llm.free_only and any(
            not (model.endswith(":free") or model == "openrouter/free") for model in self.llm.fallback_models
        ):
            return "В режиме free_only резервные модели также должны быть бесплатными (:free)."
        return ""

    def storage_url(self) -> str:
        value = self.database_url.get_secret_value() or self.database.local_url
        if value.startswith("postgres://"):
            value = value.replace("postgres://", "postgresql+psycopg://", 1)
        elif value.startswith("postgresql://"):
            value = value.replace("postgresql://", "postgresql+psycopg://", 1)
        if value.startswith("sqlite:///") and not value.startswith("sqlite:////"):
            relative = value.removeprefix("sqlite:///")
            if relative != ":memory:" and not Path(relative).is_absolute():
                value = "sqlite:///" + (ROOT / relative).as_posix()
        if self.on_render and not value.startswith("postgresql+psycopg://"):
            raise ValueError("На Render задайте DATABASE_URL внешней PostgreSQL: локальная БД теряется.")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    try:
        return _load_settings()
    except Exception:
        # Validation errors can include the original environment-backed input.
        raise RuntimeError("Не удалось прочитать конфигурацию. Проверьте configs/app.yaml и .env.") from None


def _load_settings() -> Settings:
    load_dotenv(ROOT / ".env", override=False)
    config_path = Path(os.getenv("APP_CONFIG", str(ROOT / "configs/app.yaml")))
    if not config_path.is_absolute():
        config_path = ROOT / config_path
    values = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    return Settings(
        **values,
        tavily_key=os.getenv("TAVILY_API_KEY", ""),
        firecrawl_key=os.getenv("FIRECRAWL_API_KEY", ""),
        llm_key=os.getenv("LLM_API_KEY", ""),
        database_url=os.getenv("DATABASE_URL", ""),
        access_password=os.getenv("APP_ACCESS_PASSWORD", ""),
        on_render=os.getenv("RENDER", "").lower() == "true",
    )
